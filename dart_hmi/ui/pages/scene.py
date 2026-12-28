"""赛场场景：官方场地俯视图、比赛计时、飞镖窗口、阶段战术与目标下发。"""
from __future__ import annotations

import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...core import protocol as P
from ...core.controller import Controller
from ...core.match import (
    FIELD_LEN_M,
    FIELD_WIDTH_M,
    HIT_EFFECTS,
    SCENE_NOTES,
    TACTIC_HINTS,
    TARGET_DISTANCE,
    MatchClock,
    Window,
    fmt_time,
)
from ...core.model import EventRecord
from ..theme import C
from ..widgets import Card, Kpi, StatusPill

# 场地元素坐标（米，原点在己方左下角）
POS_BASE_OWN = (1.0, 5.8, 2.2, 3.4)        # x, y, w, h
POS_LAUNCHER = (4.3, 6.3, 1.8, 2.4)
POS_OUTPOST = (18.0, 7.5)
POS_BASE_ENEMY = (25.4, 5.8, 2.2, 3.4)
GAIN_POINTS = [
    ("制高点", (2.6, 2.4), C["purple"]),
    ("补给区", (6.2, 11.8), C["ok"]),
    ("隧道", (14.0, 3.0), C["accent2"]),
    ("资源站", (14.0, 11.6), C["gold"]),
]


