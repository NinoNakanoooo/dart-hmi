"""总览：状态、时序、动作控制、电机与 I/O。"""
from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...core import protocol as P
from ...core.controller import Controller
from ..theme import LEVEL_COLORS, C
from ..widgets import Card, Kpi, Led, Meter, StatusPill, StepBar


class DashboardPage(QWidget):
    def __init__(self, ctl: Controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctl = ctl
        self._build()
        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._refresh)
        self._timer.start()

        ctl.event.connect(self._on_event)
        ctl.link_changed.connect(self._on_link)
        ctl.ack.connect(lambda a: None)

    # ------------------------------------------------------------------ 构建
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(12)

        title = QLabel("总览")
        title.setObjectName("PageTitle")
        hint = QLabel("镖架状态、发射时序与手动控制；所有动作均需下位机处于允许状态才会执行")
        hint.setObjectName("PageHint")
        root.addWidget(title)
        root.addWidget(hint)

        # ---- KPI
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(12)
        self.k_state = Kpi("运行状态", "", C["accent"])
        self.k_tension = Kpi("当前拉力", "kg", C["ok"])
        self.k_volt = Kpi("电池电压", "V", C["gold"])
        self.k_darts = Kpi("剩余镖数", "发", C["accent2"])
        self.k_cycle = Kpi("换弹周期", "s", C["purple"])
        for k in (self.k_state, self.k_tension, self.k_volt, self.k_darts, self.k_cycle):
            kpi_row.addWidget(k, 1)
        root.addLayout(kpi_row)

        # ---- 中部：左控制 / 右事件
        mid = QHBoxLayout()
        mid.setSpacing(12)

        left = QVBoxLayout()
        left.setSpacing(12)

        seq_card = Card("发射时序")
        self.steps = StepBar(["自检", "准备锁死", "开闸", "发射", "关闸", "冷却"])
        seq_card.body.addWidget(self.steps)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.pill_mode = StatusPill("模式 --", C["text_dim"])
        self.pill_gate = StatusPill("闸门 --", C["text_dim"])
        self.pill_bow = StatusPill("弓弦 --", C["text_dim"])
        self.pill_release = StatusPill("撒放 --", C["text_dim"])
        for p in (self.pill_mode, self.pill_gate, self.pill_bow, self.pill_release):
            row.addWidget(p)
        row.addStretch(1)
        seq_card.body.addLayout(row)
        left.addWidget(seq_card)

        act_card = Card("动作控制")
        grid = QGridLayout()
        grid.setSpacing(8)
        buttons = [
            ("自检", P.Action.SELF_CHECK, ""),
            ("蓄力 / 准备", P.Action.ARM_LOCKED, "Primary"),
            ("开闸", P.Action.GATE_OPEN, ""),
            ("发射", P.Action.FIRE, "Danger"),
            ("关闸", P.Action.GATE_CLOSE, ""),
            ("换弹", P.Action.FEED, ""),
            ("回零", P.Action.HOME, ""),
            ("泄力", P.Action.RELEASE_TENSION, ""),
            ("中止任务", P.Action.ABORT, "Ghost"),
            ("清除故障", -1, "Ghost"),
        ]
        for i, (text, act, kind) in enumerate(buttons):
            btn = QPushButton(text)
            if kind:
                btn.setObjectName(kind)
            btn.setMinimumHeight(38)
            if act == -1:
                btn.clicked.connect(self.ctl.clear_fault)
            elif act == P.Action.FIRE:
                btn.clicked.connect(self._fire)
            else:
                btn.clicked.connect(lambda _c=False, a=act: self.ctl.action(a))
            grid.addWidget(btn, i // 5, i % 5)
        act_card.body.addLayout(grid)
        left.addWidget(act_card)

        tgt_card = Card("目标与瞄准")
        trow = QHBoxLayout()
        trow.setSpacing(8)
        self.cmb_target = QComboBox()
        for k, v in P.TARGET_NAMES.items():
            self.cmb_target.addItem(f"{v}", k)
        self.spin_dist = QDoubleSpinBox()
        self.spin_dist.setRange(1.0, 40.0)
        self.spin_dist.setSingleStep(0.1)
        self.spin_dist.setDecimals(2)
        self.spin_dist.setSuffix(" m")
        self.spin_dist.setValue(16.0)
        self.spin_yaw = QDoubleSpinBox()
        self.spin_yaw.setRange(-25.0, 25.0)
        self.spin_yaw.setSingleStep(0.05)
        self.spin_yaw.setDecimals(3)
        self.spin_yaw.setSuffix(" °")
        btn_send = QPushButton("下发目标")
        btn_send.setObjectName("Primary")
        btn_aim = QPushButton("瞄准")
        btn_home = QPushButton("归零")
        trow.addWidget(QLabel("目标"))
        trow.addWidget(self.cmb_target, 2)
        trow.addWidget(QLabel("距离"))
        trow.addWidget(self.spin_dist, 2)
        trow.addWidget(QLabel("Yaw"))
        trow.addWidget(self.spin_yaw, 2)
        trow.addWidget(btn_send)
        trow.addWidget(btn_aim)
        trow.addWidget(btn_home)
        tgt_card.body.addLayout(trow)

        trow2 = QHBoxLayout()
        trow2.setSpacing(8)
        self.spin_manual = QDoubleSpinBox()
        self.spin_manual.setRange(0.0, 80.0)
        self.spin_manual.setSingleStep(0.5)
        self.spin_manual.setDecimals(2)
        self.spin_manual.setSuffix(" kg")
        btn_manual = QPushButton("下发手动拉力")
        self.lbl_plan = QLabel("解算拉力 --")
        self.lbl_plan.setObjectName("PageHint")
        trow2.addWidget(QLabel("手动拉力"))
        trow2.addWidget(self.spin_manual, 2)
        trow2.addWidget(btn_manual)
        trow2.addWidget(self.lbl_plan)
        trow2.addStretch(1)
        tgt_card.body.addLayout(trow2)
        left.addWidget(tgt_card)

        mid.addLayout(left, 3)

        ev_card = Card("实时事件")
        self.events = QListWidget()
        self.events.setAlternatingRowColors(True)
        self.events.setStyleSheet("QListWidget::item{padding:4px 6px;}")
        ev_card.body.addWidget(self.events, 1)
        self.lbl_ev_stat = QLabel("命中率 --   ·   延迟 --")
        self.lbl_ev_stat.setObjectName("PageHint")
        ev_card.body.addWidget(self.lbl_ev_stat)
        mid.addWidget(ev_card, 2)
        root.addLayout(mid, 1)

        # ---- 底部：电机 + IO
        bottom = QHBoxLayout()
        bottom.setSpacing(12)

        self.motors = {}
        for key, name, cmax, tkey in (
            ("m8010", "M8010 储能电机", 20.0, "max_current"),
            ("yaw", "2006 Yaw 电机", 8.0, ""),
            ("feed", "6020 转盘电机", 5.0, ""),
        ):
            card = Card(name)
            m_cur = Meter("电流", cmax, " A", warn=0.85)
            m_temp = Meter("温度", 100.0, " °C", warn=0.7)
            card.body.addWidget(m_cur)
            card.body.addWidget(m_temp)
            bottom.addWidget(card, 1)
            self.motors[key] = (m_cur, m_temp)

        io_card = Card("I/O 与执行机构")
        self.io_grid = QGridLayout()
        self.io_grid.setHorizontalSpacing(10)
        self.io_grid.setVerticalSpacing(4)
        self.io_widgets: dict[int, tuple[Led, QLabel]] = {}
        cols = 4
        for i, (bit, name) in enumerate(P.IO_NAMES.items()):
            led = Led("#2a3644", 8)
            lbl = QLabel(name)
            lbl.setStyleSheet(f"color:{C['text_faint']}; font-size:11px;")
            box = QWidget()
            h = QHBoxLayout(box)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(5)
            h.addWidget(led)
            h.addWidget(lbl)
            h.addStretch(1)
            self.io_grid.addWidget(box, i // cols, i % cols)
            self.io_widgets[bit] = (led, lbl)
        io_card.body.addLayout(self.io_grid)
        self.lbl_fault = QLabel("无故障")
        self.lbl_fault.setWordWrap(True)
        self.lbl_fault.setStyleSheet(f"color:{C['text_dim']}; font-size:11px;")
        io_card.body.addWidget(self.lbl_fault)
        bottom.addWidget(io_card, 2)

        root.addLayout(bottom)

        # ---- 连接
        btn_send.clicked.connect(self._send_target)
        btn_aim.clicked.connect(lambda: self.ctl.aim(self.spin_yaw.value()))
        btn_home.clicked.connect(lambda: self.ctl.aim(0.0))
        btn_manual.clicked.connect(lambda: self.ctl.set_tension(self.spin_manual.value()))
        self.cmb_target.currentIndexChanged.connect(self._target_changed)
        self._target_changed(0)

    # ------------------------------------------------------------------ 交互
    def _target_changed(self, _idx: int) -> None:
        ttype = self.cmb_target.currentData()
        if ttype == P.Target.SENTRY_POST:
            self.spin_dist.setValue(16.0)
        elif ttype == P.Target.BASE:
            self.spin_dist.setValue(25.6)

    def _send_target(self) -> None:
        self.ctl.set_target(self.cmb_target.currentData(), self.spin_dist.value(), self.spin_yaw.value())
        self.ctl.aim(self.spin_yaw.value())

    def _fire(self) -> None:
        if self.ctl.cfg.get("ui", "confirm_fire", True):
            ans = QMessageBox.question(
                self, "确认发射",
                f"确认对 {self.cmb_target.currentText()}（{self.spin_dist.value():.2f} m）执行发射？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if ans != QMessageBox.Yes:
                return
        self.ctl.action(P.Action.FIRE)

    # ------------------------------------------------------------------ 刷新
    def _on_link(self, ok: bool, _name: str) -> None:
        if not ok:
            self.k_state.set("离线", "未连接下位机", C["text_dim"])
            self.pill_mode.set_state("模式 --", C["text_dim"])
            for led, lbl in self.io_widgets.values():
                led.set_color("#2a3644")
                lbl.setStyleSheet(f"color:{C['text_faint']}; font-size:11px;")

    def _on_event(self, ev) -> None:
        from PySide6.QtGui import QColor

        color = LEVEL_COLORS.get(ev.level, C["text_dim"])
        item = QListWidgetItem(f"{ev.time_str}  {ev.text}")
        item.setToolTip(ev.text)
        item.setForeground(QColor(color))
        self.events.insertItem(0, item)
        while self.events.count() > 300:
            self.events.takeItem(self.events.count() - 1)

    def _refresh(self) -> None:
        tm = self.ctl.last_telemetry
        if not self.ctl.connected:
            return
        color = P.STATE_COLORS.get(tm.state, C["text_dim"])
        self.k_state.set(tm.state_name, f"模式 {P.MODE_NAMES.get(tm.mode, tm.mode)}", color)

        dt = tm.tension_target - tm.tension
        self.k_tension.set(
            f"{tm.tension:.1f}", f"目标 {tm.tension_target:.1f} kg   ·   偏差 {dt:+.2f}",
            C["ok"] if abs(dt) < 0.5 else C["warn"])
        v = tm.voltage
        vcolor = C["ok"] if v > self.ctl.param(600) / 1000 else C["danger"]
        self.k_volt.set(f"{v:.2f}", f"低压阈值 {self.ctl.param(600) / 1000:.1f} V", vcolor)
        self.k_darts.set(str(tm.darts_left), f"已发射 {tm.shots} 发", C["accent2"] if tm.darts_left else C["danger"])
        self.k_cycle.set(f"{tm.cycle_ms / 1000:.1f}" if tm.cycle_ms else "--",
                         "上一发完整循环", C["purple"])

        # 时序
        try:
            idx = P.AUTO_SEQUENCE.index(tm.state)
        except ValueError:
            idx = -1
        self.steps.set_active(idx)

        self.pill_mode.set_state(f"模式 {P.MODE_NAMES.get(tm.mode, '-')}", C["accent2"])
        gate_open = tm.io(P.IoBit.GATE_OPEN_LS)
        gate_closed = tm.io(P.IoBit.GATE_CLOSE_LS)
        if gate_open:
            self.pill_gate.set_state("闸门 开", C["ok"])
        elif gate_closed:
            self.pill_gate.set_state("闸门 关", C["text_dim"])
        else:
            self.pill_gate.set_state("闸门 中间", C["warn"])
        self.pill_bow.set_state("弓弦 满弓" if tm.io(P.IoBit.BOW_FULL) else "弓弦 未储能",
                                C["warn"] if tm.io(P.IoBit.BOW_FULL) else C["text_dim"])
        self.pill_release.set_state("撒放 就位" if tm.io(P.IoBit.RELEASE_READY) else "撒放 锁定",
                                    C["ok"] if tm.io(P.IoBit.RELEASE_READY) else C["text_faint"])

        # 电机
        cur, temp = self.motors["m8010"]
        cur.set_value(tm.m8010_cur_ca / 100.0)
        temp.set_value(float(tm.m8010_temp))
        cur, temp = self.motors["yaw"]
        cur.set_value(tm.yaw_cur_ca / 100.0)
        temp.set_value(float(tm.yaw_temp))
        cur, temp = self.motors["feed"]
        cur.set_value(tm.feed_cur_ca / 100.0)
        temp.set_value(float(tm.feed_temp))

        # IO
        for bit, (led, lbl) in self.io_widgets.items():
            on = tm.io(bit)
            led.set_color(C["ok"] if on else "#2a3644")
            lbl.setStyleSheet(f"color:{C['text'] if on else C['text_faint']}; font-size:11px;")

        faults = tm.fault_names()
        if faults:
            self.lbl_fault.setText("故障：" + " / ".join(faults))
            self.lbl_fault.setStyleSheet(f"color:{C['danger']}; font-size:11px;")
        else:
            self.lbl_fault.setText("无故障")
            self.lbl_fault.setStyleSheet(f"color:{C['text_dim']}; font-size:11px;")

        # 状态栏
        g_hit, g_total = self.ctl.session.passed_groups()
        self.lbl_ev_stat.setText(
            f"命中率 {self.ctl.session.hit_rate:.0f}%  ({self.ctl.session.hits}/{self.ctl.session.total})"
            f"   ·   达标组 {g_hit}/{g_total}   ·   延迟 {self.ctl.latency_ms:.0f} ms"
        )

        plan = self.ctl.planned_tension(self.spin_dist.value())
        self.lbl_plan.setText(f"解算拉力 {plan:.2f} kg  →  发射需 蓄力→开闸→发射")
        if not self.spin_manual.value():
            self.spin_manual.setValue(round(plan, 1))
