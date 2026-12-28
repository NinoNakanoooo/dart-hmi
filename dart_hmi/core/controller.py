"""控制器：把链路帧流翻译成界面可用的事件，并负责心跳 / 超时 / 日志。"""
from __future__ import annotations

import csv
import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from . import protocol as P
from .calibration import CalibStore
from .config import CALIB_PATH, LOG_DIR, AppConfig
from .link import Link
from .model import EventRecord, SessionData, ShotRecord, Telemetry, WaveBuffer
from .params import PARAM_BY_ID, defaults
from .recording import SessionRecorder


class Controller(QObject):
    telemetry = Signal(object)          # Telemetry
    shot = Signal(object)               # ShotRecord
    event = Signal(object)              # EventRecord
    ack = Signal(object)                # P.AckInfo
    params_loaded = Signal(object)      # {id: value}
    param_value = Signal(int, float)
    selfcheck_result = Signal(int, int)  # passed_mask, failed_mask
    version_info = Signal(str)
    link_changed = Signal(bool, str)
    latency_changed = Signal(float)
    link_lost = Signal()
    debug_text = Signal(str)
    raw_frame = Signal(object)          # P.Frame（收/发都发）

    def __init__(self, cfg: AppConfig, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self.link = Link(self)
        self.session = SessionData()
        self.wave = WaveBuffer()
        self.calib = CalibStore(CALIB_PATH)
        self.recorder = SessionRecorder(LOG_DIR)
        self.replaying = False
        self.params: dict[int, float] = defaults()
        self.last_telemetry = Telemetry()
        self.latency_ms = 0.0
        self.connected = False
        self.selfcheck_passed = 0
        self.selfcheck_failed = 0
        self._last_rx = 0.0
        self._pending_params: dict[int, float] = {}
        self._csv = None
        self._csv_writer = None
        self._csv_path: Path | None = None
        self._last_csv_flush = 0.0

        self.link.frames_received.connect(self._on_frames)
        self.link.frame_sent.connect(self.raw_frame)
        self.raw_frame.connect(self._record_frame)
        self.link.connected.connect(self._on_connected)
        self.link.disconnected.connect(self._on_disconnected)
        self.link.error.connect(lambda m: self.event.emit(EventRecord(time.time(), 3, 0, m)))

        self._hb = QTimer(self)
        self._hb.setInterval(100)
        self._hb.timeout.connect(self._heartbeat)
        self._ping = QTimer(self)
        self._ping.setInterval(1000)
        self._ping.timeout.connect(self.link.ping)
        self._watchdog = QTimer(self)
        self._watchdog.setInterval(500)
        self._watchdog.timeout.connect(self._check_link)

    # ------------------------------------------------------------------ 连接
    def open(self, simulated: bool, port: str, baud: int) -> None:
        self.link.open(simulated, port, baud)

    def close(self) -> None:
        self.link.close()
        self._hb.stop()
        self._ping.stop()
        self._watchdog.stop()
        self._close_csv()

    def _on_connected(self, name: str) -> None:
        self.connected = True
        self._last_rx = time.monotonic()
        self._hb.start()
        self._ping.start()
        self._watchdog.start()
        self._open_csv()
        self.link_changed.emit(True, name)
        self.get_all_params()

    def _on_disconnected(self, name: str) -> None:
        self.connected = False
        self._hb.stop()
        self._ping.stop()
        self._watchdog.stop()
        self._close_csv()
        self.link_changed.emit(False, name)

    def _check_link(self) -> None:
        if not self.connected:
            return
        if time.monotonic() - self._last_rx > max(1.0, self.params.get(604, 1000) / 1000.0 * 2):
            self.link_lost.emit()
            self.connected = False
            self.link_changed.emit(False, "遥测超时")

    # ------------------------------------------------------------------ 心跳
    def _heartbeat(self) -> None:
        if self.link.is_open:
            self.link.send(P.Cmd.HEARTBEAT, P.struct.pack("<I", int(time.monotonic() * 1000) & 0xFFFFFFFF))

    # ------------------------------------------------------------------ 收帧
    def _on_frames(self, frames: list[P.Frame]) -> None:
        for f in frames:
            self._last_rx = time.monotonic()
            self.raw_frame.emit(f)
            cmd = f.cmd
            try:
                if cmd == P.Cmd.TELEMETRY:
                    self._on_telemetry(P.unpack_telemetry(f.payload), f.ts)
                elif cmd == P.Cmd.SHOT_REPORT:
                    self._on_shot(P.unpack_shot(f.payload), f.ts)
                elif cmd == P.Cmd.EVENT:
                    info = P.unpack_event(f.payload)
                    rec = EventRecord(f.ts, info.level, info.code, info.text)
                    self.session.add_event(rec)
                    self.event.emit(rec)
                elif cmd == P.Cmd.ACK:
                    ack = P.unpack_ack(f.payload)
                    self.ack.emit(ack)
                    if not ack.ok:
                        code_text = {1: "不支持的命令", 2: "参数错误", 3: "当前状态不允许", 4: "急停中"}
                        self.event.emit(EventRecord(
                            f.ts, 2, ack.code,
                            f"命令 0x{ack.acked_cmd:02X} 被拒绝：{code_text.get(ack.code, ack.code)}"))
                elif cmd == P.Cmd.PARAM_VALUE:
                    pid, val = P.unpack_param_value(f.payload)
                    self.params[pid] = val
                    self._pending_params[pid] = val
                    self.param_value.emit(pid, val)
                elif cmd == P.Cmd.PARAM_LIST_END:
                    loaded = dict(self._pending_params)
                    self._pending_params.clear()
                    self.params_loaded.emit(loaded)
                elif cmd == P.Cmd.SELFCHECK:
                    if len(f.payload) >= 4:
                        passed, failed = P.struct.unpack_from("<HH", f.payload)
                        self.selfcheck_passed, self.selfcheck_failed = passed, failed
                        self.selfcheck_result.emit(passed, failed)
                elif cmd == P.Cmd.PONG:
                    if len(f.payload) >= 4 and not self.replaying:
                        # 回放时的时间戳来自录制现场，用当前时钟算延迟会得到荒谬值
                        host_ms = P.struct.unpack_from("<I", f.payload)[0]
                        now = int(time.monotonic() * 1000) & 0xFFFFFFFF
                        self.latency_ms = float((now - host_ms) & 0xFFFFFFFF)
                        self.latency_changed.emit(self.latency_ms)
                elif cmd == P.Cmd.VERSION:
                    if len(f.payload) >= 3:
                        ver = f"{f.payload[0]}.{f.payload[1]}.{f.payload[2]}"
                        board = f.payload[3:].decode("utf-8", errors="replace")
                        self.version_info.emit(f"MCU {ver} {board}".strip())
                elif cmd == P.Cmd.DEBUG_TEXT:
                    self.debug_text.emit(f.payload.decode("utf-8", errors="replace"))
            except (P.struct.error, ValueError):
                continue

    def _on_telemetry(self, d: dict, ts: float) -> None:
        tm = Telemetry.from_dict(d)
        tm.ts = ts
        prev_state = self.last_telemetry.state
        self.last_telemetry = tm
        self.wave.append(ts, tm)
        self.telemetry.emit(tm)
        if tm.state != prev_state and tm.state in (P.State.FAULT, P.State.ESTOP):
            self.event.emit(EventRecord(ts, 3, tm.state, f"进入 {tm.state_name} 状态"))
        self._write_csv(tm)

    def _on_shot(self, r: P.ShotReport, ts: float) -> None:
        dist = r.distance_cm / 100.0
        rec = ShotRecord(
            ts=ts,
            shot_id=r.shot_id,
            distance_m=dist,
            tension_kg=r.tension_kg,
            yaw_deg=r.yaw_mdeg / 1000.0,
            off_x_mm=r.off_x_mm,
            off_y_mm=r.off_y_mm,
            hit=r.hit,
            darts_left=r.darts_left,
        )
        self.session.add_shot(rec)
        self.shot.emit(rec)

    # ------------------------------------------------------------------ 发送
    def action(self, act: int, arg: int = 0) -> None:
        self.link.send(P.Cmd.ACTION, P.pack_action(act, arg))

    def set_mode(self, mode: int) -> None:
        self.link.send(P.Cmd.SET_MODE, P.pack_u8(mode))

    def aim(self, yaw_deg: float, offset_deg: float = 0.0) -> None:
        self.link.send(P.Cmd.AIM, P.pack_aim(int(yaw_deg * 1000), int(offset_deg * 1000)))

    def set_target(self, ttype: int, distance_m: float, yaw_deg: float) -> None:
        self.link.send(P.Cmd.SET_TARGET, P.pack_target(ttype, int(distance_m * 100), int(yaw_deg * 1000)))

    def set_param(self, pid: int, value: float) -> None:
        self.link.send(P.Cmd.SET_PARAM, P.pack_param_set(pid, value))

    def set_param_by_key(self, key: str, value: float) -> None:
        from .params import PARAM_BY_KEY
        p = PARAM_BY_KEY.get(key)
        if p:
            self.set_param(p.id, value)

    def get_all_params(self) -> None:
        self._pending_params.clear()
        self.link.send(P.Cmd.GET_ALL_PARAMS)

    def save_params(self) -> None:
        self.link.send(P.Cmd.SAVE_PARAMS)

    def load_default_params(self) -> None:
        self.link.send(P.Cmd.LOAD_DEFAULT_PARAMS)

    def clear_fault(self) -> None:
        self.link.send(P.Cmd.CLEAR_FAULT)

    def estop(self) -> None:
        self.link.send(P.Cmd.ESTOP, P.pack_u8(1))

    def set_tension(self, kg: float) -> None:
        self.link.send(P.Cmd.SET_TENSION, P.pack_f32(kg))

    def write_calib(self, points: list[tuple[float, float]], k: float, b: float, quad: float) -> None:
        self.link.send(P.Cmd.CALIB_WRITE, P.pack_calib_write(points, k, b, quad))

    def send_raw(self, cmd: int, payload: bytes) -> None:
        self.link.send(cmd, payload)

    def planned_tension(self, dist_m: float) -> float:
        k = self.params.get(700, 0.0)
        b = self.params.get(701, 0.0)
        q = self.params.get(702, 0.0)
        t = q * dist_m * dist_m + k * dist_m + b
        return max(self.params.get(200, 0.0), min(self.params.get(201, 99.0), t))

    def param(self, pid: int) -> float:
        return self.params.get(pid, PARAM_BY_ID[pid].default if pid in PARAM_BY_ID else 0.0)

    # ------------------------------------------------------------ 录制 / 回放
    def _record_frame(self, frame: P.Frame) -> None:
        if self.recorder.active:
            self.recorder.append(frame)

    def record_start(self, note: str = "") -> Path | None:
        try:
            path = self.recorder.start(note)
        except OSError as exc:
            self.event.emit(EventRecord(time.time(), 3, 902, f"录制启动失败：{exc}"))
            return None
        self.event.emit(EventRecord(time.time(), 1, 900, f"开始录制会话：{path.name}"))
        return path

    def record_stop(self) -> Path | None:
        frames = self.recorder.frames
        path = self.recorder.stop()
        if path is not None:
            self.event.emit(EventRecord(
                time.time(), 1, 901, f"录制结束：{path.name}（{frames} 帧，{path.stat().st_size / 1024:.1f} KB）"))
        return path

    def record_toggle(self, note: str = "") -> bool:
        """返回切换后的状态：True = 正在录制。"""
        if self.recorder.active:
            self.record_stop()
            return False
        self.record_start(note)
        return True

    def inject_frames(self, frames: list[P.Frame]) -> None:
        """回放：把录制帧送进与实时链路相同的解析路径，界面表现完全一致。"""
        if not frames:
            return
        self._last_rx = time.monotonic()
        self._on_frames(frames)

    def begin_replay(self, name: str) -> None:
        self.replaying = True
        self.connected = True
        self.link_changed.emit(True, name)

    def end_replay(self, name: str = "回放结束") -> None:
        self.replaying = False
        self.connected = False
        self.link_changed.emit(False, name)

    # ------------------------------------------------------------------ 日志
    def _open_csv(self) -> None:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        self._csv_path = LOG_DIR / time.strftime("telemetry_%Y%m%d_%H%M%S.csv")
        try:
            self._csv = open(self._csv_path, "w", newline="", encoding="utf-8")
            self._csv_writer = csv.writer(self._csv)
            self._csv_writer.writerow(
                ["t", "tick_ms", "state", "mode", "faults", "yaw_deg", "yaw_target_deg",
                 "roll_deg", "pitch_deg", "tension_kg", "tension_target_kg",
                 "m8010_a", "yaw_a", "feed_a", "m8010_c", "yaw_c", "feed_c",
                 "darts_left", "shots", "battery_v", "io_bits", "cycle_ms"])
        except OSError:
            self._csv = None
            self._csv_writer = None

    def _write_csv(self, tm: Telemetry) -> None:
        if not self._csv_writer:
            return
        self._csv_writer.writerow([
            f"{tm.ts:.3f}", tm.tick_ms, tm.state, tm.mode, tm.faults,
            f"{tm.yaw:.3f}", f"{tm.yaw_target:.3f}", f"{tm.roll_mdeg / 1000:.3f}",
            f"{tm.pitch_mdeg / 1000:.3f}", f"{tm.tension:.2f}", f"{tm.tension_target:.2f}",
            f"{tm.m8010_cur_ca / 100:.2f}", f"{tm.yaw_cur_ca / 100:.2f}", f"{tm.feed_cur_ca / 100:.2f}",
            tm.m8010_temp, tm.yaw_temp, tm.feed_temp,
            tm.darts_left, tm.shots, f"{tm.voltage:.2f}", tm.io_bits, tm.cycle_ms,
        ])
        now = time.monotonic()
        if now - self._last_csv_flush > 1.0:
            self._last_csv_flush = now
            self._csv.flush()

    def _close_csv(self) -> None:
        if self._csv:
            try:
                self._csv.flush()
                self._csv.close()
            finally:
                self._csv = None
                self._csv_writer = None

    @property
    def csv_path(self) -> Path | None:
        return self._csv_path

    def export_shots_csv(self, path: Path) -> None:
        with open(path, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["序号", "时间", "距离(m)", "拉力(kg)", "Yaw(°)", "偏移X(mm)",
                        "偏移Y(mm)", "半径(mm)", "命中", "剩余镖数"])
            for s in self.session.shots:
                w.writerow([s.shot_id, s.time_str, f"{s.distance_m:.2f}", f"{s.tension_kg:.2f}",
                            f"{s.yaw_deg:.3f}", s.off_x_mm, s.off_y_mm,
                            f"{s.offset_mm:.1f}", "是" if s.hit else "否", s.darts_left])