class FieldBoard(QWidget):
    """场地俯视图，点击前哨站/基地可切换打击目标。"""

    target_clicked = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.selected = P.Target.SENTRY_POST
        self.setMinimumHeight(320)
        self.setMouseTracking(True)
        self._hover = 0
        self._rects: dict[int, QRectF] = {}
        self.impacts: list[tuple[float, float, bool]] = []
        self._fx: tuple[float, float, float, bool] | None = None
        self._fx_timer = QTimer(self)
        self._fx_timer.setInterval(33)
        self._fx_timer.timeout.connect(self._fx_tick)

    # ------------------------------------------------------------ 坐标换算
    def _scale(self) -> tuple[float, float, float, float]:
        pad = 26.0
        w = self.width() - pad * 2
        h = self.height() - pad * 2
        sx = w / FIELD_LEN_M
        sy = h / FIELD_WIDTH_M
        return pad, pad, sx, sy

    def _pt(self, x: float, y: float) -> QPointF:
        px, py, sx, sy = self._scale()
        return QPointF(px + x * sx, py + y * sy)

    def _rect(self, box: tuple[float, float, float, float]) -> QRectF:
        a = self._pt(box[0], box[1])
        b = self._pt(box[0] + box[2], box[1] + box[3])
        return QRectF(a, b)

    def set_impacts(self, items: list[tuple[float, float, bool]]) -> None:
        """实测落点：(距离 m, 横向偏移 m, 是否命中)。"""
        self.impacts = list(items)
        self.update()

    def flash(self, x: float, y: float, ok: bool) -> None:
        """场地上的命中反馈：一圈扩散波纹。"""
        self._fx = (time.monotonic(), x, y, ok)
        self._fx_timer.start()

    def _fx_tick(self) -> None:
        if self._fx is None or time.monotonic() - self._fx[0] > 0.9:
            self._fx = None
            self._fx_timer.stop()
        self.update()

    # ------------------------------------------------------------------ 绘制
    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        px, py, sx, sy = self._scale()
        field = QRectF(px, py, FIELD_LEN_M * sx, FIELD_WIDTH_M * sy)

        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#0b141b"))
        p.drawRoundedRect(self.rect(), 8, 8)

        # 半场底色
        p.setBrush(QColor(76, 154, 255, 14))
        p.drawRect(QRectF(px, py, field.width() / 2, field.height()))
        p.setBrush(QColor(229, 72, 77, 12))
        p.drawRect(QRectF(px + field.width() / 2, py, field.width() / 2, field.height()))

        # 网格（每 1 m）
        p.setPen(QPen(QColor(38, 58, 74, 90), 1))
        for i in range(1, int(FIELD_LEN_M)):
            x = px + i * sx
            p.drawLine(QPointF(x, py), QPointF(x, py + field.height()))
        for j in range(1, int(FIELD_WIDTH_M)):
            y = py + j * sy
            p.drawLine(QPointF(px, y), QPointF(px + field.width(), y))

        # 外框与中线
        p.setPen(QPen(QColor("#2f465c"), 1.5))
        p.setBrush(Qt.NoBrush)
        p.drawRect(field)
        p.setPen(QPen(QColor("#3d5a72"), 1.2, Qt.DashLine))
        p.drawLine(QPointF(px + field.width() / 2, py), QPointF(px + field.width() / 2, py + field.height()))

        # 己方基地 / 发射区
        p.setPen(QPen(QColor(C["accent2"]), 1.5))
        p.setBrush(QColor(76, 154, 255, 26))
        p.drawRect(self._rect(POS_BASE_OWN))
        p.setPen(QPen(QColor(C["accent"]), 1.8))
        p.setBrush(QColor(18, 181, 203, 40))
        p.drawRect(self._rect(POS_LAUNCHER))

        # 增益点
        for name, (gx, gy), color in GAIN_POINTS:
            c = self._pt(gx, gy)
            p.setPen(QPen(QColor(color), 1.4))
            p.setBrush(QColor(color + "33"))
            p.drawEllipse(c, 7, 7)

        # 敌方前哨站
        op = self._pt(*POS_OUTPOST)
        sel_out = self.selected == P.Target.SENTRY_POST
        p.setPen(QPen(QColor(C["warn"]), 2.4 if sel_out else 1.6))
        p.setBrush(QColor(245, 166, 35, 55 if sel_out else 28))
        p.drawEllipse(op, 12, 12)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(C["warn"]), 1))
        p.drawEllipse(op, 20, 20)

        # 敌方基地
        base_rect = self._rect(POS_BASE_ENEMY)
        sel_base = self.selected == P.Target.BASE
        p.setPen(QPen(QColor(C["danger"]), 2.4 if sel_base else 1.6))
        p.setBrush(QColor(229, 72, 77, 55 if sel_base else 28))
        p.drawRect(base_rect)

        # 弹道
        src = self._pt(POS_LAUNCHER[0] + POS_LAUNCHER[2] / 2, POS_LAUNCHER[1] + POS_LAUNCHER[3] / 2)
        dst = op if sel_out else base_rect.center()
        p.setPen(QPen(QColor(C["accent"]), 1.6, Qt.DashLine))
        p.drawLine(src, dst)
        mid = QPointF((src.x() + dst.x()) / 2, (src.y() + dst.y()) / 2)
        dist = TARGET_DISTANCE["前哨站" if sel_out else "基地"]

        # 实测落点：横向偏移映射到场地 y 轴；同距离档才画，避免混档
        ty = POS_OUTPOST[1] if sel_out else POS_BASE_ENEMY[1] + POS_BASE_ENEMY[3] / 2
        hits = [it for it in self.impacts if abs(it[0] - dist) < 0.45]
        if hits:
            lats = [it[1] for it in hits]
            sigma = 0.0
            if len(lats) >= 3:
                mean = sum(lats) / len(lats)
                sigma = (sum((v - mean) ** 2 for v in lats) / len(lats)) ** 0.5
                radius = max(10.0, 2.0 * sigma * sy)
                p.setPen(QPen(QColor(18, 181, 203, 170), 1.1, Qt.DashLine))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(dst, radius, radius)
            for dist_i, lat_m, ok in hits:
                q = self._pt(dist_i, ty + lat_m)
                p.setPen(QPen(QColor("#0b141b"), 1.2))
                p.setBrush(QColor(C["ok"] if ok else C["danger"]))
                p.drawEllipse(q, 3.8, 3.8)

            hits_n = sum(1 for it in hits if it[2])
            note = f"{hits_n}/{len(hits)} 命中"
            if sigma > 0:
                note += f" · 2σ {2 * sigma * 1000:.0f} mm"
            f3 = QFont(self.font())
            f3.setPointSizeF(8.0)
            p.setFont(f3)
            p.setPen(QPen(QColor(C["text_dim"])))
            p.drawText(QRectF(dst.x() - 80, dst.y() - 50, 160, 16), Qt.AlignCenter, note)

        # 命中反馈波纹
        if self._fx is not None:
            t0, fx_x, fx_y, ok = self._fx
            k = min(1.0, (time.monotonic() - t0) / 0.8)
            color = QColor(C["ok"] if ok else C["danger"])
            ring = QColor(color)
            ring.setAlpha(int(225 * (1 - k)))
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(ring, 2.2))
            q = self._pt(fx_x, fx_y)
            p.drawEllipse(q, 6 + 44 * k, 6 + 44 * k)
            if k < 0.35:
                glow = QColor(color)
                glow.setAlpha(int(150 * (1 - k / 0.35)))
                p.setPen(Qt.NoPen)
                p.setBrush(glow)
                p.drawEllipse(q, 7, 7)
        f = QFont(self.font())
        f.setPointSizeF(8.5)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QPen(QColor(C["accent"])))
        p.drawText(QRectF(mid.x() - 30, mid.y() - 18, 60, 16), Qt.AlignCenter, f"{dist:.1f} m")

        # 文字标注
        f2 = QFont(self.font())
        f2.setPointSizeF(8.0)
        p.setFont(f2)
        p.setPen(QPen(QColor(C["text_dim"])))
        base_own_rect = self._rect(POS_BASE_OWN)
        p.drawText(base_own_rect.adjusted(0, -18, 0, -4), Qt.AlignCenter, "己方基地")
        launcher_rect = self._rect(POS_LAUNCHER)
        p.setPen(QPen(QColor(C["accent"])))
        p.drawText(launcher_rect.adjusted(-12, 4, 12, 4), Qt.AlignCenter, "镖")
        p.drawText(QRectF(launcher_rect.left() - 26, launcher_rect.bottom() + 2, 90, 14),
                   Qt.AlignCenter, "飞镖发射区")
        p.setPen(QPen(QColor(C["text_dim"])))
        p.drawText(QRectF(op.x() - 40, op.y() + 16, 80, 16), Qt.AlignCenter, "敌方前哨站")
        p.drawText(base_rect.adjusted(0, -18, 0, -4), Qt.AlignCenter, "敌方基地")
        for name, (gx, gy), color in GAIN_POINTS:
            c = self._pt(gx, gy)
            p.setPen(QPen(QColor(color)))
            p.drawText(QRectF(c.x() - 30, c.y() - 24, 60, 14), Qt.AlignCenter, name)

        # 场地尺寸
        p.setPen(QPen(QColor(C["text_faint"])))
        p.drawText(QRectF(px, py - 20, field.width(), 16), Qt.AlignRight,
                   f"场地 {FIELD_LEN_M:.0f} m × {FIELD_WIDTH_M:.0f} m")

        # 命中热点
        self._rects[P.Target.SENTRY_POST] = QRectF(op.x() - 20, op.y() - 20, 40, 40)
        self._rects[P.Target.BASE] = base_rect

        # 提示
        p.setPen(QPen(QColor(C["text_faint"])))
        p.drawText(QRectF(px, py + field.height() + 4, field.width(), 18), Qt.AlignLeft,
                   "点击前哨站 / 基地可切换打击目标")

    # ------------------------------------------------------------------ 交互
    def mousePressEvent(self, ev) -> None:  # noqa: N802
        pos = ev.position()
        for ttype, rect in self._rects.items():
            if rect.contains(pos):
                self.selected = ttype
                self.update()
                self.target_clicked.emit(ttype)
                return

    def set_selected(self, ttype: int) -> None:
        self.selected = ttype
        self.update()


