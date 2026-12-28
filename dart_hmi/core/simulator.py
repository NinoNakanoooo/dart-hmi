"""内置模拟下位机：无硬件也能完整跑通上位机全部功能。

模型覆盖：
  * 与赛季规划一致的“自检-蓄力(锁死)-开闸-发射-关闸-冷却-换弹”时序
  * Yaw 速率限幅跟踪、拉力闭环爬升、电流/温度/电压的负载响应
  * 发射落点模型（拉力误差 -> 垂直偏移，Yaw 误差 -> 水平偏移），使标定拟合有意义
  * 故障注入（过流/过温/低压/卡弹/触发离线/视觉丢失/急停）
"""
from __future__ import annotations

import math
import random
import struct
import time

from . import protocol as P
from .params import defaults


class SimulatedDevice:
    def __init__(self) -> None:
        self.rng = random.Random(20270101)
        self.reset()

    # ------------------------------------------------------------------ 复位
    def reset(self) -> None:
        self.params: dict[int, float] = defaults()
        self.params[700] = 1.24     # calib_k 出厂粗标
        self.params[701] = 8.2      # calib_b
        self.params[702] = 0.004    # calib_quad
        self.params[707] = 1.0      # calib_version

        self.state = P.State.BOOT
        self.mode = P.Mode.AUTO
        self.faults = 0
        self.io = 0

        self.yaw = 0.0              # 当前 Yaw，单位度
        self.yaw_target = 0.0
        self.yaw_rate = 0.0
        self.roll = 0.02            # 静态 Roll 偏移（度）
        self.pitch = 0.0

        self.tension = 0.0          # 当前拉力 kg
        self.tension_target = 0.0
        self.darts_left = 4
        self.shots = 0
        self.cycle_ms = 0
        self.battery_mv = 16200
        self.temp_m8010 = 33.0
        self.temp_yaw = 32.0
        self.temp_feed = 31.0
        self.cur_m8010 = 0.0
        self.cur_yaw = 0.0
        self.cur_feed = 0.0

        self.target_type = P.Target.SENTRY_POST
        self.target_dist_m = 16.0
        self.shot_id = 0
        self.last_shot_ts = 0.0
        self._fire_ts = 0.0

        self.tick_ms = 0
        self._timer = 0.0           # 当前状态内计时（秒）
        self._last = 0.0
        self._tx_acc = 1.0          # 首帧立即上报，避免上位机连接后空白等待
        self._seq = 0
        self._parser = P.FrameParser()
        self._pending: list[tuple[float, bytes]] = []   # (延迟时间, 待发帧)
        self._start = time.monotonic()

        self._set_bit(P.IoBit.GATE_CLOSE_LS, True)
        self._set_bit(P.IoBit.ARM_IN, True)
        self._set_bit(P.IoBit.TRIGGER_ONLINE, True)
        self._set_bit(P.IoBit.VISION_LINK, True)
        self._set_bit(P.IoBit.LOAD_MOS, True)

        self._enter(P.State.SELF_CHECK)

    # ------------------------------------------------------------- 位操作工具
    def _set_bit(self, bit: int, on: bool) -> None:
        if on:
            self.io |= 1 << bit
        else:
            self.io &= ~(1 << bit)

    def _has(self, bit: int) -> bool:
        return bool(self.io & (1 << bit))

    def _p(self, pid: int) -> float:
        return self.params.get(pid, 0.0)

    # --------------------------------------------------------------- 目标拉力
    def ideal_tension(self, dist_m: float) -> float:
        """下位机内部“真实”弹道所需的拉力（离线拟合要逼近的量）。"""
        return 7.8 + 1.28 * dist_m + 0.004 * dist_m * dist_m

    def planned_tension(self, dist_m: float) -> float:
        k, b, q = self._p(700), self._p(701), self._p(702)
        t = k * dist_m + b + q * dist_m * dist_m
        return max(self._p(200), min(self._p(201), t))

    # ------------------------------------------------------------------ 状态机
    def _enter(self, st: int) -> None:
        self.state = st
        self._timer = 0.0
        self._emit_event(1, st, f"进入状态：{P.STATE_NAMES.get(st, st)}")
        if st == P.State.GATE_OPEN:
            self._set_bit(P.IoBit.GATE_OPEN_LS, True)
            self._set_bit(P.IoBit.GATE_CLOSE_LS, False)
        elif st == P.State.GATE_CLOSE:
            self._set_bit(P.IoBit.GATE_OPEN_LS, False)
            self._set_bit(P.IoBit.GATE_CLOSE_LS, True)
        elif st == P.State.READY_LOCKED:
            self._set_bit(P.IoBit.BOW_FULL, True)
            self._set_bit(P.IoBit.RELEASE_READY, True)
        elif st == P.State.FIRING:
            self._set_bit(P.IoBit.BOW_FULL, False)
            self._set_bit(P.IoBit.RELEASE_READY, False)
        elif st == P.State.FEEDING:
            self._set_bit(P.IoBit.FEED_INDEX, False)
            self._set_bit(P.IoBit.ARM_IN, False)
        elif st == P.State.FAULT:
            self._set_bit(P.IoBit.LOAD_MOS, False)
        elif st == P.State.ESTOP:
            self._set_bit(P.IoBit.LOAD_MOS, False)

    def _fault(self, bit: int, text: str) -> None:
        self.faults |= 1 << bit
        self._emit_event(3, bit, text)
        self._enter(P.State.FAULT)

    # ------------------------------------------------------------------ 物理
    def _physics(self, dt: float) -> None:
        # ---- Yaw 跟随（速率限幅 + 死区）
        err = self.yaw_target - self.yaw
        vmax = self._p(104)
        dead = self._p(105)
        if abs(err) <= dead:
            self.yaw = self.yaw_target
            self.yaw_rate = 0.0
        else:
            v = max(-vmax, min(vmax, err * 6.0))
            amax = self._p(103) * dt
            self.yaw_rate += max(-amax, min(amax, v - self.yaw_rate))
            self.yaw += self.yaw_rate * dt
        self.cur_yaw = abs(self.yaw_rate) * 0.08 + abs(err) * 0.02 + 0.15

        # ---- 拉力
        charging = self.state in (P.State.ARMING, P.State.MANUAL)
        if charging:
            self.tension += self._p(202) * dt
            if self.tension >= self.tension_target:
                self.tension = self.tension_target
        elif self.state in (P.State.READY_LOCKED, P.State.GATE_OPEN):
            # 开闸期间弓弦仍处于储能状态，只允许极缓慢的保持衰减
            self.tension -= 0.12 * dt
            if self.state == P.State.READY_LOCKED and self.tension < self.tension_target * self._p(210):
                self._fault(P.Fault.ARM_TIMEOUT, "待发阶段拉力衰减超限")
        elif self.state == P.State.FIRING:
            self.tension = max(0.0, self.tension - 420.0 * dt)
        else:
            self.tension = max(0.0, self.tension - 60.0 * dt)

        # ---- 电流
        if charging:
            t_err = self.tension_target - self.tension
            raw = 1.2 + self.tension * 0.20 + min(t_err, 8.0) * 0.25 + self.rng.gauss(0, 0.05)
            self.cur_m8010 = min(raw, self._p(206) * 0.95)
        elif self.state in (P.State.READY_LOCKED, P.State.GATE_OPEN):
            self.cur_m8010 = min(1.0 + self.tension * 0.18 + self.rng.gauss(0, 0.04), self._p(206) * 0.95)
        else:
            self.cur_m8010 = max(0.05, 0.2 + self.rng.gauss(0, 0.02))
        self.cur_feed = 1.6 + self.rng.gauss(0, 0.08) if self.state == P.State.FEEDING else 0.05

        # ---- 温度
        amb = 30.0
        self.temp_m8010 += (self.cur_m8010 ** 2 * 0.010 - (self.temp_m8010 - amb) * 0.0035) * dt * 6
        self.temp_yaw += (self.cur_yaw ** 2 * 0.004 - (self.temp_yaw - amb) * 0.0035) * dt * 6
        self.temp_feed += (self.cur_feed ** 2 * 0.02 - (self.temp_feed - amb) * 0.0035) * dt * 6
        if max(self.temp_m8010, self.temp_yaw, self.temp_feed) > self._p(603):
            self._fault(P.Fault.OVERTEMP, "电机温度超限")

        # ---- 电池
        load = self.cur_m8010 * 0.05 + self.cur_yaw * 0.02 + 0.02
        ocv = 16200 - self.shots * 6 - self.tick_ms * 1e-6 * 0.02
        self.battery_mv = int(max(11000, ocv - load * 100))
        if self.battery_mv < self._p(601):
            self._fault(P.Fault.LOW_VOLTAGE, "电池严重低压，强制泄力")
        self._set_bit(P.IoBit.LOW_BATT_LED, self.battery_mv < self._p(600))

        # ---- 状态推进
        self._timer += dt
        st = self.state
        if st == P.State.SELF_CHECK:
            if self._timer > 1.2:
                self._do_selfcheck()
                self._enter(P.State.IDLE)
        elif st == P.State.ARMING:
            if self.tension >= self.tension_target - 0.05:
                self._enter(P.State.READY_LOCKED)
            elif self._timer > self._p(209):
                self._fault(P.Fault.ARM_TIMEOUT, "蓄力超时，未检测到满弓")
        elif st == P.State.GATE_OPEN:
            if self._timer * 1000 >= self._p(304):
                pass  # 保持开闸，等待 FIRE
        elif st == P.State.FIRING:
            if self._timer > 0.12:
                self._enter(P.State.GATE_CLOSE)
        elif st == P.State.GATE_CLOSE:
            if self._timer * 1000 >= self._p(305):
                self._enter(P.State.COOLDOWN)
        elif st == P.State.COOLDOWN:
            if self._timer * 1000 >= self._p(303):
                if self._p(503) >= 0.5 and self.darts_left > 0:
                    self._enter(P.State.FEEDING)
                else:
                    self._enter(P.State.IDLE)
        elif st == P.State.FEEDING:
            need = (self._p(402) + self._p(403) + self._p(404)) / 1000.0 + 0.25
            if self._timer > need:
                self._set_bit(P.IoBit.FEED_INDEX, True)
                self._set_bit(P.IoBit.ARM_IN, True)
                self._set_bit(P.IoBit.MAGNET_ON, False)
                self.cycle_ms = int((time.monotonic() - self._fire_ts) * 1000) if self._fire_ts else 0
                if self._p(503) >= 0.5:
                    self.tension_target = self.planned_tension(self.target_dist_m)
                    self._enter(P.State.ARMING)
                else:
                    self._enter(P.State.IDLE)
            elif self._timer > self._p(405) / 1000.0:
                self._fault(P.Fault.FEED_JAM, "换弹超时，疑似卡弹")

    # ------------------------------------------------------------------ 自检
    def _do_selfcheck(self) -> None:
        checks = {
            0: True,                                     # 通信链路
            1: self.battery_mv > self._p(600),           # 电池电压
            2: True,                                     # 储能电机
            3: True,                                     # Yaw 电机
            4: True,                                     # 转盘电机
            5: self._has(P.IoBit.GATE_CLOSE_LS),         # 限位
            6: self._has(P.IoBit.TRIGGER_ONLINE),        # 触发装置
            7: True,                                     # 参数 CRC
            8: self._has(P.IoBit.VISION_LINK),           # 视觉链路
            9: not self._has(P.IoBit.ESTOP_BTN),         # 急停释放
            10: self.darts_left > 0,                     # 镖位余量
            11: self._p(707) > 0,                        # 标定表
        }
        passed = sum(1 << k for k, ok in checks.items() if ok)
        failed = sum(1 << k for k, ok in checks.items() if not ok)
        self._queue_frame(P.Cmd.SELFCHECK, struct.pack("<HH", passed, failed))
        if failed:
            self.faults |= 1 << P.Fault.SELFCHECK_FAIL
            self._emit_event(2, P.Fault.SELFCHECK_FAIL, "自检存在未通过项")

    # --------------------------------------------------------------- 帧收发
    def _queue_frame(self, cmd: int, payload: bytes = b"", delay: float = 0.0) -> None:
        f = P.Frame(cmd=cmd, seq=self._seq & 0xFF, payload=payload)
        self._seq += 1
        self._pending.append((time.monotonic() + delay, f.to_bytes()))

    def _emit_event(self, level: int, code: int, text: str) -> None:
        payload = struct.pack("<BH", level, code & 0xFFFF) + text.encode("utf-8")[:120]
        self._queue_frame(P.Cmd.EVENT, payload)

    def _ack(self, cmd: int, seq: int, code: int = 0, detail: int = 0) -> None:
        self._queue_frame(P.Cmd.ACK, struct.pack("<BBBH", cmd, seq, code, detail))

    def on_bytes(self, data: bytes) -> bytes:
        for fr in self._parser.feed(data):
            self._handle(fr)
        return b""

    def _handle(self, fr: P.Frame) -> None:
        cmd, seq, pl = fr.cmd, fr.seq, fr.payload
        try:
            if cmd == P.Cmd.HEARTBEAT:
                return
            if cmd == P.Cmd.PING:
                self._queue_frame(P.Cmd.PONG, pl[:4] + struct.pack("<I", self.tick_ms))
            elif cmd == P.Cmd.GET_PARAM:
                pid = struct.unpack_from("<H", pl)[0]
                self._queue_frame(P.Cmd.PARAM_VALUE, struct.pack("<Hf", pid, self._p(pid)))
            elif cmd == P.Cmd.GET_ALL_PARAMS:
                for pid, val in self.params.items():
                    self._queue_frame(P.Cmd.PARAM_VALUE, struct.pack("<Hf", pid, val))
                self._queue_frame(P.Cmd.PARAM_LIST_END, b"")
            elif cmd == P.Cmd.SET_PARAM:
                pid, val = struct.unpack_from("<Hf", pl)
                if pid in self.params:
                    self.params[pid] = float(val)
                    self._ack(cmd, seq, 0, pid)
                else:
                    self._ack(cmd, seq, 2, pid)
            elif cmd == P.Cmd.SAVE_PARAMS:
                self._ack(cmd, seq)
                self._emit_event(1, 100, "参数已写入 Flash")
            elif cmd == P.Cmd.LOAD_DEFAULT_PARAMS:
                d = defaults()
                self.params.update(d)
                self._ack(cmd, seq)
                self._emit_event(1, 101, "已恢复默认参数")
            elif cmd == P.Cmd.SET_MODE:
                self.mode = pl[0] if pl else 0
                self._ack(cmd, seq)
            elif cmd == P.Cmd.ACTION:
                act, arg = struct.unpack_from("<BH", pl)
                self._do_action(cmd, seq, act, arg)
            elif cmd == P.Cmd.AIM:
                yaw, off = struct.unpack_from("<ih", pl)
                self.yaw_target = max(self._p(107), min(self._p(108), yaw / 1000.0))
                self._ack(cmd, seq)
            elif cmd == P.Cmd.SET_TARGET:
                ttype, dist_cm, yaw = struct.unpack_from("<BHi", pl)
                self.target_type = ttype
                self.target_dist_m = dist_cm / 100.0
                self.yaw_target = max(self._p(107), min(self._p(108), yaw / 1000.0))
                self._ack(cmd, seq)
            elif cmd == P.Cmd.SET_TENSION:
                val = struct.unpack_from("<f", pl)[0] if len(pl) >= 4 else 0.0
                if self.state in (P.State.IDLE, P.State.MANUAL, P.State.FAULT):
                    self.tension_target = max(self._p(200), min(self._p(201), val))
                    if self.state != P.State.MANUAL:
                        self._enter(P.State.MANUAL)
                    self._ack(cmd, seq)
                else:
                    self._ack(cmd, seq, 3, self.state)
            elif cmd == P.Cmd.CALIB_WRITE:
                pts, k, b, quad = P.unpack_calib_write(pl)
                n = len(pts)
                self.params[700] = k
                self.params[701] = b
                self.params[702] = quad
                self.params[707] = self._p(707) + 1
                self._ack(cmd, seq, 0, int(self._p(707)))
                self._emit_event(1, 200, f"标定表已更新：{n} 点，k={k:.4f} b={b:.3f} q={quad:.5f}")
            elif cmd == P.Cmd.CALIB_POINT:
                self._ack(cmd, seq)
            elif cmd == P.Cmd.ESTOP:
                self._set_bit(P.IoBit.ESTOP_BTN, True)
                self.faults |= 1 << P.Fault.ESTOP_TRIGGERED
                self._enter(P.State.ESTOP)
                self._ack(cmd, seq)
            elif cmd == P.Cmd.CLEAR_FAULT:
                self.faults = 0
                self._set_bit(P.IoBit.LOAD_MOS, True)
                self._ack(cmd, seq)
                self._emit_event(1, 300, "故障已清除")
                if self.state == P.State.FAULT:
                    self._enter(P.State.IDLE)
            elif cmd == P.Cmd.MOTOR_TEST:
                mid, val, dur = struct.unpack_from("<BfH", pl)
                self._ack(cmd, seq)
                self._emit_event(1, 310, f"电机测试 ID={mid} 值={val:.2f} 时长={dur}ms")
            elif cmd == P.Cmd.VISION_TARGET:
                valid, yaw, pitch, dist = struct.unpack_from("<Bihi", pl)
                if valid:
                    self._set_bit(P.IoBit.VISION_LINK, True)
                    self.yaw_target = max(self._p(107), min(self._p(108), yaw / 1000.0))
                    self.target_dist_m = dist / 100.0
                else:
                    self._set_bit(P.IoBit.VISION_LINK, False)
                self._ack(cmd, seq)
            else:
                self._ack(cmd, seq, 1)
        except (struct.error, IndexError):
            self._ack(cmd, seq, 2)

    def _do_action(self, cmd: int, seq: int, act: int, arg: int) -> None:
        st = self.state
        if st == P.State.ESTOP and act not in (P.Action.RECOVER, P.Action.SELF_CHECK):
            self._ack(cmd, seq, 4, st)
            return

        if act == P.Action.SELF_CHECK:
            self._enter(P.State.SELF_CHECK)
        elif act in (P.Action.ARM_LOCKED, P.Action.CHARGE):
            if st in (P.State.IDLE, P.State.MANUAL, P.State.COOLDOWN):
                self.tension_target = self.planned_tension(self.target_dist_m)
                self._enter(P.State.ARMING)
            elif st == P.State.READY_LOCKED:
                pass
            else:
                self._ack(cmd, seq, 3, st)
                return
        elif act == P.Action.GATE_OPEN:
            if st == P.State.READY_LOCKED:
                self._enter(P.State.GATE_OPEN)
            else:
                self._ack(cmd, seq, 3, st)
                return
        elif act == P.Action.FIRE:
            if st in (P.State.GATE_OPEN, P.State.MANUAL):
                self._fire()
            else:
                self._ack(cmd, seq, 3, st)
                return
        elif act == P.Action.GATE_CLOSE:
            if st in (P.State.GATE_OPEN, P.State.FIRING):
                self._enter(P.State.GATE_CLOSE)
            else:
                self._ack(cmd, seq, 3, st)
                return
        elif act == P.Action.COOLDOWN:
            self._enter(P.State.COOLDOWN)
        elif act == P.Action.FEED:
            if st in (P.State.IDLE, P.State.COOLDOWN, P.State.MANUAL):
                self._set_bit(P.IoBit.MAGNET_ON, True)
                self._enter(P.State.FEEDING)
            else:
                self._ack(cmd, seq, 3, st)
                return
        elif act == P.Action.RELEASE_TENSION:
            self.tension_target = 0.0
            self._enter(P.State.IDLE)
        elif act == P.Action.HOME:
            self.yaw_target = self._p(106)
            self._ack(cmd, seq)
        elif act == P.Action.ESTOP:
            self._set_bit(P.IoBit.ESTOP_BTN, True)
            self.faults |= 1 << P.Fault.ESTOP_TRIGGERED
            self._enter(P.State.ESTOP)
        elif act == P.Action.RECOVER:
            if self._has(P.IoBit.ESTOP_BTN):
                self._set_bit(P.IoBit.ESTOP_BTN, False)
            self.faults &= ~(1 << P.Fault.ESTOP_TRIGGERED)
            self._set_bit(P.IoBit.LOAD_MOS, True)
            self._enter(P.State.IDLE)
        elif act == P.Action.ABORT:
            self.tension_target = 0.0
            self._enter(P.State.IDLE)
        self._ack(cmd, seq)

    # -------------------------------------------------------------------- 发射
    def _fire(self) -> None:
        self.shot_id = (self.shot_id + 1) & 0xFFFF
        self.shots += 1
        self.darts_left = max(0, self.darts_left - 1)
        dist = self.target_dist_m
        tension = self.tension if self.tension > 0 else self.tension_target

        yaw_err_deg = self.yaw - self.yaw_target + self.roll
        off_x = dist * 1000.0 * math.tan(math.radians(yaw_err_deg)) + self.rng.gauss(0, 6)
        off_y = 4.0 * (tension - self.ideal_tension(dist)) + self.rng.gauss(0, 7)
        hit = math.hypot(off_x, off_y) <= self._p(708)

        self._set_bit(P.IoBit.TRIGGER_ONLINE, True)
        self._fire_ts = time.monotonic()
        payload = struct.pack(
            "<HHfihhBB",
            self.shot_id,
            int(round(dist * 100)),
            tension,
            int(round(self.yaw * 1000)),
            int(round(off_x)),
            int(round(off_y)),
            1 if hit else 0,
            self.darts_left,
        )
        self._queue_frame(P.Cmd.SHOT_REPORT, payload, delay=0.03)
        self._emit_event(1 if hit else 2, 400,
                         f"第{self.shot_id}发 距离{dist:.2f}m 拉力{tension:.1f}kg "
                         f"落点({off_x:+.0f},{off_y:+.0f})mm {'命中' if hit else '未命中'}")
        self._enter(P.State.FIRING)

    # -------------------------------------------------------------------- 遥测
    def _telemetry_frame(self) -> bytes:
        vals = dict(
            tick_ms=self.tick_ms & 0xFFFFFFFF,
            state=self.state,
            mode=self.mode,
            faults=self.faults,
            yaw_mdeg=int(round(self.yaw * 1000)),
            yaw_target_mdeg=int(round(self.yaw_target * 1000)),
            roll_mdeg=int(round(self.roll * 1000)),
            pitch_mdeg=int(round(self.pitch * 1000)),
            tension_ckg=int(round(self.tension * 100)),
            tension_target_ckg=int(round(self.tension_target * 100)),
            m8010_cur_ca=int(round(self.cur_m8010 * 100)),
            yaw_cur_ca=int(round(self.cur_yaw * 100)),
            feed_cur_ca=int(round(self.cur_feed * 100)),
            m8010_temp=int(round(self.temp_m8010)),
            yaw_temp=int(round(self.temp_yaw)),
            feed_temp=int(round(self.temp_feed)),
            darts_left=self.darts_left,
            shots=self.shots,
            battery_mv=self.battery_mv,
            io_bits=self.io,
            shot_id=self.shot_id,
            cycle_ms=self.cycle_ms,
        )
        f = P.Frame(cmd=P.Cmd.TELEMETRY, seq=self._seq & 0xFF, payload=P.pack_telemetry(vals))
        self._seq += 1
        return f.to_bytes()

    def advance(self, dt: float) -> None:
        """按给定步长推进物理与状态机。

        `tick()` 按真实时间调用它；测试与离线推演可以快进，不必真的等待。
        """
        steps = max(1, int(dt / 0.005))
        for _ in range(steps):
            self._physics(dt / steps)

    def tick(self) -> bytes:
        """按真实时间推进模型，返回本次需要回传给上位机的字节流。"""
        now = time.monotonic()
        if self._last == 0.0:
            self._last = now
        dt = min(now - self._last, 0.2)
        self._last = now
        self.tick_ms = int((now - self._start) * 1000)

        self.advance(dt)

        out = bytearray()
        # 延迟帧
        keep = []
        for ts, data in self._pending:
            if ts <= now:
                out.extend(data)
            else:
                keep.append((ts, data))
        self._pending = keep

        # 遥测
        rate = max(1.0, self._p(802))
        self._tx_acc += dt
        if self._tx_acc >= 1.0 / rate:
            self._tx_acc = 0.0
            out.extend(self._telemetry_frame())
            if self._p(803) >= 0.5:
                txt = f"yaw={self.yaw:.3f} T={self.tension:.2f} st={self.state}"
                out.extend(P.Frame(P.Cmd.DEBUG_TEXT, self._seq & 0xFF, txt.encode()).to_bytes())
                self._seq += 1
        return bytes(out)
