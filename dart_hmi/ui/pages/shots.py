"""发射记录：明细表、分组达标统计、散布图。"""
from __future__ import annotations

import math
import time
from pathlib import Path

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from ...core.controller import Controller
from ...core.model import EventRecord
from ..theme import C
from ..widgets import Card, Kpi

pg.setConfigOptions(antialias=True)


class ShotsPage(QWidget):
    def __init__(self, ctl: Controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctl = ctl
        self._build()
        ctl.shot.connect(lambda _r: self.refresh())

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        head = QHBoxLayout()
        title = QLabel("发射记录")
        title.setObjectName("PageTitle")
        head.addWidget(title)
        head.addStretch(1)
        btn_refresh = QPushButton("刷新")
        btn_refresh.setObjectName("Ghost")
        btn_refresh.clicked.connect(self.refresh)
        head.addWidget(btn_refresh)
        btn_csv = QPushButton("导出 CSV")
        btn_csv.clicked.connect(self._export)
        head.addWidget(btn_csv)
        btn_clear = QPushButton("清空记录")
        btn_clear.setObjectName("Ghost")
        btn_clear.clicked.connect(self._clear)
        head.addWidget(btn_clear)
        root.addLayout(head)

        hint = QLabel("验收口径：每局 4 发为 1 组，命中 ≥ 3 发（75%）视为达标；散布需小于一块装甲板宽度")
        hint.setObjectName("PageHint")
        root.addWidget(hint)

        kpis = QHBoxLayout()
        kpis.setSpacing(12)
        self.k_total = Kpi("总发射", "发", C["accent2"])
        self.k_hit = Kpi("命中", "发", C["ok"])
        self.k_rate = Kpi("命中率", "%", C["ok"])
        self.k_group = Kpi("达标组", "组", C["purple"])
        self.k_disp = Kpi("最近组散布", "mm", C["gold"])
        for k in (self.k_total, self.k_hit, self.k_rate, self.k_group, self.k_disp):
            kpis.addWidget(k, 1)
        root.addLayout(kpis)

        body = QHBoxLayout()
        body.setSpacing(12)

        table_card = Card("发射明细")
        self.table = QTableWidget(0, 10)
        self.table.setHorizontalHeaderLabels(
            ["序号", "时间", "距离(m)", "拉力(kg)", "Yaw(°)", "X偏移", "Y偏移", "半径(mm)", "命中", "剩余"])
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        table_card.body.addWidget(self.table)
        body.addWidget(table_card, 5)

        right = QVBoxLayout()
        right.setSpacing(12)
        plot_card = Card("落点散布（靶面视图，单位 mm）")
        self.plot = pg.PlotWidget()
        self.plot.setAspectLocked(True)
        self.plot.showGrid(x=True, y=True, alpha=0.2)
        self.plot.setYRange(300, -300)      # 靶面视图：向上为正
        self.plot.setMenuEnabled(False)
        self.plot.setXRange(-300, 300)
        self.plot.setYRange(-300, 300)
        self.circle = pg.PlotDataItem(pen=pg.mkPen(C["ok"], width=1.5, style=Qt.DashLine))
        self.plot.addItem(self.circle)
        self.cross_h = pg.InfiniteLine(angle=0, pen=pg.mkPen("#2a3b4e"))
        self.cross_v = pg.InfiniteLine(angle=90, pen=pg.mkPen("#2a3b4e"))
        self.plot.addItem(self.cross_h)
        self.plot.addItem(self.cross_v)
        self.scatter = pg.ScatterPlotItem(size=11, pen=pg.mkPen("#0d1319"))
        self.plot.addItem(self.scatter)
        plot_card.body.addWidget(self.plot)
        right.addWidget(plot_card, 1)

        group_card = Card("分组达标")
        self.gtable = QTableWidget(0, 5)
        self.gtable.setHorizontalHeaderLabels(["组号", "发数", "命中", "命中率", "达标"])
        self.gtable.verticalHeader().setVisible(False)
        self.gtable.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.gtable.setEditTriggers(QTableWidget.NoEditTriggers)
        self.gtable.setMaximumHeight(170)
        group_card.body.addWidget(self.gtable)
        right.addWidget(group_card)

        body.addLayout(right, 4)
        root.addLayout(body, 1)

        self.refresh()

    # ------------------------------------------------------------------ 刷新
    def refresh(self) -> None:
        s = self.ctl.session
        self.k_total.set(str(s.total), f"最近 {(s.last_shot().time_str if s.last_shot() else '--')}")
        self.k_hit.set(str(s.hits))
        color = C["ok"] if s.hit_rate >= 75 else (C["warn"] if s.hit_rate >= 50 else C["danger"])
        self.k_rate.set(f"{s.hit_rate:.0f}", f"{s.hits}/{s.total}", color)
        passed, total = s.passed_groups()
        self.k_group.set(f"{passed}/{total}", "每组 4 发需中 3 发",
                         C["ok"] if total and passed == total else C["text_dim"])
        disp = s.dispersion_mm()
        target = self.ctl.param(709)
        self.k_disp.set(f"{disp:.0f}", f"验收 {target:.0f} mm",
                        C["ok"] if disp <= target else C["danger"])

        # 明细表
        rows = s.shots[::-1]
        self.table.setRowCount(len(rows))
        for r, shot in enumerate(rows):
            vals = [str(shot.shot_id), shot.time_str, f"{shot.distance_m:.2f}", f"{shot.tension_kg:.2f}",
                    f"{shot.yaw_deg:.3f}", f"{shot.off_x_mm:+d}", f"{shot.off_y_mm:+d}",
                    f"{shot.offset_mm:.1f}", "命中" if shot.hit else "未中", str(shot.darts_left)]
            for c, v in enumerate(vals):
                item = QTableWidgetItem(v)
                item.setTextAlignment(Qt.AlignCenter)
                if c == 8:
                    item.setForeground(QColor(C["ok"] if shot.hit else C["danger"]))
                self.table.setItem(r, c, item)

        # 散布
        if s.shots:
            xs = [x.off_x_mm for x in s.shots]
            ys = [x.off_y_mm for x in s.shots]
            brushes = [pg.mkBrush(C["ok"] if x.hit else C["danger"]) for x in s.shots]
            self.scatter.setData(xs, ys, brush=brushes)
            m = max(200.0, max(abs(v) for v in xs + ys) * 1.15)
            self.plot.setXRange(-m, m)
            self.plot.setYRange(m, -m)
        else:
            self.scatter.setData([], [])

        thr = self.ctl.param(708)
        theta = [i * math.pi / 90 for i in range(181)]
        self.circle.setData([thr * math.cos(t) for t in theta],
                            [thr * math.sin(t) for t in theta])

        # 分组
        groups = s.groups()
        self.gtable.setRowCount(len(groups))
        for r, g in enumerate(groups):
            vals = [str(g["index"]), f"{g['shots']}/4", str(g["hits"]),
                    f"{g['rate']:.0f}%", "达标" if g["passed"] else ("待完成" if not g["complete"] else "未达标")]
            for c, v in enumerate(vals):
                item = QTableWidgetItem(v)
                item.setTextAlignment(Qt.AlignCenter)
                if c == 4:
                    item.setForeground(QColor(
                        C["ok"] if g["passed"] else (C["text_faint"] if not g["complete"] else C["danger"])))
                self.gtable.setItem(r, c, item)

    # ------------------------------------------------------------------ 操作
    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "导出发射记录", f"shots_{time.strftime('%Y%m%d_%H%M%S')}.csv", "CSV (*.csv)")
        if path:
            self.ctl.export_shots_csv(Path(path))
            self.ctl.event.emit(EventRecord(time.time(), 1, 0, f"发射记录已导出：{path}"))

    def _clear(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        if QMessageBox.question(self, "清空记录", "清空本次会话的发射记录与统计？",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            self.ctl.session.clear()
            self.refresh()