class ScenePage(QWidget):
    def __init__(self, ctl: Controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctl = ctl
        self.clock = MatchClock()
        self._last = time.monotonic()
        self._build()

        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._update)
        self._timer.start()

        ctl.shot.connect(lambda _r: self._refresh_hits())
        self._seen_shots: int | None = None      # 首次刷新只对账，不播旧弹的波纹
        self._refresh_hits()

    # ------------------------------------------------------------------ 构建
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        head = QHBoxLayout()
        title = QLabel("赛场场景")
        title.setObjectName("PageTitle")
        head.addWidget(title)
        head.addStretch(1)
        self.pill_window = StatusPill("窗口 关闭", C["text_dim"])
        head.addWidget(self.pill_window)
        self.pill_phase = StatusPill("准备期", C["accent2"])
        head.addWidget(self.pill_phase)
        root.addLayout(head)

        hint = QLabel("按官方场地尺寸与 27 赛季规则搭建的指挥视图：选目标 → 下发 → 蓄力 → 开闸 → 发射")
        hint.setObjectName("PageHint")
        root.addWidget(hint)

        body = QHBoxLayout()
        body.setSpacing(12)

        left = QVBoxLayout()
        left.setSpacing(12)

        mid_grid = QGridLayout()
        mid_grid.setSpacing(12)
        self.k_target = Kpi("当前打击目标", "", C["accent"])
        self.k_dist = Kpi("标定距离", "m", C["accent2"])
        self.k_tension = Kpi("解算拉力", "kg", C["ok"])
        self.k_darts = Kpi("剩余镖数", "发", C["warn"])
        self.k_hits = Kpi("命中前哨站/基地", "次", C["purple"])
        for i, k in enumerate((self.k_target, self.k_dist, self.k_tension, self.k_darts, self.k_hits)):
            mid_grid.addWidget(k, 0, i)
        left.addLayout(mid_grid)

        field_card = Card("场地俯视图")
        self.board = FieldBoard()
        self.board.target_clicked.connect(self._on_target_clicked)
        field_card.body.addWidget(self.board, 1)

        act = QHBoxLayout()
        act.setSpacing(8)
        self.btn_target = QPushButton("下发打击目标")
        self.btn_target.setObjectName("Primary")
        self.btn_target.clicked.connect(self._send_target)
        act.addWidget(self.btn_target)
        self.btn_rush = QPushButton("开局速攻（蓄力）")
        self.btn_rush.clicked.connect(self._rush)
        act.addWidget(self.btn_rush)
        self.btn_gate = QPushButton("开闸")
        self.btn_gate.clicked.connect(lambda: self.ctl.action(P.Action.GATE_OPEN))
        act.addWidget(self.btn_gate)
        self.btn_fire = QPushButton("发射")
        self.btn_fire.setObjectName("Danger")
        self.btn_fire.clicked.connect(lambda: self.ctl.action(P.Action.FIRE))
        act.addWidget(self.btn_fire)
        act.addStretch(1)
        field_card.body.addLayout(act)
        left.addWidget(field_card, 1)
        body.addLayout(left, 5)

        right = QVBoxLayout()
        right.setSpacing(12)

        clock_card = Card("比赛计时")
        self.lbl_clock = QLabel("7:00")
        f = QFont()
        f.setPointSize(34)
        f.setBold(True)
        self.lbl_clock.setFont(f)
        self.lbl_clock.setStyleSheet(f"color:{C['text']};")
        self.lbl_clock.setAlignment(Qt.AlignCenter)
        clock_card.body.addWidget(self.lbl_clock)
        self.lbl_clock_sub = QLabel("未开始 · 共 7:00")
        self.lbl_clock_sub.setObjectName("PageHint")
        self.lbl_clock_sub.setAlignment(Qt.AlignCenter)
        clock_card.body.addWidget(self.lbl_clock_sub)

        crow = QHBoxLayout()
        crow.setSpacing(8)
        self.btn_start = QPushButton("开始")
        self.btn_start.setObjectName("Primary")
        self.btn_start.clicked.connect(self._toggle_clock)
        crow.addWidget(self.btn_start)
        btn_reset = QPushButton("重置")
        btn_reset.setObjectName("Ghost")
        btn_reset.clicked.connect(self._reset_clock)
        crow.addWidget(btn_reset)
        clock_card.body.addLayout(crow)

        wrow = QHBoxLayout()
        wrow.setSpacing(6)
        wrow.addWidget(QLabel("窗口1"))
        self.spin_w1 = self._time_spin(30, 180)
        wrow.addWidget(self.spin_w1)
        wrow.addWidget(QLabel("窗口2"))
        self.spin_w2 = self._time_spin(210, 420)
        wrow.addWidget(self.spin_w2)
        clock_card.body.addLayout(wrow)
        self.spin_w1.valueChanged.connect(self._apply_windows)
        self.spin_w2.valueChanged.connect(self._apply_windows)

        self.lbl_window = QLabel("窗口时间按官方赛前通告填入，可在此调整")
        self.lbl_window.setObjectName("PageHint")
        self.lbl_window.setWordWrap(True)
        clock_card.body.addWidget(self.lbl_window)
        right.addWidget(clock_card)

        hint_card = Card("阶段战术")
        self.lbl_tactic = QLabel("")
        self.lbl_tactic.setWordWrap(True)
        self.lbl_tactic.setStyleSheet(f"color:{C['text']}; line-height:1.6;")
        hint_card.body.addWidget(self.lbl_tactic)
        right.addWidget(hint_card)

        effect_card = Card("命中收益")
        eff = QLabel("")
        eff.setWordWrap(True)
        eff.setText("<br>".join(
            f"<span style='color:{C['accent']}'>·</span> <b>{a}</b>：{b}" for a, b in HIT_EFFECTS))
        eff.setStyleSheet(f"color:{C['text_dim']}; font-size:12px; line-height:1.7;")
        effect_card.body.addWidget(eff)
        right.addWidget(effect_card)

        note_card = Card("规则要点")
        note = QLabel("")
        note.setWordWrap(True)
        note.setText("<br>".join(f"· {t}" for t in SCENE_NOTES))
        note.setStyleSheet(f"color:{C['text_faint']}; font-size:11px; line-height:1.7;")
        note_card.body.addWidget(note)
        right.addWidget(note_card)
        right.addStretch(1)

        body.addLayout(right, 4)
        root.addLayout(body, 1)

        self._apply_windows()
        self._on_target_clicked(P.Target.SENTRY_POST)
        self._update_tactic()

    def _time_spin(self, start: float, end: float) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setRange(0, 420)
        sp.setDecimals(0)
        sp.setSingleStep(10)
        sp.setSuffix(" s")
        sp.setValue(end)
        sp.setToolTip(f"窗口结束时刻（秒）；起始默认从 {fmt_time(start)} 起")
        return sp

    # ------------------------------------------------------------------ 计时
    def _toggle_clock(self) -> None:
        if self.clock.running:
            self.clock.pause()
        else:
            self.clock.start()
        self.btn_start.setText("暂停" if self.clock.running else "继续")

    def _reset_clock(self) -> None:
        self.clock.reset()
        self.btn_start.setText("开始")

    def _apply_windows(self) -> None:
        self.clock.windows = [Window(30, self.spin_w1.value()), Window(210, self.spin_w2.value())]
        if self.clock.elapsed < 30:
            self.clock.windows[0].start_s = 30

    def _update(self) -> None:
        now = time.monotonic()
        dt, self._last = now - self._last, now
        self.clock.tick(min(dt, 1.0))

        self.lbl_clock.setText(fmt_time(self.clock.remaining))
        phase_name, _s, _e, _d = self.clock.phase
        self.pill_phase.set_state(phase_name, C["warn"] if phase_name == "前期" else C["accent2"])

        idx = self.clock.window_index()
        if idx:
            self.pill_window.set_state(f"窗口{idx} 开启 剩 {fmt_time(self.clock.window_remaining())}", C["ok"])
        elif self.clock.next_window():
            self.pill_window.set_state(f"窗口 关闭 · {fmt_time(self.clock.until_next_window())} 后开启", C["text_dim"])
        else:
            self.pill_window.set_state("窗口 已结束", C["danger"])

        if self.clock.finished:
            self.lbl_clock_sub.setText("比赛结束")
        elif self.clock.running:
            self.lbl_clock_sub.setText(f"进行中 · 已用 {fmt_time(self.clock.elapsed)}")
        else:
            self.lbl_clock_sub.setText(f"{'暂停' if self.clock.elapsed else '未开始'} · 共 7:00")

        self._update_tactic()
        self.k_darts.set(str(self.ctl.last_telemetry.darts_left), "每局 4 发",
                         C["ok"] if self.ctl.last_telemetry.darts_left else C["danger"])

    # ------------------------------------------------------------------ 目标
    def _on_target_clicked(self, ttype: int) -> None:
        name = "前哨站" if ttype == P.Target.SENTRY_POST else "基地"
        dist = TARGET_DISTANCE[name]
        self.k_target.set(name, "点击场地切换")
        self.k_dist.set(f"{dist:.1f}", "16 m / 25.6 m 标准距离")
        self.k_tension.set(f"{self.ctl.planned_tension(dist):.1f}", "按当前标定解算")
        self._selected = ttype

    def _send_target(self) -> None:
        ttype = getattr(self, "_selected", P.Target.SENTRY_POST)
        name = "前哨站" if ttype == P.Target.SENTRY_POST else "基地"
        self.ctl.set_target(ttype, TARGET_DISTANCE[name], 0.0)
        self.ctl.aim(0.0, 0.0)
        self.ctl.event.emit(EventRecord(
            time.time(), 1, 0, f"已下发打击目标：{name} {TARGET_DISTANCE[name]:.1f} m"))

    def _rush(self) -> None:
        self._send_target()
        self.ctl.action(P.Action.ARM_LOCKED)

    def _update_tactic(self) -> None:
        phase_name = self.clock.phase[0]
        items = TACTIC_HINTS.get(phase_name, [])
        self.lbl_tactic.setText(
            f"<b style='color:{C['accent']}'>{phase_name}</b><br>"
            + "<br>".join(f"· {t}" for t in items))

    def _refresh_hits(self) -> None:
        n = 0
        for s in self.ctl.session.shots:
            if s.hit and abs(s.distance_m - TARGET_DISTANCE["前哨站"]) < 0.3:
                n += 1
            elif s.hit and abs(s.distance_m - TARGET_DISTANCE["基地"]) < 0.3:
                n += 1
        self.k_hits.set(str(n), "有效命中次数")
        view = getattr(self, "board", None)
        if view is not None:                 # __init__ 首次调用时视图还没建好
            shots = self.ctl.session.shots
            view.set_impacts([(s.distance_m, s.off_x_mm / 1000.0, s.hit) for s in shots])
            if self._seen_shots is not None and len(shots) > self._seen_shots:
                last = shots[-1]
                ty = (POS_OUTPOST[1] if abs(last.distance_m - TARGET_DISTANCE["前哨站"]) < 0.3
                      else POS_BASE_ENEMY[1] + POS_BASE_ENEMY[3] / 2)
                view.flash(last.distance_m, ty + last.off_x_mm / 1000.0, last.hit)
            self._seen_shots = len(shots)
            view.update()
