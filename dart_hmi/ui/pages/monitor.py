"""通信监视：原始帧、统计、自定义发送、会话录制与回放。"""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...core import protocol as P
from ...core.config import LOG_DIR
from ...core.controller import Controller
from ...core.model import wall_time
from ..replay import ReplayPlayer
from ..theme import C
from ..widgets import Card, Kpi, PageHeader, make_table


class MonitorPage(QWidget):
    MAX_ROWS = 800

    def __init__(self, ctl: Controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctl = ctl
        self.paused = False
        self._queue: list[P.Frame] = []
        self._replay_name = ""
        self.player = ReplayPlayer(self)
        self._build()
        ctl.raw_frame.connect(self._on_frame)
        ctl.link_changed.connect(lambda *_: self._refresh_stats())

        self.player.frames_due.connect(self.ctl.inject_frames)
        self.player.progress.connect(self._on_replay_progress)
        self.player.finished.connect(self._on_replay_finished)

        self._timer = QTimer(self)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._flush)
        self._timer.start()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        head = PageHeader("通信监视", "帧格式 AA 55 | LEN | CMD | SEQ | PAYLOAD | CRC16；"
                                    "录制会保存双向原始帧，可离线原样回放")
        self.chk_telemetry = QCheckBox("显示遥测帧")
        head.add_action(self.chk_telemetry)
        self.chk_noise = QCheckBox("显示心跳/延迟帧")
        self.chk_noise.setToolTip("心跳与 PING/PONG 每 100 ms~1 s 一次，默认隐藏以免刷屏")
        head.add_action(self.chk_noise)
        self.btn_pause = QPushButton("暂停")
        self.btn_pause.setCheckable(True)
        self.btn_pause.setFixedWidth(64)
        self.btn_pause.toggled.connect(self._on_pause)
        head.add_action(self.btn_pause)
        btn_clear = QPushButton("清空")
        btn_clear.setObjectName("Ghost")
        btn_clear.clicked.connect(self._clear)
        head.add_action(btn_clear)
        root.addWidget(head)

        kpis = QHBoxLayout()
        kpis.setSpacing(12)
        self.k_rx = Kpi("接收字节", "B", C["accent2"])
        self.k_tx = Kpi("发送字节", "B", C["accent"])
        self.k_crc = Kpi("CRC 错误", "帧", C["danger"])
        self.k_lat = Kpi("往返延迟", "ms", C["ok"])
        self.k_fps = Kpi("帧率", "fps", C["purple"])
        for k in (self.k_rx, self.k_tx, self.k_crc, self.k_lat, self.k_fps):
            kpis.addWidget(k, 1)
        root.addLayout(kpis)

        rec = Card("会话录制 / 回放")
        rrow = QHBoxLayout()
        rrow.setSpacing(8)
        self.btn_record = QPushButton("● 开始录制")
        self.btn_record.setCheckable(True)
        self.btn_record.setToolTip("把收发原始帧写入 logs/session_*.dartrec.jsonl，可离线原样回放")
        self.btn_record.toggled.connect(self._toggle_record)
        rrow.addWidget(self.btn_record)
        self.lbl_record = QLabel("未录制")
        self.lbl_record.setObjectName("PageHint")
        rrow.addWidget(self.lbl_record)
        rrow.addSpacing(16)
        btn_open = QPushButton("打开录制…")
        btn_open.setObjectName("Ghost")
        btn_open.clicked.connect(self._open_recording)
        rrow.addWidget(btn_open)
        self.btn_play = QPushButton("▶ 回放")
        self.btn_play.setCheckable(True)
        self.btn_play.setEnabled(False)
        self.btn_play.toggled.connect(self._toggle_replay)
        rrow.addWidget(self.btn_play)
        rrow.addWidget(QLabel("倍速"))
        self.cmb_speed = QComboBox()
        self.cmb_speed.addItems(["0.5×", "1×", "2×", "4×"])
        self.cmb_speed.setCurrentIndex(1)
        self.cmb_speed.currentIndexChanged.connect(
            lambda i: setattr(self.player, "speed", [0.5, 1.0, 2.0, 4.0][i]))
        rrow.addWidget(self.cmb_speed)
        btn_stop_replay = QPushButton("停止回放")
        btn_stop_replay.setObjectName("Ghost")
        btn_stop_replay.clicked.connect(self._stop_replay)
        rrow.addWidget(btn_stop_replay)
        rrow.addStretch(1)
        self.lbl_replay = QLabel("未载入录制")
        self.lbl_replay.setObjectName("PageHint")
        rrow.addWidget(self.lbl_replay)
        rec.body.addLayout(rrow)
        root.addWidget(rec)

        body = QHBoxLayout()
        body.setSpacing(12)

        table_card = Card("原始帧")
        self.table = make_table(["时间", "方向", "命令", "SEQ", "LEN", "负载 HEX"],
                                widths=[92, 54, 96, 54, 54])
        self.table.setStyleSheet("font-family:'Cascadia Mono','Consolas',monospace; font-size:11px;")
        table_card.body.addWidget(self.table)
        body.addWidget(table_card, 5)

        side = QVBoxLayout()
        side.setSpacing(12)

        send_card = Card("自定义发送")
        g = QGridLayout()
        g.setSpacing(8)
        g.addWidget(QLabel("命令字"), 0, 0)
        self.edit_cmd = QLineEdit("0x12")
        self.edit_cmd.setPlaceholderText("如 0x12")
        g.addWidget(self.edit_cmd, 0, 1)
        g.addWidget(QLabel("负载 HEX"), 0, 2)
        self.edit_payload = QLineEdit()
        self.edit_payload.setPlaceholderText("如 01 00 00 00 00 00 00")
        g.addWidget(self.edit_payload, 0, 3)
        btn_send = QPushButton("发送")
        btn_send.setObjectName("Primary")
        btn_send.clicked.connect(self._send_custom)
        g.addWidget(btn_send, 0, 4)
        send_card.body.addLayout(g)

        quick = QHBoxLayout()
        quick.setSpacing(8)
        for text, cmd in (
            ("PING", P.Cmd.PING),
            ("读全部参数", P.Cmd.GET_ALL_PARAMS),
            ("清故障", P.Cmd.CLEAR_FAULT),
        ):
            b = QPushButton(text)
            b.setObjectName("Ghost")
            b.clicked.connect(lambda _c=False, c=cmd: self.ctl.send_raw(c, b""))
            quick.addWidget(b)
        quick.addStretch(1)
        send_card.body.addLayout(quick)
        self.lbl_send = QLabel("")
        self.lbl_send.setObjectName("PageHint")
        send_card.body.addWidget(self.lbl_send)
        side.addWidget(send_card)

        stat_card = Card("解析统计")
        sg = QGridLayout()
        sg.setVerticalSpacing(4)
        self.stat_labels: dict[str, QLabel] = {}
        for i, name in enumerate(["解析帧总数", "CRC 错误", "丢弃字节", "溢出帧", "遥测帧", "发射报告"]):
            lbl_name = QLabel(name)
            lbl_name.setStyleSheet(f"color:{C['text_dim']};")
            lbl_val = QLabel("0")
            lbl_val.setAlignment(Qt.AlignRight)
            sg.addWidget(lbl_name, i, 0)
            sg.addWidget(lbl_val, i, 1)
            self.stat_labels[name] = lbl_val
        stat_card.body.addLayout(sg)

        self.chk_debug = QCheckBox("显示下位机调试文本")
        self.chk_debug.toggled.connect(self._toggle_debug)
        stat_card.body.addWidget(self.chk_debug)
        side.addWidget(stat_card)

        hint = QLabel(
            "提示：帧格式为 AA 55 | LEN | CMD | SEQ | PAYLOAD | CRC16。\n"
            "发送自定义帧可用于验证下位机新增命令，无需改上位机。")
        hint.setWordWrap(True)
        hint.setObjectName("PageHint")
        side.addWidget(hint)
        side.addStretch(1)

        body.addLayout(side, 3)
        root.addLayout(body, 1)

        self._n_frames = 0
        self._n_tel = 0
        self._n_shot = 0
        self._t_last = time.monotonic()
        self._last_frames = 0

    # ------------------------------------------------------------------ 事件
    def _on_frame(self, f: P.Frame) -> None:
        self._n_frames += 1
        if f.cmd == P.Cmd.TELEMETRY:
            self._n_tel += 1
            if not self.chk_telemetry.isChecked():
                return
        elif f.cmd == P.Cmd.SHOT_REPORT:
            self._n_shot += 1
        if f.cmd in (P.Cmd.HEARTBEAT, P.Cmd.PING, P.Cmd.PONG) and not self.chk_noise.isChecked():
            return
        if not self.paused:
            self._queue.append(f)

    def _flush(self) -> None:
        if not self._queue:
            self._refresh_stats()
            return
        batch, self._queue = self._queue[-200:], []
        self.table.setUpdatesEnabled(False)
        for f in batch:
            self.table.insertRow(0)
            self._fill_row(0, f)
        while self.table.rowCount() > self.MAX_ROWS:
            self.table.removeRow(self.table.rowCount() - 1)
        self.table.setUpdatesEnabled(True)
        self._refresh_stats()

    def _fill_row(self, row: int, f: P.Frame) -> None:
        ts = time.strftime("%H:%M:%S", time.localtime(wall_time(f.ts or time.monotonic())))
        vals = [f"{ts}.{int(((f.ts or time.time()) % 1) * 1000):03d}",
                "TX →" if f.direction == "tx" else "← RX",
                f"0x{f.cmd:02X} {f.cmd_name}", str(f.seq), str(len(f.payload)), f.hex]
        for c, v in enumerate(vals):
            item = QTableWidgetItem(v)
            if c == 1:
                item.setForeground(QColor(C["accent"] if f.direction == "tx" else C["accent2"]))
                item.setTextAlignment(Qt.AlignCenter)
            elif c in (3, 4):
                item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(row, c, item)

    def _refresh_stats(self) -> None:
        crc, overflow, dropped = self.ctl.link.parser_errors
        self.k_rx.set(str(self.ctl.link.rx_bytes))
        self.k_tx.set(str(self.ctl.link.tx_bytes))
        self.k_crc.set(str(crc), "帧同步错误" if crc else "链路干净",
                       C["danger"] if crc else C["ok"])
        self.k_lat.set(f"{self.ctl.latency_ms:.0f}",
                       "正常" if self.ctl.latency_ms < 50 else "偏高",
                       C["ok"] if self.ctl.latency_ms < 50 else C["warn"])

        now = time.monotonic()
        if now - self._t_last >= 1.0:
            self._fps = (self._n_frames - self._last_frames) / (now - self._t_last)
            self._last_frames = self._n_frames
            self._t_last = now
        self.k_fps.set(f"{getattr(self, '_fps', 0):.0f}")

        self.stat_labels["解析帧总数"].setText(str(self._n_frames))
        self.stat_labels["CRC 错误"].setText(str(crc))
        self.stat_labels["丢弃字节"].setText(str(dropped))
        self.stat_labels["溢出帧"].setText(str(overflow))
        self.stat_labels["遥测帧"].setText(str(self._n_tel))
        self.stat_labels["发射报告"].setText(str(self._n_shot))

        # 录制状态可能由命令面板 / 关闭流程改变，这里统一把按钮与文本拉回真实状态
        active = self.ctl.recorder.active
        if self.btn_record.isChecked() != active:
            self.btn_record.blockSignals(True)
            self.btn_record.setChecked(active)
            self.btn_record.setText("■ 停止录制" if active else "● 开始录制")
            self.btn_record.setObjectName("Danger" if active else "")
            self.btn_record.style().unpolish(self.btn_record)
            self.btn_record.style().polish(self.btn_record)
            self.btn_record.blockSignals(False)
            if not active:
                self.lbl_record.setText("已停止录制")
        if active:
            self.lbl_record.setText(self.ctl.recorder.summary())
        if self.ctl.replaying:
            self.k_lat.set("—", "回放不计延迟", C["text_dim"])

    def _on_pause(self, paused: bool) -> None:
        self.paused = paused
        self.btn_pause.setText("继续" if paused else "暂停")

    def _clear(self) -> None:
        self.table.setRowCount(0)
        self._queue.clear()

    def _toggle_debug(self, on: bool) -> None:
        self.ctl.set_param(803, 1.0 if on else 0.0)

    def _send_custom(self) -> None:
        try:
            cmd = int(self.edit_cmd.text().strip(), 16)
            raw = bytes.fromhex(self.edit_payload.text().replace(",", " ").strip())
        except ValueError as exc:
            self.lbl_send.setText(f"格式错误：{exc}")
            return
        self.ctl.send_raw(cmd, raw)
        self.lbl_send.setText(f"已发送 CMD=0x{cmd:02X}  负载 {len(raw)} 字节")

    # ------------------------------------------------------------- 录制 / 回放
    def _toggle_record(self, on: bool) -> None:
        if on:
            path = self.ctl.record_start()
            if path is None:
                self.btn_record.setChecked(False)
                return
            self.btn_record.setText("■ 停止录制")
            self.btn_record.setObjectName("Danger")
            self.lbl_record.setText(f"→ {path.name}")
        else:
            if not self.ctl.recorder.active:
                return
            path = self.ctl.record_stop()
            self.btn_record.setText("● 开始录制")
            self.btn_record.setObjectName("")
            self.lbl_record.setText(f"已保存 {path.name}" if path else "未录制")
        self.btn_record.style().unpolish(self.btn_record)
        self.btn_record.style().polish(self.btn_record)

    def _open_recording(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "打开会话录制", str(LOG_DIR), "DART HMI 录制 (*.jsonl);;所有文件 (*)")
        if not path:
            return
        if self.ctl.link.is_open:
            ans = QMessageBox.question(
                self, "回放前断开", "回放会接管界面数据，是否断开当前串口连接？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ans != QMessageBox.Yes:
                return
            self.ctl.close()
        try:
            info = self.player.load(path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "无法打开录制", str(exc))
            return
        self._replay_name = Path(path).name
        self.btn_play.setEnabled(True)
        self.lbl_replay.setToolTip(path)
        self.lbl_replay.setText(f"{Path(path).name} · {info.frames} 帧 · {info.duration:.1f} s")
        self.btn_play.setChecked(True)          # 载入即开始回放

    def _toggle_replay(self, on: bool) -> None:
        if on:
            if not self.player.loaded:
                self.btn_play.setChecked(False)
                return
            self.ctl.begin_replay(f"回放 {self._replay_name}")
            self.player.play()
            self.btn_play.setText("⏸ 暂停")
        else:
            self.player.pause()
            self.btn_play.setText("▶ 回放")

    def _stop_replay(self) -> None:
        self.player.stop()
        self.btn_play.setChecked(False)
        if self.ctl.replaying:
            self.ctl.end_replay("回放已停止")
        if self.player.loaded:
            self.lbl_replay.setText(f"回放已停止 · {self.player.info.frames if self.player.info else 0} 帧")

    def _on_replay_progress(self, t: float, total: float) -> None:
        pct = (t / total * 100.0) if total > 0 else 0.0
        self.lbl_replay.setText(f"回放 {t:6.1f} / {total:.1f} s · {pct:.0f}%")

    def _on_replay_finished(self) -> None:
        self.btn_play.setChecked(False)
        if self.ctl.replaying:
            self.ctl.end_replay("回放结束")
        self.lbl_replay.setText("回放结束 · 可拖动重播或打开其他录制")
