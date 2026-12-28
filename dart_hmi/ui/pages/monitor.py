"""通信监视：原始帧、统计、自定义发送。"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ...core import protocol as P
from ...core.controller import Controller
from ..theme import C
from ..widgets import Card, Kpi


class MonitorPage(QWidget):
    MAX_ROWS = 800

    def __init__(self, ctl: Controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctl = ctl
        self.paused = False
        self._queue: list[P.Frame] = []
        self._build()
        ctl.raw_frame.connect(self._on_frame)
        ctl.link_changed.connect(lambda *_: self._refresh_stats())

        self._timer = QTimer(self)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._flush)
        self._timer.start()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        head = QHBoxLayout()
        title = QLabel("通信监视")
        title.setObjectName("PageTitle")
        head.addWidget(title)
        head.addStretch(1)
        self.chk_telemetry = QCheckBox("显示遥测帧")
        head.addWidget(self.chk_telemetry)
        self.chk_noise = QCheckBox("显示心跳/延迟帧")
        self.chk_noise.setToolTip("心跳与 PING/PONG 每 100 ms~1 s 一次，默认隐藏以免刷屏")
        head.addWidget(self.chk_noise)
        self.btn_pause = QPushButton("暂停")
        self.btn_pause.setCheckable(True)
        self.btn_pause.setFixedWidth(64)
        self.btn_pause.toggled.connect(self._on_pause)
        head.addWidget(self.btn_pause)
        btn_clear = QPushButton("清空")
        btn_clear.setObjectName("Ghost")
        btn_clear.clicked.connect(self._clear)
        head.addWidget(btn_clear)
        root.addLayout(head)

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

        body = QHBoxLayout()
        body.setSpacing(12)

        table_card = Card("原始帧")
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["时间", "方向", "命令", "SEQ", "LEN", "负载 HEX"])
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 92)
        self.table.setColumnWidth(1, 54)
        self.table.setColumnWidth(2, 96)
        self.table.setColumnWidth(3, 54)
        self.table.setColumnWidth(4, 54)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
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
        ts = time.strftime("%H:%M:%S", time.localtime(f.ts or time.time()))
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
