"""赛前自检：下位机自检结果 + 上位机侧实时门限检查。"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from ...core import protocol as P
from ...core.controller import Controller
from ...core.model import EventRecord
from ..theme import C
from ..widgets import Card, Kpi


class SelfCheckPage(QWidget):
    def __init__(self, ctl: Controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctl = ctl
        self._cells: dict[int, tuple[QLabel, QLabel]] = {}
        self._build()
        ctl.selfcheck_result.connect(self._on_result)
        ctl.link_changed.connect(lambda *_: self._refresh())

        self._timer = QTimer(self)
        self._timer.setInterval(300)
        self._timer.timeout.connect(self._refresh)
        self._timer.start()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        head = QHBoxLayout()
        title = QLabel("赛前自检")
        title.setObjectName("PageTitle")
        head.addWidget(title)
        head.addStretch(1)
        self.btn_run = QPushButton("执行下位机自检")
        self.btn_run.setObjectName("Primary")
        self.btn_run.setMinimumHeight(34)
        self.btn_run.clicked.connect(self._run)
        head.addWidget(self.btn_run)
        root.addLayout(head)

        hint = QLabel("自检分两部分：下位机上报的硬件自检项，以及上位机依据遥测判定的上场门限")
        hint.setObjectName("PageHint")
        root.addWidget(hint)

        kpis = QHBoxLayout()
        kpis.setSpacing(12)
        self.k_pass = Kpi("通过项", "/12", C["ok"])
        self.k_fail = Kpi("未通过", "项", C["danger"])
        self.k_lat = Kpi("通信延迟", "ms", C["accent2"])
        self.k_verdict = Kpi("上场判断", "", C["accent"])
        for k in (self.k_pass, self.k_fail, self.k_lat, self.k_verdict):
            kpis.addWidget(k, 1)
        root.addLayout(kpis)

        body = QHBoxLayout()
        body.setSpacing(12)

        card = Card("下位机自检项")
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        for i, (bit, name, desc) in enumerate(P.SELFCHECK_ITEMS):
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(8)
            icon = QLabel("—")
            icon.setFixedWidth(20)
            icon.setAlignment(Qt.AlignCenter)
            icon.setStyleSheet(f"color:{C['text_faint']}; font-size:15px; font-weight:700;")
            text = QLabel(f"<b>{name}</b><br><span style='color:{C['text_faint']};font-size:11px;'>{desc}</span>")
            text.setWordWrap(True)
            h.addWidget(icon)
            h.addWidget(text, 1)
            grid.addWidget(row, i // 3, i % 3)
            self._cells[bit] = (icon, text)
        card.body.addLayout(grid)
        card.body.addStretch(1)
        body.addWidget(card, 3)

        card2 = Card("上场门限检查")
        self.gate_rows: dict[str, tuple[QLabel, QLabel]] = {}
        gl = QGridLayout()
        gl.setVerticalSpacing(6)
        gl.setHorizontalSpacing(10)
        for i, name in enumerate([
            "通信链路与延迟", "电池电压", "剩余镖数", "故障位", "急停释放",
            "触发装置", "视觉链路", "限位状态", "标定版本",
        ]):
            icon = QLabel("—")
            icon.setFixedWidth(18)
            icon.setAlignment(Qt.AlignCenter)
            lbl = QLabel(name)
            lbl.setStyleSheet(f"color:{C['text_dim']};")
            gl.addWidget(icon, i, 0)
            gl.addWidget(lbl, i, 1)
            self.gate_rows[name] = (icon, lbl)
        card2.body.addLayout(gl)
        card2.body.addStretch(1)
        self.lbl_advice = QLabel("")
        self.lbl_advice.setWordWrap(True)
        self.lbl_advice.setObjectName("PageHint")
        card2.body.addWidget(self.lbl_advice)
        body.addWidget(card2, 2)

        root.addLayout(body, 1)

    # ------------------------------------------------------------------ 动作
    def _run(self) -> None:
        if not self.ctl.connected:
            self.lbl_advice.setText("未连接下位机，无法执行自检")
            return
        for icon, _ in self._cells.values():
            icon.setText("…")
            icon.setStyleSheet(f"color:{C['text_dim']}; font-size:14px;")
        self.ctl.action(P.Action.SELF_CHECK)
        self.ctl.event.emit(EventRecord(time.time(), 1, 0, "已下发自检指令"))

    def _on_result(self, passed: int, failed: int) -> None:
        for bit, (icon, _text) in self._cells.items():
            if failed & (1 << bit):
                icon.setText("✕")
                icon.setStyleSheet(f"color:{C['danger']}; font-size:15px; font-weight:700;")
            elif passed & (1 << bit):
                icon.setText("✓")
                icon.setStyleSheet(f"color:{C['ok']}; font-size:15px; font-weight:700;")
            else:
                icon.setText("—")
                icon.setStyleSheet(f"color:{C['text_faint']}; font-size:15px;")
        n_pass = bin(passed).count("1")
        n_fail = bin(failed).count("1")
        self.k_pass.set(str(n_pass), f"共 {len(P.SELFCHECK_ITEMS)} 项", C["ok"])
        self.k_fail.set(str(n_fail), "需处理后才能上场", C["ok"] if not n_fail else C["danger"])

    # ------------------------------------------------------------------ 刷新
    def _refresh(self) -> None:
        tm = self.ctl.last_telemetry
        conn = self.ctl.connected
        self.k_lat.set(f"{self.ctl.latency_ms:.0f}" if conn else "--", "往返时延",
                       C["ok"] if self.ctl.latency_ms < 50 else C["warn"])

        checks: dict[str, bool] = {}
        checks["通信链路与延迟"] = conn and self.ctl.latency_ms < 80
        checks["电池电压"] = tm.voltage >= self.ctl.param(600) / 1000.0
        checks["剩余镖数"] = tm.darts_left > 0
        checks["故障位"] = tm.faults == 0
        checks["急停释放"] = not tm.io(P.IoBit.ESTOP_BTN)
        checks["触发装置"] = tm.io(P.IoBit.TRIGGER_ONLINE)
        checks["视觉链路"] = tm.io(P.IoBit.VISION_LINK)
        checks["限位状态"] = not (tm.io(P.IoBit.GATE_OPEN_LS) and tm.io(P.IoBit.GATE_CLOSE_LS))
        checks["标定版本"] = self.ctl.param(707) > 0

        n_ok = 0
        for name, (icon, lbl) in self.gate_rows.items():
            ok = checks.get(name, False) and conn
            n_ok += int(ok)
            icon.setText("✓" if ok else "✕")
            icon.setStyleSheet(f"color:{C['ok'] if ok else C['danger']}; font-weight:700;")
            lbl.setStyleSheet(f"color:{C['text'] if ok else C['text_faint']};")
        self._gate_ok = n_ok

        if not conn:
            self.k_verdict.set("离线", "请先连接", C["text_dim"])
            self.lbl_advice.setText("未连接到运动主控，无法判断是否可上场。")
            return
        if n_ok == len(checks):
            self.k_verdict.set("可上场", "全部门限通过", C["ok"])
            self.lbl_advice.setText("全部检查通过，可进入发射区；建议再确认标定版本与镖体电量。")
        else:
            self.k_verdict.set("需处理", f"{len(checks) - n_ok} 项未通过", C["danger"])
            bad = [k for k, (i, _) in self.gate_rows.items() if i.text() != "✓"]
            self.lbl_advice.setText("未通过：" + " / ".join(bad))
