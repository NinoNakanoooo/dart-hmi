"""实时波形：上下分图（力学量 / Yaw 角度）、多通道、发射标记、CSV 导出。"""
from __future__ import annotations

import csv
import time
from pathlib import Path

import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ...core.controller import Controller
from ...core.model import WAVE_CHANNELS, EventRecord
from ..theme import C
from ..widgets import DragSpinBox

pg.setConfigOptions(antialias=True)
pg.setConfigOption("background", "#0d1319")
pg.setConfigOption("foreground", "#8a9bb0")

# 角度类通道单独画在下图，避免被拉力/电流的数值量级压平
ANGLE_KEYS = {"yaw", "yaw_target", "yaw_err"}


class WaveformPage(QWidget):
    def __init__(self, ctl: Controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctl = ctl
        self.paused = False
        self.show_marks = True
        self.curves: dict[str, pg.PlotDataItem] = {}
        self._marks: list[pg.InfiniteLine] = []
        self._build()

        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._update)
        self._timer.start()

    # ------------------------------------------------------------------ 构建
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        title = QLabel("实时波形")
        title.setObjectName("PageTitle")
        hint = QLabel("上图为拉力 / 电流 / 温度 / 电压，下图为 Yaw 角度；红色虚线为发射时刻")
        hint.setObjectName("PageHint")
        root.addWidget(title)
        root.addWidget(hint)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(QLabel("时间窗"))
        self.spin_win = DragSpinBox()
        self.spin_win.setRange(2.0, 120.0)
        self.spin_win.setValue(float(self.ctl.cfg.get("ui", "wave_window_s", 20.0)))
        self.spin_win.setSingleStep(5.0)
        self.spin_win.setSuffix(" s")
        self.spin_win.setFixedWidth(90)
        bar.addWidget(self.spin_win)

        self.btn_pause = QPushButton("暂停")
        self.btn_pause.setCheckable(True)
        self.btn_pause.setFixedWidth(64)
        self.btn_pause.toggled.connect(self._on_pause)
        bar.addWidget(self.btn_pause)

        self.btn_marks = QPushButton("发射标记")
        self.btn_marks.setCheckable(True)
        self.btn_marks.setChecked(True)
        self.btn_marks.toggled.connect(self._on_marks)
        bar.addWidget(self.btn_marks)

        btn_clear = QPushButton("清空")
        btn_clear.clicked.connect(self._clear)
        bar.addWidget(btn_clear)

        btn_csv = QPushButton("导出 CSV")
        btn_csv.clicked.connect(self._export)
        bar.addWidget(btn_csv)

        bar.addStretch(1)
        self.lbl_rate = QLabel("采样率 --")
        self.lbl_rate.setObjectName("PageHint")
        bar.addWidget(self.lbl_rate)
        root.addLayout(bar)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(2)
        self.checks: dict[str, QCheckBox] = {}
        default_on = {"yaw", "yaw_target", "tension", "tension_target"}
        for i, (key, (name, unit, color)) in enumerate(WAVE_CHANNELS.items()):
            cb = QCheckBox(f"{name} ({unit})")
            cb.setChecked(key in default_on)
            cb.setStyleSheet(f"QCheckBox{{color:{color};}}")
            cb.toggled.connect(self._apply_visibility)
            grid.addWidget(cb, i // 4, i % 4)
            self.checks[key] = cb
        root.addLayout(grid)

        split = QSplitter(Qt.Vertical)
        self.plot = self._new_plot("力学量")
        self.plot2 = self._new_plot("Yaw 角度", units="°")
        split.addWidget(self.plot)
        split.addWidget(self.plot2)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 1)
        split.setSizes([420, 150])
        split.setStyleSheet(f"QSplitter::handle{{background:{C['border_soft']};height:4px;}}")
        root.addWidget(split, 1)

        self._build_curves()

        vals = QWidget()
        self.val_grid = QGridLayout(vals)
        self.val_grid.setContentsMargins(0, 0, 0, 0)
        self.val_grid.setHorizontalSpacing(18)
        self.val_grid.setVerticalSpacing(1)
        self.val_labels: dict[str, QLabel] = {}
        for i, (key, (name, _unit, color)) in enumerate(WAVE_CHANNELS.items()):
            lbl = QLabel(f"{name} --")
            lbl.setStyleSheet(f"color:{color}; font-size:11px;")
            self.val_labels[key] = lbl
            self.val_grid.addWidget(lbl, i // 6, i % 6)
        root.addWidget(vals)

    def _new_plot(self, title: str, units: str = "") -> pg.PlotWidget:
        pw = pg.PlotWidget(title=title)
        pw.showGrid(x=True, y=True, alpha=0.18)
        pw.setMenuEnabled(False)
        pw.getAxis("bottom").setPen(pg.mkPen("#2a3b4e"))
        pw.getAxis("left").setPen(pg.mkPen("#2a3b4e"))
        if units:
            pw.setLabel("left", units=units)
        pw.setTitle(title, color=C["text_dim"], size="9pt")
        return pw

    # ------------------------------------------------------------------ 曲线
    def _build_curves(self) -> None:
        for p in (self.plot, self.plot2):
            p.clear()
            p.addLegend(offset=(8, 6), labelTextColor=C["text_dim"],
                        brush=(16, 28, 38, 200), pen=pg.mkPen("#22303f"))
        self.curves.clear()
        self._marks.clear()
        for key, (name, unit, color) in WAVE_CHANNELS.items():
            target = self.plot2 if key in ANGLE_KEYS else self.plot
            curve = target.plot([], [], pen=pg.mkPen(color, width=1.6), name=f"{name} ({unit})")
            self.curves[key] = curve
        self._apply_visibility()

    def _apply_visibility(self) -> None:
        for key, curve in self.curves.items():
            curve.setVisible(self.checks[key].isChecked())

    def _on_pause(self, paused: bool) -> None:
        self.paused = paused
        self.btn_pause.setText("继续" if paused else "暂停")

    def _on_marks(self, on: bool) -> None:
        self.show_marks = on
        if not on:
            for line in self._marks:
                self.plot.removeItem(line)
                line.setParentItem(None)
            self._marks.clear()

    def _clear(self) -> None:
        self.ctl.wave.clear()
        for c in self.curves.values():
            c.setData([], [])

    # ------------------------------------------------------------------ 刷新
    def _update(self) -> None:
        if self.paused:
            return
        win = self.spin_win.value()
        now = time.monotonic()

        for key, curve in self.curves.items():
            if not self.checks[key].isChecked():
                continue
            t, y = self.ctl.wave.series(key, win)
            if len(t):
                curve.setData(t - now, y)

        while len(self._marks) > 0:
            self.plot.removeItem(self._marks.pop())
        if self.show_marks:
            for ts, _sid in self.ctl.session.shot_marks[-64:]:
                if now - ts <= win:
                    line = pg.InfiniteLine(
                        angle=90, pen=pg.mkPen(C["danger"], width=1, style=Qt.DashLine))
                    line.setPos(ts - now)
                    self.plot.addItem(line)
                    self._marks.append(line)

        self.plot.setXRange(-win, 0, padding=0)
        self.plot2.setXRange(-win, 0, padding=0)

        rate = self.ctl.wave.sample_rate()
        self.lbl_rate.setText(f"采样率 {rate:.0f} Hz  ·  样本 {self.ctl.wave.count}")

        tm = self.ctl.last_telemetry
        vals = {
            "yaw": f"{tm.yaw:.3f}°", "yaw_target": f"{tm.yaw_target:.3f}°",
            "yaw_err": f"{tm.yaw_err:+.3f}°", "tension": f"{tm.tension:.2f} kg",
            "tension_target": f"{tm.tension_target:.2f} kg",
            "cur_m8010": f"{tm.m8010_cur_ca / 100:.2f} A", "cur_yaw": f"{tm.yaw_cur_ca / 100:.2f} A",
            "cur_feed": f"{tm.feed_cur_ca / 100:.2f} A", "temp_m8010": f"{tm.m8010_temp} °C",
            "battery": f"{tm.voltage:.2f} V", "cycle": f"{tm.cycle_ms} ms",
        }
        for key, lbl in self.val_labels.items():
            lbl.setText(f"{WAVE_CHANNELS[key][0]} {vals.get(key, '--')}")

    # ------------------------------------------------------------------ 导出
    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "导出波形", f"wave_{time.strftime('%Y%m%d_%H%M%S')}.csv", "CSV (*.csv)")
        if not path:
            return
        keys = [k for k, cb in self.checks.items() if cb.isChecked()] or list(WAVE_CHANNELS)
        t, _ = self.ctl.wave.series("yaw")
        if not len(t):
            return
        cols = {k: self.ctl.wave.series(k)[1] for k in keys}
        with open(Path(path), "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["相对时间(s)"] + [f"{WAVE_CHANNELS[k][0]}({WAVE_CHANNELS[k][1]})" for k in keys])
            t0 = t[0]
            for i in range(len(t)):
                w.writerow([f"{t[i] - t0:.3f}"] + [f"{cols[k][i]:.4f}" for k in keys])
        self.ctl.event.emit(EventRecord(time.time(), 1, 0, f"波形已导出：{path}"))
