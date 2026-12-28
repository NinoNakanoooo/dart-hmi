"""标定拟合：射击取样 -> 最小二乘拟合“拉力—距离” -> 下发 / 保存。"""
from __future__ import annotations

import csv
import math
import time
from pathlib import Path

import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...core import protocol as P
from ...core.calibration import CalibPoint, fit
from ...core.controller import Controller
from ...core.model import EventRecord
from ...core.report import group_stats, quality_of, write_calibration_report
from ..theme import C
from ..widgets import Card, PageHeader, make_table

pg.setConfigOptions(antialias=True)


class CalibrationPage(QWidget):
    def __init__(self, ctl: Controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctl = ctl
        self._fit = None
        self._fire_pending = False
        self._fire_deadline = 0.0
        self._build()
        self._reload_table()

        self._poll = QTimer(self)
        self._poll.setInterval(50)
        self._poll.timeout.connect(self._poll_fire)
        self._poll.start()

        ctl.shot.connect(self._on_shot)
        ctl.telemetry.connect(self._on_telemetry)

    # ------------------------------------------------------------------ 构建
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        root.addWidget(PageHeader(
            "标定与拟合",
            "按赛季规划标定流程：给定距离与拉力射击 → 记录落点偏移 → 最小二乘拟合拉力-距离关系 → 下发下位机"))

        body = QHBoxLayout()
        body.setSpacing(12)
        left = QVBoxLayout()
        left.setSpacing(12)

        # ---- 标定射击
        shoot = Card("标定射击")
        g = QGridLayout()
        g.setSpacing(8)
        g.addWidget(QLabel("目标距离"), 0, 0)
        self.spin_dist = QDoubleSpinBox()
        self.spin_dist.setRange(1.0, 40.0)
        self.spin_dist.setDecimals(2)
        self.spin_dist.setSingleStep(0.1)
        self.spin_dist.setValue(16.0)
        self.spin_dist.setSuffix(" m")
        g.addWidget(self.spin_dist, 0, 1)

        g.addWidget(QLabel("设定拉力"), 0, 2)
        self.spin_tension = QDoubleSpinBox()
        self.spin_tension.setRange(0.0, 80.0)
        self.spin_tension.setDecimals(2)
        self.spin_tension.setSingleStep(0.5)
        self.spin_tension.setValue(ctl_plan(self.ctl, 16.0))
        self.spin_tension.setSuffix(" kg")
        g.addWidget(self.spin_tension, 0, 3)

        btn_suggest = QPushButton("用拟合值")
        btn_suggest.setObjectName("Ghost")
        btn_suggest.clicked.connect(self._suggest)
        g.addWidget(btn_suggest, 0, 4)

        preset = QHBoxLayout()
        preset.setSpacing(6)
        preset.addWidget(QLabel("赛规预设"))
        for name, dist in (("前哨站 16 m", 16.0), ("基地 25.6 m", 25.6)):
            b = QPushButton(name)
            b.setObjectName("Ghost")
            b.clicked.connect(lambda _c=False, d=dist: self._preset(d))
            preset.addWidget(b)
        preset.addStretch(1)
        g.addLayout(preset, 2, 0, 1, 5)

        self.chk_auto_record = QCheckBox("命中后自动记录")
        self.chk_auto_record.setChecked(True)
        self.chk_auto_record.setToolTip("只把落入命中阈值内的落点自动加入标定点，避免脱靶弹污染拟合")
        g.addWidget(self.chk_auto_record, 1, 0, 1, 2)

        self.btn_shoot = QPushButton("一键标定射击")
        self.btn_shoot.setObjectName("Primary")
        self.btn_shoot.setMinimumHeight(34)
        self.btn_shoot.clicked.connect(self._shoot)
        g.addWidget(self.btn_shoot, 1, 3, 1, 2)
        shoot.body.addLayout(g)
        self.lbl_shoot = QLabel("就绪")
        self.lbl_shoot.setObjectName("PageHint")
        shoot.body.addWidget(self.lbl_shoot)
        left.addWidget(shoot)

        # ---- 标定点表
        pts = Card("标定点")
        self.table = make_table(
            ["距离(m)", "拉力(kg)", "偏移X(mm)", "偏移Y(mm)", "半径(mm)", "备注"],
            widths=[80, 84, 88, 88, 80])
        self.table.setMinimumHeight(180)
        pts.body.addWidget(self.table)

        prow = QHBoxLayout()
        prow.setSpacing(8)
        for text, slot, kind in (
            ("从最近发射取样", self._sample_last, "Primary"),
            ("手动添加", self._add_manual, ""),
            ("删除选中", self._remove_selected, ""),
            ("清空", self._clear_points, "Ghost"),
            ("导出", self._export_points, "Ghost"),
        ):
            b = QPushButton(text)
            if kind:
                b.setObjectName(kind)
            b.clicked.connect(slot)
            prow.addWidget(b)
        prow.addStretch(1)
        pts.body.addLayout(prow)
        left.addWidget(pts, 1)

        # ---- Roll 零点
        roll = Card("Roll 水平偏移零点")
        rrow = QHBoxLayout()
        rrow.setSpacing(8)
        rrow.addWidget(QLabel("采样发数"))
        self.spin_n = QSpinBox()
        self.spin_n.setRange(1, 10)
        self.spin_n.setValue(3)
        rrow.addWidget(self.spin_n)
        self.btn_roll = QPushButton("采样并计算")
        self.btn_roll.clicked.connect(self._roll_calib)
        rrow.addWidget(self.btn_roll)
        self.btn_roll_write = QPushButton("写入零点")
        self.btn_roll_write.setObjectName("Primary")
        self.btn_roll_write.clicked.connect(self._roll_write)
        rrow.addWidget(self.btn_roll_write)
        rrow.addStretch(1)
        roll.body.addLayout(rrow)
        self.lbl_roll = QLabel("均值偏移 --")
        self.lbl_roll.setObjectName("PageHint")
        roll.body.addWidget(self.lbl_roll)
        left.addWidget(roll)

        body.addLayout(left, 5)

        # ---- 拟合
        right = QVBoxLayout()
        right.setSpacing(12)
        fitcard = Card("最小二乘拟合")
        frow = QHBoxLayout()
        frow.setSpacing(8)
        frow.addWidget(QLabel("拟合阶次"))
        self.cmb_order = QComboBox()
        self.cmb_order.addItems(["线性  T = k·d + b", "二次  T = a·d² + k·d + b"])
        frow.addWidget(self.cmb_order, 1)
        btn_fit = QPushButton("执行拟合")
        btn_fit.setObjectName("Primary")
        btn_fit.clicked.connect(self._do_fit)
        frow.addWidget(btn_fit)
        self.btn_write = QPushButton("下发标定表")
        self.btn_write.setObjectName("Danger")
        self.btn_write.clicked.connect(self._write)
        frow.addWidget(self.btn_write)
        btn_report = QPushButton("导出报告")
        btn_report.setObjectName("Ghost")
        btn_report.setToolTip("生成自包含 HTML：拟合曲线、残差、分组统计与结论建议")
        btn_report.clicked.connect(self._export_report)
        frow.addWidget(btn_report)
        fitcard.body.addLayout(frow)

        self.lbl_formula = QLabel("尚未拟合")
        self.lbl_formula.setStyleSheet(
            f"color:{C['accent']}; font-family:'Cascadia Mono',Consolas,monospace; font-size:15px; font-weight:600;")
        fitcard.body.addWidget(self.lbl_formula)
        self.lbl_fit_stat = QLabel("R² --  ·  RMSE --  ·  点数 --")
        self.lbl_fit_stat.setObjectName("PageHint")
        fitcard.body.addWidget(self.lbl_fit_stat)
        self.lbl_quality = QLabel("质量评分 --")
        self.lbl_quality.setStyleSheet(f"color:{C['text_faint']}; font-size:12px;")
        fitcard.body.addWidget(self.lbl_quality)
        right.addWidget(fitcard)

        self.plot = pg.PlotWidget()
        self.plot.setLabel("bottom", "距离", units="m")
        self.plot.setLabel("left", "拉力", units="kg")
        # 固定左侧轴宽，否则 pyqtgraph 会把刻度数字旋转 90° 省空间
        self.plot.getAxis("left").setWidth(54)
        self.plot.getAxis("left").setStyle(autoExpandTextSpace=True)
        self.plot.showGrid(x=True, y=True, alpha=0.2)
        self.plot.setMenuEnabled(False)
        self.plot.getAxis("bottom").setPen(pg.mkPen("#2a3b4e"))
        self.plot.getAxis("left").setPen(pg.mkPen("#2a3b4e"))
        self.scatter = pg.ScatterPlotItem(size=9, brush=pg.mkBrush(C["accent"]),
                                          pen=pg.mkPen("#0d1319", width=1))
        self.plot.addItem(self.scatter)
        self.curve_fit = self.plot.plot([], [], pen=pg.mkPen(C["ok"], width=2), name="拟合")
        self.curve_mcu = self.plot.plot([], [], pen=pg.mkPen(C["warn"], width=1.5, style=Qt.DashLine),
                                        name="下位机当前")
        self.plot.addLegend(offset=(10, 10), labelTextColor=C["text_dim"],
                            brush=(16, 28, 38, 190))
        right.addWidget(self.plot, 1)

        self.lbl_resid = QLabel("")
        self.lbl_resid.setObjectName("PageHint")
        self.lbl_resid.setWordWrap(True)
        right.addWidget(self.lbl_resid)

        grp = Card("分组统计")
        self.gtable = make_table(
            ["距离", "发数", "平均拉力", "平均X", "平均Y", "组内σ", "最大半径", "判定"])
        self.gtable.setMaximumHeight(150)
        self.gtable.setToolTip("组内 σ = 同距离多发落点绕质心的散布；系统性偏差看平均 X/Y")
        grp.body.addWidget(self.gtable)
        right.addWidget(grp)

        body.addLayout(right, 6)
        root.addLayout(body, 1)

    # ------------------------------------------------------------------ 射击
    def on_show(self) -> None:
        self._reload_table()

    def _suggest(self) -> None:
        res = fit(self.ctl.calib.points, 1 if self.cmb_order.currentIndex() == 0 else 2)
        if not res:
            self.lbl_shoot.setText("标定点不足，无法给出建议拉力")
            return
        self.spin_tension.setValue(round(res.predict(self.spin_dist.value()), 2))

    def _preset(self, dist: float) -> None:
        self.spin_dist.setValue(dist)
        self.spin_tension.setValue(round(self.ctl.planned_tension(dist), 2))
        self.lbl_shoot.setText(f"已切到 {dist:.1f} m 预设，拉力按当前标定解算")

    def _shoot(self) -> None:
        if not self.ctl.connected:
            self.lbl_shoot.setText("未连接下位机")
            return
        dist = self.spin_dist.value()
        tension = self.spin_tension.value()
        self.ctl.set_target(P.Target.MANUAL, dist, 0.0)
        self.ctl.set_tension(tension)
        self._fire_pending = True
        self._fire_deadline = time.monotonic() + 4.0
        self.lbl_shoot.setText(f"等待拉力到位（{tension:.2f} kg）后自动发射…")

    def _poll_fire(self) -> None:
        if not self._fire_pending:
            return
        tm = self.ctl.last_telemetry
        target = self.spin_tension.value()
        if tm.tension >= target - 0.25 or time.monotonic() > self._fire_deadline:
            self._fire_pending = False
            self.ctl.action(P.Action.FIRE)
            self.lbl_shoot.setText("已发射，等待落点回报…")

    def _on_telemetry(self, tm) -> None:
        if self._fire_pending:
            target = self.spin_tension.value()
            self.lbl_shoot.setText(f"蓄力中 {tm.tension:.1f} / {target:.1f} kg …")

    def _on_shot(self, rec) -> None:
        self.lbl_shoot.setText(
            f"第 {rec.shot_id} 发：{rec.distance_m:.2f} m / {rec.tension_kg:.1f} kg → "
            f"偏移 ({rec.off_x_mm:+d}, {rec.off_y_mm:+d}) mm  {'命中' if rec.hit else '未命中'}")
        if self.chk_auto_record.isChecked():
            if not rec.hit:
                return      # 脱靶弹只进发射记录，不污染标定点
            self.ctl.calib.add(CalibPoint(
                distance_m=rec.distance_m, tension_kg=rec.tension_kg,
                off_x_mm=float(rec.off_x_mm), off_y_mm=float(rec.off_y_mm),
                note=f"自动记录 第{rec.shot_id}发"))
            self._reload_table()

    # ------------------------------------------------------------------ 表格
    def _reload_table(self) -> None:
        pts = self.ctl.calib.points
        self.table.setRowCount(len(pts))
        for r, p in enumerate(pts):
            vals = [f"{p.distance_m:.2f}", f"{p.tension_kg:.2f}", f"{p.off_x_mm:+.0f}",
                    f"{p.off_y_mm:+.0f}", f"{p.radius_mm:.1f}", p.note]
            for c, v in enumerate(vals):
                item = QTableWidgetItem(v)
                item.setTextAlignment(Qt.AlignCenter)
                if c in (2, 3, 4):
                    ok = p.radius_mm <= self.ctl.param(708)
                    item.setForeground(pg.mkColor(C["ok"] if ok else C["danger"]))
                self.table.setItem(r, c, item)
        self._refresh_plot()
        self._refresh_groups()

    def _refresh_groups(self) -> None:
        thr = self.ctl.param(708)
        rows = group_stats(self.ctl.calib.points, thr)
        self.gtable.setRowCount(len(rows))
        for r, g in enumerate(rows):
            vals = [g.label, str(g.n), f"{g.tension_mean:.2f}", f"{g.mean_x_mm:+.0f}",
                    f"{g.mean_y_mm:+.0f}", f"{g.sigma_mm:.1f}", f"{g.max_radius_mm:.0f}",
                    "全达标" if g.all_within else "超差"]
            for c, v in enumerate(vals):
                item = QTableWidgetItem(v)
                item.setTextAlignment(Qt.AlignCenter)
                if c == 7:
                    item.setForeground(pg.mkColor(C["ok"] if g.all_within else C["danger"]))
                self.gtable.setItem(r, c, item)

    def _sample_last(self) -> None:
        rec = self.ctl.session.last_shot()
        if not rec:
            QMessageBox.information(self, "暂无数据", "还没有收到发射报告")
            return
        self.ctl.calib.add(CalibPoint(rec.distance_m, rec.tension_kg, rec.off_x_mm, rec.off_y_mm,
                                      f"第{rec.shot_id}发"))
        self._reload_table()

    def _add_manual(self) -> None:
        dist, ok = QInputDialogFloat(self, "手动添加标定点", "目标距离 (m)", self.spin_dist.value())
        if not ok:
            return
        tension, ok = QInputDialogFloat(self, "手动添加标定点", "设定拉力 (kg)", self.spin_tension.value())
        if not ok:
            return
        offx, ok = QInputDialogFloat(self, "手动添加标定点", "水平偏移 X (mm)", 0.0)
        if not ok:
            return
        offy, ok = QInputDialogFloat(self, "手动添加标定点", "垂直偏移 Y (mm)", 0.0)
        if not ok:
            return
        self.ctl.calib.add(CalibPoint(dist, tension, offx, offy, "手动录入"))
        self._reload_table()

    def _remove_selected(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            self.ctl.calib.remove(r)
        self._reload_table()

    def _clear_points(self) -> None:
        if QMessageBox.question(self, "清空标定点", "确认清空全部标定点？",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            self.ctl.calib.clear()
            self._reload_table()

    def _export_points(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "导出标定点", f"calib_{time.strftime('%Y%m%d_%H%M%S')}.csv", "CSV (*.csv)")
        if not path:
            return
        with open(Path(path), "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["距离(m)", "拉力(kg)", "偏移X(mm)", "偏移Y(mm)", "备注"])
            for p in self.ctl.calib.points:
                w.writerow([f"{p.distance_m:.3f}", f"{p.tension_kg:.3f}", p.off_x_mm, p.off_y_mm, p.note])
        self.ctl.event.emit(EventRecord(time.time(), 1, 0, f"标定点已导出：{path}"))

    # ------------------------------------------------------------------ 拟合
    def _do_fit(self) -> None:
        order = 1 if self.cmb_order.currentIndex() == 0 else 2
        res = fit(self.ctl.calib.points, order)
        if not res:
            self.lbl_formula.setText("点数不足，无法拟合")
            self.lbl_fit_stat.setText(f"至少需要 {order + 1} 个有效点")
            return
        self._fit = res
        self.lbl_formula.setText(res.describe())
        self.lbl_fit_stat.setText(f"R² = {res.r2:.5f}   ·   RMSE = {res.rmse:.3f} kg   ·   点数 {res.n}")
        resid = "   ".join(f"{r:+.2f}" for r in res.residuals[:12])
        self.lbl_resid.setText(f"残差(kg)：{resid}")
        q = quality_of(res, self.ctl.calib.points, self.ctl.param(708))
        self.lbl_quality.setText(
            f"质量评分 {q.score} 分 · {q.grade} 级 · {q.comment}（阈值内 {q.coverage * 100:.0f}%）")
        self.lbl_quality.setStyleSheet(f"color:{q.color}; font-size:12px; font-weight:600;")
        self._refresh_plot()
        self._refresh_groups()

    def _export_report(self) -> None:
        points = self.ctl.calib.points
        if not points:
            QMessageBox.information(self, "无标定点", "先采集或录入标定点，再导出报告")
            return
        order = 1 if self.cmb_order.currentIndex() == 0 else 2
        res = self._fit or fit(points, order)
        path, _ = QFileDialog.getSaveFileName(
            self, "导出标定报告", f"calib_report_{time.strftime('%Y%m%d_%H%M%S')}.html",
            "HTML (*.html)")
        if not path:
            return
        try:
            out = write_calibration_report(path, points, res,
                                           threshold_mm=self.ctl.param(708))
        except OSError as exc:
            QMessageBox.warning(self, "导出失败", str(exc))
            return
        self.ctl.event.emit(EventRecord(time.time(), 1, 0, f"标定报告已导出：{out}"))
        QMessageBox.information(self, "报告已生成", f"标定报告已保存到：\n{out}\n\n可直接双击用浏览器打开。")

    def _write(self) -> None:
        if not self._fit:
            QMessageBox.information(self, "未拟合", "请先执行拟合")
            return
        if not self.ctl.connected:
            QMessageBox.information(self, "未连接", "请先连接下位机")
            return
        res = self._fit
        pts = [(p.distance_m, p.tension_kg) for p in self.ctl.calib.points][:24]
        self.ctl.write_calib(pts, res.k, res.b, res.quad)
        self.lbl_fit_stat.setText(
            f"R² = {res.r2:.5f}   ·   RMSE = {res.rmse:.3f} kg   ·   已下发 {len(pts)} 点")

    # ------------------------------------------------------------------ Roll
    def _roll_calib(self) -> None:
        shots = self.ctl.session.shots[-self.spin_n.value():]
        if len(shots) < self.spin_n.value():
            self.lbl_roll.setText(f"发射次数不足（已有 {len(shots)} 发）")
            return
        mean_x = sum(s.off_x_mm for s in shots) / len(shots)
        dist = sum(s.distance_m for s in shots) / len(shots)
        angle = math.degrees(math.atan2(mean_x, dist * 1000.0))
        self._roll_angle = angle
        self._roll_mean = mean_x
        self.lbl_roll.setText(
            f"均值水平偏移 {mean_x:+.1f} mm @ {dist:.2f} m  →  建议零点偏置 "
            f"{-angle:+.4f}°（写入 yaw_zero_offset）")

    def _roll_write(self) -> None:
        if not hasattr(self, "_roll_angle"):
            self.lbl_roll.setText("请先采样计算")
            return
        cur = self.ctl.param(106)
        new_val = cur - self._roll_angle
        self.ctl.set_param(106, new_val)
        self.lbl_roll.setText(f"已写入 yaw_zero_offset = {new_val:+.4f}°（原 {cur:+.4f}°，"
                              f"均值偏移 {self._roll_mean:+.1f} mm）")

    # ------------------------------------------------------------------ 绘图
    def _refresh_plot(self) -> None:
        pts = self.ctl.calib.points
        if pts:
            self.scatter.setData([p.distance_m for p in pts], [p.tension_kg for p in pts])
            d0 = min(p.distance_m for p in pts) - 1.5
            d1 = max(p.distance_m for p in pts) + 1.5
        else:
            self.scatter.setData([], [])
            d0, d1 = 10.0, 30.0
        n = 40
        xs = [d0 + (d1 - d0) * i / (n - 1) for i in range(n)]
        if self._fit:
            self.curve_fit.setData(xs, [self._fit.predict(x) for x in xs])
        else:
            self.curve_fit.setData([], [])
        k, b, q = self.ctl.param(700), self.ctl.param(701), self.ctl.param(702)
        self.curve_mcu.setData(xs, [q * x * x + k * x + b for x in xs])


def ctl_plan(ctl: Controller, dist: float) -> float:
    return round(ctl.planned_tension(dist), 2)


def QInputDialogFloat(parent, title: str, label: str, value: float) -> tuple[float, bool]:
    from PySide6.QtWidgets import QInputDialog
    return QInputDialog.getDouble(parent, title, label, value, 0.0, 100.0, 2)
