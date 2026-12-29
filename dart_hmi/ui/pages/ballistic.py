"""三维弹道：环境/镖参数 -> 轨迹落点，反向解算所需力度，含发射动画与散布预测。"""
from __future__ import annotations

import math
import time

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...core.ballistics import (
    Conditions,
    DartSpec,
    Launch,
    SpreadResult,
    Trajectory,
    monte_carlo,
    simulate,
    solve_pitch,
    solve_tension,
    solve_yaw,
)
from ...core.controller import Controller
from ...core.identify import Sample, synthetic
from ...core.identify import fit as ident_fit
from ...core.model import EventRecord
from ..theme import C
from ..widgets import (
    Card,
    Kpi,
    PageHeader,
    SliderSpin,
    StatusPill,
)

FOV = 34.0


def qc(name: str, alpha: int = 255) -> QColor:
    c = QColor(name)
    c.setAlpha(alpha)
    return c


def speed_color(f: float) -> QColor:
    """0 = 慢（暖橙），1 = 快（亮青）；用于轨迹速度着色。"""
    f = max(0.0, min(1.0, f))
    slow, fast = QColor(245, 166, 35), QColor(126, 240, 255)
    return QColor(
        round(slow.red() + (fast.red() - slow.red()) * f),
        round(slow.green() + (fast.green() - slow.green()) * f),
        round(slow.blue() + (fast.blue() - slow.blue()) * f),
    )


def _dark_widget() -> QWidget:
    """深色容器：QSS 对裸 QWidget 不绘制背景，默认会透出系统浅色，
    必须显式开启 StyledBackground 并声明背景色。"""
    w = QWidget()
    w.setAttribute(Qt.WA_StyledBackground, True)
    w.setStyleSheet(f"background:{C['bg']};")
    return w


class View3D(QWidget):
    """手写透视投影 + QPainter 的轻量三维视图（无额外依赖）。"""

    progress_changed = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(520, 340)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)      # WASD 需要键盘焦点
        self.cam_yaw = -46.0
        self.cam_pitch = 18.0
        self.cam_dist = 26.0
        self.center = np.array([11.0, 0.0, 1.3])
        self.traj: Trajectory | None = None
        self.ref: Trajectory | None = None
        self.cond = Conditions()
        self.target: tuple[float, float, float, float, float] | None = None
        self.progress = 1.0
        self.measured: list[tuple[float, float]] = []
        self.spread: SpreadResult | None = None
        self._end_idx = 0
        self._plate_idx = 0              # 靶面处的积分下标（用于落角斜率）
        self._hit_ok = False             # 标称弹道是否真的落在靶板上
        self.playing = False
        self.speed = 1.0
        self.loop = True
        self.follow = False
        self._fx: list[dict] = []          # 命中反馈动画
        self._fx_life = 1.5                # 反馈总时长（秒）

        self._last_drag: QPointF | None = None
        self._keys: set[int] = set()       # WASD / Shift 按住状态
        self._cam_cache = None             # 相机基向量缓存（每帧只算一次）
        self._cam_key: tuple | None = None
        self._spread_geom = None           # 散布椭圆几何缓存（世界系，只算一次）
        self._grid = None                  # 地面网格线段缓存（世界系静态）
        self._clock = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    # ------------------------------------------------------------------ 数据
    def set_trajectory(self, traj: Trajectory | None, ref: Trajectory | None,
                       cond: Conditions, target: tuple[float, float, float, float, float] | None) -> None:
        self.traj, self.ref, self.cond, self.target = traj, ref, cond, target
        self._plate_idx = 0
        self._hit_ok = False
        self._end_idx = len(traj.pos) - 1 if traj is not None else 0
        if traj is not None:
            if traj.t_hit > 0:
                self._plate_idx = int(np.clip(np.searchsorted(traj.t, traj.t_hit), 1, len(traj.t) - 1))
            self._hit_ok = self._nominal_on_plate()
            # 命中：绘制停在靶面；脱靶：继续画到真实地面落点
            self._end_idx = self._plate_idx if self._hit_ok else len(traj.pos) - 1
            self._fit_camera()
        self.update()

    def _fit_camera(self) -> None:
        """自动取景：以靶位为远端、按视口宽高比反算相机距离，竖直的视图也不会把靶板裁掉。"""
        if self.traj is None:
            return
        x_far = max((self.target[0] + 0.8) if self.target else 0.0,
                    float(self.traj.ground[0]) + 0.3)
        self.center = np.array([x_far * 0.45, 0.0, max(0.9, self.traj.apex_m * 0.8)])
        aspect = max(0.55, self.width() / max(1, self.height()))
        half = max(1.5, x_far - self.center[0])
        self.cam_dist = float(np.clip(
            half / (math.tan(math.radians(FOV) / 2.0) * aspect) * 1.12, 9.0, 42.0))

    def set_measured(self, pts: list[tuple[float, float]]) -> None:
        """实测落点（靶面 y/z，米），用于和模型预测直接对比。"""
        self.measured = list(pts)
        self.update()

    def set_spread(self, res: SpreadResult | None) -> None:
        """蒙特卡洛 1σ/2σ 散布椭圆，画在靶面上；几何缓存，重绘时不再重算。"""
        self.spread = res
        self._spread_geom = None
        self.update()

    def _ensure_spread_geom(self) -> dict | None:
        """把样本折算到水平靶面并求协方差椭圆，结果缓存（世界系静态几何）。"""
        if self._spread_geom is not None:
            return self._spread_geom
        if self.spread is None or self.target is None or len(self.spread.samples) == 0:
            return None
        x_t, y_t, z_t, _w, _d = self.target
        mapped = np.asarray([self.plate_point(y, z)[:2]
                             for y, z in np.asarray(self.spread.samples)])
        mapped = mapped[np.isfinite(mapped).all(axis=1)]
        geom: dict = {"mapped": mapped}
        if len(mapped) >= 8:
            vals, vecs = np.linalg.eigh(np.cov((mapped - [x_t, y_t]).T))
            vals = np.clip(vals, 1e-9, None)
            center = mapped.mean(axis=0)
            ang = np.linspace(0.0, 2.0 * math.pi, 56)
            circ = np.stack([np.cos(ang), np.sin(ang)], axis=1)
            rings = []
            for k in (2.0, 1.0):
                xy = (circ * (np.sqrt(vals) * k)) @ vecs.T + center
                rings.append(np.stack([xy[:, 0], xy[:, 1],
                                       np.full(len(ang), z_t + 0.004)], axis=1))
            geom["rings"] = rings
            geom["center"] = (float(center[0]), float(center[1]), z_t + 0.004)
        self._spread_geom = geom
        return geom

    def mapped_spread(self) -> np.ndarray | None:
        """靶面上的落点样本（已折算、已滤除 nan），供统计复用。"""
        geom = self._ensure_spread_geom()
        return None if geom is None else geom["mapped"]

    def play(self) -> None:
        if self.traj is None:
            return
        self.progress = 0.0
        self.playing = True

    def stop(self) -> None:
        self.playing = False

    def _end_time(self) -> float:
        if self.traj is None:
            return 0.0
        return self.traj.t_hit if self._hit_ok else self.traj.flight_time

    def _dart_index(self) -> int:
        if self.traj is None:
            return 0
        t = self.progress * self._end_time()
        return int(np.clip(np.searchsorted(self.traj.t, t), 1, max(1, self._end_idx)))

    def _tick(self) -> None:
        now = time.monotonic()
        dt, self._clock = now - self._clock, now
        self._apply_keys(dt)
        if self._fx:
            had = True
            self._fx = [f for f in self._fx if now - f["t0"] < self._fx_life + 0.1]
        else:
            had = False
        if had:
            self.update()          # 动画中持续重绘；列表清空后再画一帧擦掉残影
        if not self.playing or self.traj is None:
            return
        span = max(0.05, self._end_time())
        nxt = self.progress + dt * self.speed / span
        if nxt >= 1.0 >= self.progress:       # 本帧越过落点 -> 触发命中反馈
            self._spawn_impact_fx()
        self.progress = nxt
        if self.progress >= 1.0:
            if self.loop:
                self.progress = 0.0
            else:
                self.progress = 1.0
                self.playing = False
        if self.follow:
            pos = self.traj.pos[self._dart_index()]
            self.center = 0.72 * self.center + 0.28 * pos
        self.progress_changed.emit(self.progress)
        self.update()

    # ------------------------------------------------------------------ 靶面
    def _slope(self) -> float:
        """靶面处的落角斜率 vx/vz（负值），用于把高度差折算成纵向距离。"""
        if self.traj is None or len(self.traj.pos) < 2 or self._plate_idx < 1:
            return 0.0
        i = int(np.clip(self._plate_idx, 1, len(self.traj.pos) - 1))
        vx = self.traj.pos[i][0] - self.traj.pos[i - 1][0]
        vz = self.traj.pos[i][2] - self.traj.pos[i - 1][2]
        return float(vx / vz) if abs(vz) > 1e-6 else 0.0

    def plate_point(self, y: float, z: float) -> tuple[float, float, float]:
        """把 x=靶距处的 (y, z) 偏差投影到水平靶面。

        靶板与地面平行：高度差并不等于脱靶，而是让飞镖更晚/更早落到靶面高度，
        按落点的斜率折算成纵向距离：x = x_t - (z - z_t)·vx/vz。
        """
        if self.target is None:
            return (0.0, y, z)
        x_t, _y_t, z_t, _w, _d = self.target
        return (x_t - (z - z_t) * self._slope(), y, z_t)

    def ground_point(self, y: float, z: float) -> tuple[float, float, float]:
        """脱靶时按同一落角把靶面点延伸到地面，给出真实落地坐标。"""
        px, py, _ = self.plate_point(y, z)
        if self.target is None:
            return (px, py, 0.0)
        return (px - self.target[2] * self._slope(), py, 0.0)

    def _nominal_on_plate(self) -> bool:
        if self.traj is None or self.traj.target_hit is None or self.target is None:
            return False
        x_t, y_t, _z_t, w, d = self.target
        px, py, _ = self.plate_point(*self.traj.target_hit)
        return abs(px - x_t) <= d / 2 and abs(py - y_t) <= w / 2

    def _spawn_impact_fx(self) -> None:
        if self.traj is None:
            return
        if self._hit_ok and self.traj.target_hit is not None and self.target is not None:
            px, py, _ = self.plate_point(*self.traj.target_hit)
            self.flash_hit(px, py, self.target[2], True)
        else:                                   # 脱靶：反馈落在真实地面落点
            g = self.traj.ground
            self.flash_hit(float(g[0]), float(g[1]), 0.0, False)

    def trigger_impact(self) -> None:
        """手动触发一次命中反馈（关键帧跳到"命中"时使用）。"""
        self._spawn_impact_fx()

    def flash_hit(self, x: float, y: float, z: float, ok: bool = True) -> None:
        """在靶面 (x, y, z) 处播放命中/脱靶反馈。"""
        self._fx.append({"t0": time.monotonic(), "p": (x, y, z), "ok": ok})
        self.update()

    # ------------------------------------------------------------------ 相机
    def _cam(self):
        cy, sy = math.cos(math.radians(self.cam_yaw)), math.sin(math.radians(self.cam_yaw))
        cp, sp = math.cos(math.radians(self.cam_pitch)), math.sin(math.radians(self.cam_pitch))
        d = np.array([cp * cy, cp * sy, sp])
        eye = self.center + self.cam_dist * d
        fwd = -d
        right = np.cross(fwd, np.array([0.0, 0.0, 1.0]))
        n = np.linalg.norm(right)
        right = np.array([1.0, 0.0, 0.0]) if n < 1e-6 else right / n
        up = np.cross(right, fwd)
        f = 0.5 * self.height() / math.tan(math.radians(FOV) / 2.0)
        return eye, right, up, fwd, f

    def _cam_basis(self):
        """相机基向量 + 焦距；参数不变时复用缓存，避免每帧数十次三角函数。"""
        key = (self.width(), self.height(), self.cam_yaw, self.cam_pitch, self.cam_dist,
               float(self.center[0]), float(self.center[1]), float(self.center[2]))
        if self._cam_key != key:
            self._cam_key = key
            self._cam_cache = self._cam()
        return self._cam_cache

    def _project(self, pts) -> tuple[np.ndarray, np.ndarray]:
        eye, right, up, fwd, f = self._cam_basis()
        rel = np.atleast_2d(np.asarray(pts, dtype=float)) - eye
        z = rel @ fwd
        x = rel @ right
        y = rel @ up
        zz = np.maximum(z, 0.05)
        sx = self.width() * 0.5 + f * x / zz
        sy = self.height() * 0.5 - f * y / zz
        return np.stack([sx, sy], axis=1), z

    def _line(self, p: QPainter, a, b, color: QColor, width: float = 1.0, dash=None) -> None:
        pts, z = self._project([a, b])
        if (z < 0.25).any():
            return
        pen = QPen(color, width)
        if dash:
            pen.setStyle(dash)
        p.setPen(pen)
        p.drawLine(QPointF(*pts[0]), QPointF(*pts[1]))

    def _poly(self, p: QPainter, pts, fill: QColor, line: QColor | None = None,
              width: float = 1.0) -> None:
        arr, z = self._project(pts)
        if (z < 0.25).any():
            return
        poly = QPolygonF([QPointF(x, y) for x, y in arr])
        p.setBrush(QBrush(fill))
        p.setPen(QPen(line, width) if line else Qt.NoPen)
        p.drawPolygon(poly)

    # ------------------------------------------------------------------ 绘制
    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect())
        grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        grad.setColorAt(0, QColor("#0d1a26"))
        grad.setColorAt(1, QColor("#070c11"))
        p.fillRect(rect, QBrush(grad))

        self._draw_ground(p)
        self._draw_target(p)
        self._draw_launcher(p)
        self._draw_path(p, self.ref, QColor(90, 120, 150, 130), 1.2, dash=Qt.DashLine)
        self._draw_speed_path(p, self.traj)
        self._draw_spread(p)
        self._draw_predicted_hit(p)
        self._draw_dart(p)
        self._draw_measured(p)
        self._draw_ground_impact(p)
        self._draw_wind(p)
        self._draw_speed_legend(p)
        self._draw_hud(p)
        self._draw_fx(p)

    def _draw_ground(self, p: QPainter) -> None:
        segs, cols, ticks = self._grid_cache()
        ends = np.asarray([a for s in segs for a in s], dtype=float)
        pts, z = self._project(ends)
        p.setBrush(Qt.NoBrush)
        for i, col in enumerate(cols):
            if z[2 * i] <= 0.25 or z[2 * i + 1] <= 0.25:
                continue
            p.setPen(QPen(col, 1.0))
            p.drawLine(QPointF(*pts[2 * i]), QPointF(*pts[2 * i + 1]))

        # 距离刻度
        f = QFont(self.font())
        f.setPointSizeF(7.5)
        p.setFont(f)
        p.setPen(QPen(QColor(110, 134, 154)))
        tpts, tz = self._project(ticks)
        for i, x in enumerate(range(0, 31, 4)):
            if tz[i] > 0.3:
                p.drawText(QPointF(tpts[i][0] - 8, tpts[i][1] + 12), f"{x}m")

    def _grid_cache(self):
        """地面网格与刻度的世界系坐标（不随相机变化）。"""
        if self._grid is None:
            segs: list[tuple] = []
            cols: list[QColor] = []
            for x in range(0, 31, 2):
                segs.append(((x, -8, 0), (x, 8, 0)))
                cols.append(QColor(56, 90, 118, 190) if x % 10 == 0
                            else QColor(38, 62, 82, 150))
            for y in range(-8, 9, 2):
                segs.append(((0, y, 0), (30, y, 0)))
                cols.append(QColor(70, 108, 138, 200) if y == 0
                            else QColor(38, 62, 82, 130))
            ticks = [(x, -8.2, 0) for x in range(0, 31, 4)]
            self._grid = (segs, cols, ticks)
        return self._grid

    def _draw_target(self, p: QPainter) -> None:
        """水平靶板：与地面平行，飞镖从上方落下命中（不是竖着的靶墙）。"""
        if not self.target:
            return
        x_t, y_t, z_t, w, d = self.target
        x0, x1 = x_t - d / 2, x_t + d / 2
        y0, y1 = y_t - w / 2, y_t + w / 2

        # 竖直引导线（靶位到地面）
        self._line(p, (x_t, y_t, 0.0), (x_t, y_t, z_t - 0.035),
                   qc(C["warn"], 120), 1.0, dash=Qt.DotLine)

        # 支柱
        self._poly(p, [(x_t - 0.035, y_t - 0.035, 0), (x_t + 0.035, y_t - 0.035, 0),
                       (x_t + 0.035, y_t - 0.035, z_t - 0.035), (x_t - 0.035, y_t - 0.035, z_t - 0.035)],
                   QColor(58, 72, 86), QColor(90, 112, 130), 1.0)
        self._poly(p, [(x_t + 0.035, y_t - 0.035, 0), (x_t + 0.035, y_t + 0.035, 0),
                       (x_t + 0.035, y_t + 0.035, z_t - 0.035), (x_t + 0.035, y_t - 0.035, z_t - 0.035)],
                   QColor(44, 56, 68), QColor(78, 96, 112), 1.0)

        # 板厚侧面
        self._poly(p, [(x0, y0, z_t - 0.03), (x1, y0, z_t - 0.03),
                       (x1, y0, z_t), (x0, y0, z_t)],
                   QColor(26, 38, 50, 245), QColor(150, 110, 60), 1.0)
        self._poly(p, [(x1, y0, z_t - 0.03), (x1, y1, z_t - 0.03),
                       (x1, y1, z_t), (x1, y0, z_t)],
                   QColor(22, 32, 44, 245), QColor(150, 110, 60), 1.0)

        # 靶面（俯视可见的整块板）
        plate = [(x0, y0, z_t), (x1, y0, z_t), (x1, y1, z_t), (x0, y1, z_t)]
        self._poly(p, plate, QColor(38, 54, 68, 250), QColor(C["warn"]), 1.8)

        # 同心靶环（水平面上的矩形环）
        for k, alpha in ((0.84, 150), (0.56, 200), (0.28, 240)):
            hw, hd = w / 2 * k, d / 2 * k
            loop = [(x_t - hd, y_t - hw, z_t + 0.002), (x_t + hd, y_t - hw, z_t + 0.002),
                    (x_t + hd, y_t + hw, z_t + 0.002), (x_t - hd, y_t + hw, z_t + 0.002)]
            pts, z = self._project(loop)
            if (z > 0.25).all():
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor(230, 140, 90, alpha), 1.2))
                p.drawPolygon(QPolygonF([QPointF(a, b) for a, b in pts]))

        # 中心十字
        p.setPen(QPen(QColor(229, 72, 77, 230), 1.4))
        for a, b in (((x_t - d * 0.16, y_t, z_t + 0.003), (x_t + d * 0.16, y_t, z_t + 0.003)),
                     ((x_t, y_t - w * 0.16, z_t + 0.003), (x_t, y_t + w * 0.16, z_t + 0.003))):
            pts, z = self._project([a, b])
            if (z > 0.25).all():
                p.drawLine(QPointF(*pts[0]), QPointF(*pts[1]))

        # 标签（靠近右边界时自动翻到左侧，避免被裁掉）
        lp, lz = self._project([(x_t + d / 2 + 0.12, y_t, z_t + 0.04)])
        if lz[0] > 0.25:
            f = QFont(self.font())
            f.setPointSizeF(8.0)
            p.setFont(f)
            p.setPen(QPen(QColor(C["warn"])))
            text = f"靶 {x_t:.1f} m · 高 {z_t:.2f} m"
            tw = p.fontMetrics().horizontalAdvance(text)
            lx = lp[0][0] + 4
            if lx + tw > self.width() - 6:
                lx = lp[0][0] - tw - 10
            p.drawText(QPointF(max(4.0, lx), lp[0][1]), text)

    def _draw_launcher(self, p: QPainter) -> None:
        h = self.cond.height_m
        for face, shade in (
            ([(0, -0.32, 0), (0, 0.32, 0), (0, 0.32, h * 0.55), (0, -0.32, h * 0.55)], 44),
            ([(0, 0.32, 0), (0.5, 0.32, 0), (0.5, 0.32, h * 0.55), (0, 0.32, h * 0.55)], 58),
            ([(0, -0.32, 0), (0.5, -0.32, 0), (0.5, -0.32, h * 0.55), (0, -0.32, h * 0.55)], 36),
            ([(0, -0.32, h * 0.55), (0.5, -0.32, h * 0.55), (0.5, 0.32, h * 0.55), (0, 0.32, h * 0.55)], 70),
        ):
            self._poly(p, face, QColor(shade, shade + 12, shade + 22), QColor(90, 112, 130), 1.0)
        # 发射管：跟随当前弹道出膛方向，斜抛时能直接看出仰角
        if self.traj is not None and len(self.traj.pos) > 1:
            d = self.traj.pos[1] - self.traj.pos[0]
        else:
            d = np.array([1.0, 0.0, 0.12])
        d = d / max(1e-9, float(np.linalg.norm(d)))
        base = np.array([0.10, 0.0, h]) + d * 0.02
        tip = base + d * 0.78
        self._line(p, tuple(base), tuple(tip), QColor(C["accent"]), 6)
        self._line(p, tuple(base), tuple(tip), QColor(210, 240, 250, 160), 2)

    def _draw_path(self, p: QPainter, traj: Trajectory | None, color: QColor,
                   width: float, dash=None) -> None:
        if traj is None:
            return
        pos = traj.pos
        if traj.t_hit > 0 and self._hit_ok:       # 参考弹道同样止于靶面；脱靶则画到地面
            pts_idx = int(np.clip(np.searchsorted(traj.t, traj.t_hit), 1, len(pos) - 1))
            pos = pos[:pts_idx + 1]
        if len(pos) > 400:                          # 抽稀：>400 段肉眼不可辨，节省每帧投影
            step = len(pos) // 400
            pos = np.vstack([pos[::step], pos[-1:]])
        if dash:
            pts, z = self._project(pos)
            ok = z > 0.25
            p.setPen(QPen(color, width, dash))
            p.setBrush(Qt.NoBrush)
            p.drawPolyline(QPolygonF([QPointF(a, b) for (a, b), k in zip(pts, ok) if k]))
            return
        # 地面投影阴影
        shadow = pos.copy()
        shadow[:, 2] = 0.02
        pts, z = self._project(shadow)
        ok = z > 0.25
        p.setPen(QPen(QColor(20, 60, 80, 110), 1.2))
        p.drawPolyline(QPolygonF([QPointF(a, b) for (a, b), k in zip(pts, ok) if k]))
        # 发光 + 主线
        pts, z = self._project(pos)
        ok = z > 0.25
        poly = QPolygonF([QPointF(a, b) for (a, b), k in zip(pts, ok) if k])
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(color.red(), color.green(), color.blue(), 45), width * 3.2))
        p.drawPolyline(poly)
        p.setPen(QPen(color, width))
        p.drawPolyline(poly)

    def _draw_speed_path(self, p: QPainter, traj: Trajectory | None) -> None:
        """按速度给轨迹着色：慢（暖橙）→ 快（亮青），一眼看出能量衰减位置。"""
        if traj is None or len(traj.pos) < 2:
            return
        pos, sp = traj.pos, traj.speed
        end = min(getattr(self, "_end_idx", len(pos) - 1), len(pos) - 1)
        pos, sp = pos[:end + 1], sp[:end + 1]
        if len(pos) > 500:                          # 抽稀：分段着色 ≤110 段，投影减半
            step = len(pos) // 500
            pos, sp = pos[::step], sp[::step]
            pos = np.vstack([pos, traj.pos[end:end + 1]])
            sp = np.concatenate([sp, traj.speed[end:end + 1]])
        pts, z = self._project(pos)
        n = len(pos)

        shadow = pos.copy()
        shadow[:, 2] = 0.02
        spts, sz = self._project(shadow)
        p.setPen(QPen(QColor(20, 60, 80, 100), 1.1))
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(QPolygonF([QPointF(a, b) for (a, b), k in zip(spts, sz) if k > 0.25]))

        lo, hi = float(np.min(sp)), float(np.max(sp))
        span = max(1e-6, hi - lo)
        step = max(1, n // 110)
        for i in range(0, n - 1, step):
            j = min(i + step, n - 1)
            if z[i] <= 0.25 or z[j] <= 0.25:
                continue
            col = speed_color((float(sp[i]) - lo) / span)
            glow = QColor(col)
            glow.setAlpha(45)
            p.setPen(QPen(glow, 7.0))
            p.drawLine(QPointF(*pts[i]), QPointF(*pts[j]))
            p.setPen(QPen(col, 2.4))
            p.drawLine(QPointF(*pts[i]), QPointF(*pts[j]))

    def _draw_spread(self, p: QPainter) -> None:
        """水平靶面上的蒙特卡洛散布椭圆（1σ 实线、2σ 虚线）；只投影缓存的几何。"""
        geom = self._ensure_spread_geom()
        if geom is None or "rings" not in geom:
            return
        for ring, k in ((geom["rings"][0], 2.0), (geom["rings"][1], 1.0)):
            pts, z = self._project(ring)
            if (z <= 0.25).any():
                continue
            c = qc(C["purple"], 220) if k > 1 else qc(C["accent"], 235)
            width, style, fill = ((1.4, Qt.DashLine, None) if k > 1
                                  else (1.8, Qt.SolidLine, qc(C["accent"], 32)))
            poly = QPolygonF([QPointF(a, b) for a, b in pts])
            glow = QColor(c)
            glow.setAlpha(55)
            pen = QPen(glow, width + 3.2)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawPolygon(poly)
            pen = QPen(c, width)
            pen.setStyle(style)
            p.setPen(pen)
            p.setBrush(QBrush(fill) if fill else Qt.NoBrush)
            p.drawPolygon(poly)
        c, zc = self._project([geom["center"]])
        if zc[0] > 0.25:
            p.setPen(QPen(qc(C["accent"], 220), 1.2))
            p.setBrush(QColor(C["accent"]))
            p.drawEllipse(QPointF(*c[0]), 2.6, 2.6)

    def _draw_predicted_hit(self, p: QPainter) -> None:
        """单条弹道的预测落点：命中时画在靶面上；脱靶由地面落点标出。"""
        if (self.traj is None or self.traj.target_hit is None or self.target is None
                or not self._hit_ok):
            return
        x_t, y_t, z_t, _w, _d = self.target
        px, py, _ = self.plate_point(*self.traj.target_hit)
        pts, z = self._project([(px, py, z_t + 0.005)])
        if z[0] <= 0.25:
            return
        c = QPointF(*pts[0])
        p.setPen(QPen(QColor(C["ok"]), 1.7))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(c, 5.4, 3.6)
        p.drawLine(QPointF(c.x() - 10, c.y()), QPointF(c.x() - 3, c.y()))
        p.drawLine(QPointF(c.x() + 3, c.y()), QPointF(c.x() + 10, c.y()))

    def _draw_fx(self, p: QPainter) -> None:
        """命中反馈：闪光 + 扩散双环 + 提示文字。"""
        now = time.monotonic()
        for fx in self._fx:
            age = now - fx["t0"]
            if age >= self._fx_life:
                continue
            k = min(1.0, age / (self._fx_life - 0.2))
            pts, z = self._project([fx["p"]])
            if z[0] <= 0.25:
                continue
            c = QPointF(*pts[0])
            color = QColor(C["ok"] if fx["ok"] else C["danger"])

            if age < 0.18:                          # 落点闪光
                glow = QColor(color)
                glow.setAlpha(int(160 * (1 - age / 0.18)))
                p.setPen(Qt.NoPen)
                p.setBrush(glow)
                p.drawEllipse(c, 11, 8)

            for delay, width in ((0.0, 2.6), (0.2, 1.4)):   # 扩散双环
                kk = (k - delay) / max(1e-6, 1 - delay)
                if kk <= 0 or kk > 1:
                    continue
                ring = QColor(color)
                ring.setAlpha(int(215 * (1 - kk)))
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(ring, width))
                p.drawEllipse(c, 8 + 54 * kk, (8 + 54 * kk) * 0.68)

            if age < 1.1:                           # 命中 / 脱靶文字（带底衬，避免压在轨迹上看不清）
                txt = QColor(color)
                txt.setAlpha(int(255 * (1 - age / 1.1)))
                box = QRectF(min(max(6.0, c.x() - 46), self.width() - 98),
                             max(6.0, c.y() - 58 - 14 * k), 92, 20)
                bg = QColor("#08111a")
                bg.setAlpha(int(200 * (1 - age / 1.1)))
                p.setPen(Qt.NoPen)
                p.setBrush(bg)
                p.drawRoundedRect(box, 4, 4)
                f = QFont(self.font())
                f.setPointSizeF(9.5)
                f.setBold(True)
                p.setFont(f)
                p.setPen(QPen(txt))
                p.drawText(box, Qt.AlignCenter, "命中" if fx["ok"] else "脱靶")

    def _draw_speed_legend(self, p: QPainter) -> None:
        if self.traj is None:
            return
        w, h = 92, 7
        x = self.width() - w - 24
        y = self.height() - 40
        grad = QLinearGradient(x, y, x + w, y)
        grad.setColorAt(0.0, speed_color(0.0))
        grad.setColorAt(1.0, speed_color(1.0))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(grad))
        p.drawRoundedRect(QRectF(x, y, w, h), 3.5, 3.5)
        f = QFont(self.font())
        f.setPointSizeF(7.5)
        p.setFont(f)
        p.setPen(QPen(QColor(C["text_faint"])))
        p.drawText(QRectF(x - 26, y - 5, 22, 16), Qt.AlignRight | Qt.AlignVCenter, "慢")
        p.drawText(QRectF(x + w + 4, y - 5, 22, 16), Qt.AlignLeft | Qt.AlignVCenter, "快")
        p.drawText(QRectF(x, y - 18, w + 24, 13), Qt.AlignRight, "轨迹速度")

    def _draw_dart(self, p: QPainter) -> None:
        if self.traj is None:
            return
        idx = self._dart_index()
        pos = self.traj.pos[idx]
        vel = self.traj.pos[idx] - self.traj.pos[idx - 1]
        n = np.linalg.norm(vel)
        if n < 1e-9:
            return
        u = vel / n
        tail = pos - u * 0.40
        head = pos + u * 0.06
        self._line(p, tail, head, QColor("#dbe6f2"), 3.2)
        self._line(p, tail, head, QColor(140, 220, 240, 90), 1.2)
        # 尾翼
        perp = np.cross(u, np.array([0.0, 1.0, 0.0]))
        if np.linalg.norm(perp) < 1e-6:
            perp = np.array([0.0, 0.0, 1.0])
        perp = perp / np.linalg.norm(perp) * 0.065
        self._poly(p, [tail - u * 0.07, tail - u * 0.01 + perp, tail + u * 0.03 + perp * 0.3],
                   qc("#12b5cb", 210))
        self._poly(p, [tail - u * 0.07, tail - u * 0.01 - perp, tail + u * 0.03 - perp * 0.3],
                   qc("#e5484d", 210))

    @staticmethod
    def _draw_x(p: QPainter, c: QPointF, color: QColor, size: float = 5.0,
                width: float = 1.8) -> None:
        p.setPen(QPen(color, width))
        p.drawLine(QPointF(c.x() - size, c.y() - size), QPointF(c.x() + size, c.y() + size))
        p.drawLine(QPointF(c.x() - size, c.y() + size), QPointF(c.x() + size, c.y() - size))

    def _draw_ground_impact(self, p: QPainter) -> None:
        """脱靶：标出飞镖真正落地的地面坐标（轨迹继续画到落地）。"""
        if self.traj is None or self._hit_ok:
            return
        gx, gy = float(self.traj.ground[0]), float(self.traj.ground[1])
        c, zc = self._project([(gx, gy, 0.01)])
        if zc[0] <= 0.25:
            return
        col = QColor(C["danger"])
        self._line(p, (gx, gy, 0.0), (gx, gy, 0.45),
                   qc(C["danger"], 150), 1.1, dash=Qt.DotLine)
        self._draw_x(p, QPointF(*c[0]), col, 5.5, 2.0)
        f = QFont(self.font())
        f.setPointSizeF(8.0)
        p.setFont(f)
        text = f"地面落点 {gx:.2f} m / 横向 {gy:+.2f} m"
        tw = p.fontMetrics().horizontalAdvance(text)
        lx = c[0][0] + 8
        if lx + tw > self.width() - 6:
            lx = c[0][0] - tw - 10
        p.setPen(QPen(col))
        p.drawText(QPointF(max(4.0, lx), c[0][1] - 5), text)

    def _draw_measured(self, p: QPainter) -> None:
        """实测落点：命中投影到靶面；脱靶额外画出外推后的地面落点。"""
        if not self.measured or not self.target:
            return
        x_t, y_t, z_t, _w, _d = self.target
        for y, z in self.measured:
            px, py, _ = self.plate_point(y, z)
            hit = abs(py - y_t) <= self.target[3] / 2 and abs(px - x_t) <= self.target[4] / 2
            color = QColor(C["ok"] if hit else C["danger"])
            c, zc = self._project([(px, py, z_t + 0.006)])
            if zc[0] > 0.25:
                p.setBrush(qc(color.name(), 90))
                p.setPen(QPen(color, 1.3))
                p.drawEllipse(QPointF(*c[0]), 4.2, 3.2)
            if not hit:
                gx, gy, _ = self.ground_point(y, z)
                gc, gz = self._project([(gx, gy, 0.012)])
                if gz[0] > 0.25:
                    self._line(p, (px, py, z_t), (gx, gy, 0.0),
                               qc(C["danger"], 110), 1.0, dash=Qt.DotLine)
                    self._draw_x(p, QPointF(*gc[0]), color, 3.6, 1.5)

    def _draw_wind(self, p: QPainter) -> None:
        ws = self.cond.wind_speed
        if ws <= 0.05:
            return
        a = math.radians(self.cond.wind_dir_deg)
        base = np.array([3.0, -6.4, 0.35])
        tip = base + np.array([math.cos(a), math.sin(a), 0.0]) * min(3.0, 0.6 * ws + 1.0)
        self._line(p, base, tip, QColor(C["accent2"]), 2.2)
        # 箭头
        d = tip - base
        d = d / np.linalg.norm(d)
        side = np.cross(d, np.array([0.0, 0.0, 1.0])) * 0.22
        self._poly(p, [tip, tip - d * 0.32 + side, tip - d * 0.32 - side], QColor(C["accent2"]))
        pts, z = self._project([tip])
        if z[0] > 0.25:
            p.setPen(QPen(QColor(C["accent2"])))
            f = QFont(self.font())
            f.setPointSizeF(8.0)
            p.setFont(f)
            p.drawText(QPointF(pts[0][0] + 6, pts[0][1] - 4), f"{ws:.1f} m/s")

    def _draw_hud(self, p: QPainter) -> None:
        p.setPen(QPen(QColor(120, 150, 175)))
        f = QFont(self.font())
        f.setPointSizeF(8.5)
        p.setFont(f)
        p.drawText(QRectF(12, 8, self.width() - 24, 18), Qt.AlignLeft,
                   "三维弹道 · W/S 前进后退（Shift 加速）· A/D 左右平移 · 左键拖拽旋转 · 滚轮缩放 · 双击复位 · 靶面水平 · 绿点 = 实测落点 · × = 脱靶地面点")
        if self.traj is not None:
            p.setPen(QPen(QColor(C["accent"])))
            place = (f"落点 {self.target[0]:.2f} m" if (self.target and self._hit_ok)
                     else f"地面落点 {self.traj.ground[0]:.2f} m")
            p.drawText(QRectF(12, self.height() - 26, self.width() - 24, 18), Qt.AlignLeft,
                       f"飞行 {self._end_time():.3f}s  {place}  "
                       f"最高 {self.traj.apex_m:.2f} m")

    # ------------------------------------------------------------------ 交互
    def _apply_keys(self, dt: float) -> None:
        """W/S 沿视线直接前进/后退（推拉镜头），A/D 左右平移（不转视角）。"""
        if not self._keys:
            return
        fast = 2.0 if Qt.Key_Shift in self._keys else 1.0
        changed = False
        if Qt.Key_W in self._keys or Qt.Key_S in self._keys:
            k = 1.4 * fast * dt
            if Qt.Key_W in self._keys:
                self.cam_dist *= math.exp(-k)
            if Qt.Key_S in self._keys:
                self.cam_dist *= math.exp(k)
            self.cam_dist = float(np.clip(self.cam_dist, 4.0, 90.0))
            changed = True
        if Qt.Key_A in self._keys or Qt.Key_D in self._keys:
            a = math.radians(self.cam_yaw)
            right = np.array([-math.sin(a), math.cos(a), 0.0])   # 屏幕右向（水平）
            s = 0
            if Qt.Key_D in self._keys:
                s += 1
            if Qt.Key_A in self._keys:
                s -= 1
            self.center = self.center + right * (max(3.0, self.cam_dist * 0.5) * fast * dt * s)
            self.center[0] = float(np.clip(self.center[0], -15.0, 60.0))
            self.center[1] = float(np.clip(self.center[1], -30.0, 30.0))
            self.center[2] = float(np.clip(self.center[2], 0.2, 30.0))
            changed = True
        if changed:
            self.update()

    def keyPressEvent(self, ev) -> None:  # noqa: N802
        if ev.key() in (Qt.Key_W, Qt.Key_A, Qt.Key_S, Qt.Key_D, Qt.Key_Shift):
            if not ev.isAutoRepeat():
                self._keys.add(ev.key())
            ev.accept()
            return
        super().keyPressEvent(ev)

    def keyReleaseEvent(self, ev) -> None:  # noqa: N802
        if ev.key() in (Qt.Key_W, Qt.Key_A, Qt.Key_S, Qt.Key_D, Qt.Key_Shift):
            if not ev.isAutoRepeat():
                self._keys.discard(ev.key())
            ev.accept()
            return
        super().keyReleaseEvent(ev)

    def focusOutEvent(self, ev) -> None:  # noqa: N802
        self._keys.clear()
        super().focusOutEvent(ev)

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        if ev.button() != Qt.LeftButton:
            return
        self.setFocus(Qt.MouseFocusReason)
        self._last_drag = ev.position()
        self.setCursor(Qt.ClosedHandCursor)
        ev.accept()

    def mouseMoveEvent(self, ev) -> None:  # noqa: N802
        if self._last_drag is None:
            return
        d = ev.position() - self._last_drag
        self._last_drag = ev.position()
        self.cam_yaw = (self.cam_yaw + d.x() * 0.35) % 360
        self.cam_pitch = float(np.clip(self.cam_pitch + d.y() * 0.25, -5, 85))
        self.update()

    def mouseReleaseEvent(self, _ev) -> None:  # noqa: N802
        self._last_drag = None
        self.unsetCursor()

    def wheelEvent(self, ev) -> None:  # noqa: N802
        self.cam_dist = float(np.clip(self.cam_dist * (0.9 if ev.angleDelta().y() > 0 else 1.1), 4, 90))
        self.update()

    def mouseDoubleClickEvent(self, _ev) -> None:  # noqa: N802
        self._fit_camera()
        self.cam_yaw, self.cam_pitch = -46.0, 18.0
        self.update()

    def set_view(self, name: str) -> None:
        if name == "俯视":
            self.cam_pitch, self.cam_yaw = 72.0, -90.0
        elif name == "侧视":
            self.cam_pitch, self.cam_yaw = 4.0, 0.0
        else:
            self.cam_pitch, self.cam_yaw = 18.0, -46.0
        self.update()


class BallisticPage(QWidget):
    def __init__(self, ctl: Controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctl = ctl
        self.spec = DartSpec()
        self.cond = Conditions()
        self.launch = Launch()
        self.target = (16.0, 0.0, 0.85, 0.30, 0.30)
        self.traj: Trajectory | None = None
        self.ref: Trajectory | None = None
        self.req_tension = 0.0
        self.samples: list[Sample] = []
        self._ident = None
        self._seek_lock = False
        self.spread: SpreadResult | None = None

        # 去抖定时器必须先于 _build 创建：_load_cfg / _build 里的 setValue 会触发重算
        self._auto = QTimer(self)
        self._auto.setSingleShot(True)
        self._auto.setInterval(280)
        self._auto.timeout.connect(self._recalc)

        self._build()
        self._load_cfg()
        self.view.progress_changed.connect(self._on_progress)
        self.ctl.shot.connect(self._on_shot_feedback)
        self._auto.start(60)

    # ------------------------------------------------------------------ 构建
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        head = PageHeader(
            "三维弹道",
            "输入高度、风速与飞镖架力度 → 三维轨迹与落点；也可反推命中目标所需的力度与仰角"
            "（数值框可左右拖动或滚轮微调）")
        self.pill = StatusPill("就绪", C["accent2"])
        head.add_action(self.pill)
        root.addWidget(head)

        kpi = QGridLayout()
        kpi.setSpacing(12)
        self.k_req = Kpi("所需力度", "kg", C["accent"])
        self.k_land = Kpi("落点横向 / 纵向", "mm", C["ok"])
        self.k_fly = Kpi("飞行时间", "s", C["accent2"])
        self.k_wind = Kpi("风偏修正", "°", C["purple"])
        self.k_hit = Kpi("估算命中率", "%", C["warn"])
        for i, k in enumerate((self.k_req, self.k_land, self.k_fly, self.k_wind, self.k_hit)):
            kpi.addWidget(k, 0, i)
        root.addLayout(kpi)

        body = QHBoxLayout()
        body.setSpacing(12)

        card3d = Card("三维态势")
        self.view = View3D()
        card3d.body.addWidget(self.view, 1)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.btn_play = QPushButton("播放发射")
        self.btn_play.setObjectName("Primary")
        self.btn_play.clicked.connect(self._play)
        bar.addWidget(self.btn_play)
        btn_stop = QPushButton("停止")
        btn_stop.setObjectName("Ghost")
        btn_stop.clicked.connect(self.view.stop)
        bar.addWidget(btn_stop)
        bar.addWidget(QLabel("速度"))
        self.cmb_speed = QComboBox()
        self.cmb_speed.addItems(["0.25×", "0.5×", "1×", "2×"])
        self.cmb_speed.setCurrentIndex(2)
        self.cmb_speed.currentIndexChanged.connect(
            lambda i: setattr(self.view, "speed", [0.25, 0.5, 1.0, 2.0][i]))
        bar.addWidget(self.cmb_speed)
        self.chk_follow = QCheckBox("跟随镖体")
        self.chk_follow.setToolTip("播放时相机跟着飞镖走，便于观察近靶段的姿态")
        self.chk_follow.toggled.connect(lambda on: setattr(self.view, "follow", on))
        bar.addWidget(self.chk_follow)
        for name in ("等轴", "俯视", "侧视"):
            b = QPushButton(name)
            b.setObjectName("Ghost")
            b.clicked.connect(lambda _c=False, n=name: self.view.set_view(n))
            bar.addWidget(b)
        bar.addStretch(1)
        card3d.body.addLayout(bar)

        # 关键帧：点一下直接跳到该时刻，相当于发射过程的分镜
        strip = QHBoxLayout()
        strip.setSpacing(4)
        strip.addWidget(QLabel("关键帧"))
        for frac, name in ((0.00, "出膛"), (0.22, "爬升"), (0.45, "越顶"),
                           (0.68, "中段"), (0.86, "下压"), (1.00, "命中")):
            b = QPushButton(name)
            b.setObjectName("Ghost")
            b.clicked.connect(lambda _c=False, f=frac: self._jump(f))
            strip.addWidget(b)
        strip.addStretch(1)
        card3d.body.addLayout(strip)

        tl = QHBoxLayout()
        tl.setSpacing(8)
        tl.addWidget(QLabel("时间轴"))
        self.slider_t = QSlider(Qt.Horizontal)
        self.slider_t.setRange(0, 1000)
        self.slider_t.setValue(1000)
        self.slider_t.setToolTip("拖动可逐帧检查任意时刻的位置与速度")
        self.slider_t.valueChanged.connect(self._seek)
        tl.addWidget(self.slider_t, 1)
        self.lbl_t = QLabel("t --")
        self.lbl_t.setObjectName("KpiSub")
        self.lbl_t.setMinimumWidth(170)
        tl.addWidget(self.lbl_t)
        card3d.body.addLayout(tl)
        body.addWidget(card3d, 5)

        tabs = QTabWidget()
        tabs.addTab(self._tab_forward(), "正解")
        tabs.addTab(self._tab_inverse(), "反解")
        tabs.addTab(self._tab_wind(), "风修正")
        tabs.addTab(self._tab_mc(), "散布")
        tabs.addTab(self._tab_identify(), "反标定")
        tabs.setMinimumWidth(380)
        body.addWidget(tabs, 4)
        root.addLayout(body, 1)

    def _spin(self, lo: float, hi: float, val: float, step: float, suffix: str,
              dec: int = 2) -> SliderSpin:
        sp = SliderSpin()
        sp.setRange(lo, hi)
        sp.setDecimals(dec)
        sp.setSingleStep(step)
        sp.setValue(val)
        sp.setSuffix(suffix)
        sp.valueChanged.connect(lambda _v: self._auto.start())
        return sp

    def _row(self, grid: QGridLayout, r: int, label: str, w: QWidget, col: int = 0) -> None:
        grid.addWidget(QLabel(label), r, col * 2)
        grid.addWidget(w, r, col * 2 + 1)

    def _tab_forward(self) -> QWidget:
        page = _dark_widget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)

        env = Card("环境与镖参数")
        g1 = QGridLayout()
        g1.setSpacing(5)
        self.spin_h = self._spin(0.0, 3.0, 0.85, 0.05, " m")
        self.spin_wind = self._spin(0.0, 15.0, 0.0, 0.5, " m/s")
        self.spin_wdir = self._spin(0.0, 359.0, 0.0, 15.0, " °", 0)
        self.spin_temp = self._spin(-10.0, 45.0, 25.0, 1.0, " °C", 0)
        self.spin_press = self._spin(80.0, 110.0, 101.3, 0.3, " kPa")
        self.spin_mass = self._spin(0.02, 0.5, 0.15, 0.01, " kg", 3)
        self.spin_dia = self._spin(0.01, 0.10, 0.040, 0.002, " m", 3)
        self.spin_cd = self._spin(0.1, 1.2, 0.55, 0.05, " ")
        self.spin_gain = self._spin(4.0, 14.0, 8.4, 0.1, " ")
        self._row(g1, 0, "发射高度", self.spin_h)
        self._row(g1, 1, "风速", self.spin_wind)
        self._row(g1, 2, "风向", self.spin_wdir)
        self._row(g1, 0, "气温", self.spin_temp, 1)
        self._row(g1, 1, "气压", self.spin_press, 1)
        self._row(g1, 2, "镖质量", self.spin_mass, 1)
        self._row(g1, 3, "镖直径", self.spin_dia)
        self._row(g1, 4, "阻力系数", self.spin_cd)
        self._row(g1, 5, "速度系数", self.spin_gain)
        env.body.addLayout(g1)
        lay.addWidget(env)

        fire = Card("发射与目标")
        g2 = QGridLayout()
        g2.setSpacing(5)
        self.spin_tension = self._spin(1.0, 60.0, 3.6, 0.2, " kg")
        self.spin_pitch = self._spin(-5.0, 35.0, 20.0, 0.5, " °", 1)
        self.spin_yaw = self._spin(-8.0, 8.0, 0.0, 0.05, " °")
        self.spin_dist = self._spin(3.0, 28.0, 16.0, 0.1, " m")
        self.spin_ty = self._spin(-6.0, 6.0, 0.0, 0.1, " m")
        self.spin_tz = self._spin(0.0, 3.0, 0.85, 0.05, " m")
        self.spin_tw = self._spin(0.05, 2.0, 0.30, 0.05, " m")
        self.spin_th = self._spin(0.05, 2.0, 0.30, 0.05, " m")
        self._row(g2, 0, "架体力度", self.spin_tension)
        self._row(g2, 1, "发射仰角", self.spin_pitch)
        self._row(g2, 2, "发射 Yaw", self.spin_yaw)
        self._row(g2, 0, "目标距离", self.spin_dist, 1)
        self._row(g2, 1, "横向偏移", self.spin_ty, 1)
        self._row(g2, 2, "目标高度", self.spin_tz, 1)
        self._row(g2, 3, "靶面宽", self.spin_tw)
        self._row(g2, 3, "靶面深", self.spin_th, 1)
        fire.body.addLayout(g2)
        lay.addWidget(fire)

        self.lbl_fwd = QLabel("—")
        self.lbl_fwd.setObjectName("PageHint")
        self.lbl_fwd.setWordWrap(True)
        lay.addWidget(self.lbl_fwd)
        lay.addStretch(1)

        # 按钮固定在标签页底部，不随内容滚动，避免被裁切
        holder = _dark_widget()
        outer = QVBoxLayout(holder)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)
        outer.addWidget(self._scroll(page), 1)
        row = QHBoxLayout()
        btn = QPushButton("解算轨迹")
        btn.setObjectName("Primary")
        btn.clicked.connect(self._recalc)
        row.addWidget(btn)
        btn2 = QPushButton("发送到飞镖架")
        btn2.setObjectName("Ghost")
        btn2.clicked.connect(self._apply_tension)
        row.addWidget(btn2)
        outer.addLayout(row)
        return holder

    def _tab_inverse(self) -> QWidget:
        page = _dark_widget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        card = Card("反推力度")
        g = QGridLayout()
        g.setSpacing(6)
        self.cmb_mode = QComboBox()
        self.cmb_mode.addItems(["固定仰角 → 解力度", "固定力度 → 解仰角"])
        self.cmb_mode.currentIndexChanged.connect(lambda _i: self._solve())
        g.addWidget(self.cmb_mode, 0, 0, 1, 2)
        g.addWidget(QLabel("目标距离取「正解」页设置"), 1, 0, 1, 2)
        card.body.addLayout(g)
        lay.addWidget(card)

        row = QHBoxLayout()
        btn = QPushButton("开始反解")
        btn.setObjectName("Primary")
        btn.clicked.connect(self._solve)
        row.addWidget(btn)
        self.btn_send = QPushButton("下发到飞镖架")
        self.btn_send.setObjectName("Ghost")
        self.btn_send.clicked.connect(self._apply_tension)
        row.addWidget(self.btn_send)
        lay.addLayout(row)

        self.lbl_inv = QLabel("等待求解")
        self.lbl_inv.setWordWrap(True)
        self.lbl_inv.setStyleSheet(f"color:{C['text']}; font-size:12px; line-height:1.7;")
        lay.addWidget(self.lbl_inv)

        tip = QLabel("说明：解力度时固定当前仰角；解仰角时固定当前架体力度。"
                     "仰角拉高、力度降低即可得到高抛弹道（飞镖自上而下落入水平靶面）。"
                     "残差 > 5 mm 说明该构型不可达，需要调整发射位或仰角。")
        tip.setObjectName("PageHint")
        tip.setWordWrap(True)
        lay.addWidget(tip)
        lay.addStretch(1)
        return self._scroll(page)

    def _tab_wind(self) -> QWidget:
        page = _dark_widget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        card = Card("风偏补偿")
        g = QGridLayout()
        g.setSpacing(6)
        self.spin_w2 = self._spin(0.0, 15.0, 3.0, 0.5, " m/s")
        self.spin_wd2 = self._spin(0.0, 359.0, 90.0, 15.0, " °", 0)
        self._row(g, 0, "风速", self.spin_w2)
        self._row(g, 1, "风向", self.spin_wd2)
        card.body.addLayout(g)
        lay.addWidget(card)

        row = QHBoxLayout()
        btn = QPushButton("计算补偿")
        btn.setObjectName("Primary")
        btn.clicked.connect(self._wind_fix)
        row.addWidget(btn)
        self.btn_write = QPushButton("写入飞镖架")
        self.btn_write.setObjectName("Ghost")
        self.btn_write.clicked.connect(self._write_wind)
        row.addWidget(self.btn_write)
        lay.addLayout(row)

        self.lbl_wind = QLabel("风向 0° 为顺风，90° 为从左吹向右。")
        self.lbl_wind.setWordWrap(True)
        self.lbl_wind.setStyleSheet(f"color:{C['text']}; font-size:12px; line-height:1.7;")
        lay.addWidget(self.lbl_wind)
        lay.addStretch(1)
        return self._scroll(page)

    def _tab_mc(self) -> QWidget:
        page = _dark_widget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        card = Card("散布与命中率")
        g = QGridLayout()
        g.setSpacing(6)
        self.spin_st = self._spin(0.0, 10.0, 1.5, 0.5, " %")
        self.spin_sw = self._spin(0.0, 5.0, 0.6, 0.1, " m/s")
        self.spin_sy = self._spin(0.0, 1.0, 0.02, 0.01, " °", 3)
        self.spin_n = SliderSpin(integer=True)
        self.spin_n.setRange(100, 2000)
        self.spin_n.setSingleStep(100)
        self.spin_n.setValue(400)
        self._row(g, 0, "力度误差 σ", self.spin_st)
        self._row(g, 1, "风速误差 σ", self.spin_sw)
        self._row(g, 2, "Yaw 误差 σ", self.spin_sy)
        self._row(g, 3, "样本数", self.spin_n)
        card.body.addLayout(g)
        lay.addWidget(card)

        btn = QPushButton("运行蒙特卡洛")
        btn.setObjectName("Primary")
        btn.clicked.connect(self._run_mc)
        lay.addWidget(btn)

        self.lbl_mc = QLabel("尚未评估")
        self.lbl_mc.setWordWrap(True)
        self.lbl_mc.setStyleSheet(f"color:{C['text']}; font-size:12px; line-height:1.7;")
        lay.addWidget(self.lbl_mc)
        lay.addStretch(1)
        return self._scroll(page)

    def _tab_identify(self) -> QWidget:
        page = _dark_widget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)

        card = Card("实测反标定")
        tip = QLabel("用实弹落点反推速度系数与阻力系数；至少 3 发，建议覆盖两个力度与两个距离")
        tip.setObjectName("PageHint")
        tip.setWordWrap(True)
        card.body.addWidget(tip)

        self.table_ident = QTableWidget(0, 6)
        self.table_ident.setHorizontalHeaderLabels(
            ["#", "距离 m", "力度 kg", "y mm", "z mm", "残差 mm"])
        self.table_ident.verticalHeader().setVisible(False)
        self.table_ident.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table_ident.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table_ident.setMinimumHeight(300)      # 8 条样本一屏看完，免滚动
        head = self.table_ident.horizontalHeader()
        for i in range(5):
            head.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        head.setSectionResizeMode(5, QHeaderView.Stretch)
        card.body.addWidget(self.table_ident)
        lay.addWidget(card)
        lay.addStretch(1)

        holder = _dark_widget()
        outer = QVBoxLayout(holder)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)
        outer.addWidget(self._scroll(page), 1)

        row1 = QHBoxLayout()
        row1.setSpacing(6)
        b_imp = QPushButton("导入发射记录")
        b_imp.clicked.connect(self._ident_import)
        row1.addWidget(b_imp)
        b_demo = QPushButton("载入示例")
        b_demo.clicked.connect(self._ident_demo)
        row1.addWidget(b_demo)
        b_clear = QPushButton("清空")
        b_clear.clicked.connect(self._ident_clear)
        row1.addWidget(b_clear)
        outer.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(6)
        b_run = QPushButton("开始反标定")
        b_run.setObjectName("Primary")
        b_run.clicked.connect(self._ident_run)
        row2.addWidget(b_run)
        b_apply = QPushButton("应用到正解")
        b_apply.clicked.connect(self._ident_apply)
        row2.addWidget(b_apply)
        outer.addLayout(row2)

        self.lbl_ident = QLabel("尚未反标定")
        self.lbl_ident.setWordWrap(True)
        self.lbl_ident.setMinimumHeight(64)
        self.lbl_ident.setStyleSheet(
            f"color:{C['text']}; font-size:12px; line-height:1.7;"
            f"background:{C['card']}; border:1px solid {C['border_soft']};"
            f"border-radius:6px; padding:8px;")
        outer.addWidget(self.lbl_ident)
        return holder

    def _ident_refresh(self) -> None:
        self.table_ident.setRowCount(len(self.samples))
        for i, s in enumerate(self.samples):
            vals = [str(i + 1), f"{s.distance_m:.2f}", f"{s.tension_kg:.2f}",
                    f"{s.y_m * 1000:+.1f}", f"{s.z_m * 1000:+.1f}", ""]
            for c, v in enumerate(vals):
                self.table_ident.setItem(i, c, QTableWidgetItem(v))

    def _ident_import(self) -> None:
        shots = self.ctl.session.shots[-12:]
        if not shots:
            self.lbl_ident.setText("发射记录为空：先在标定页或赛场场景页打几发。")
            return
        ty, tz = self.spin_ty.value(), self.spin_tz.value()
        self.samples = [Sample(s.distance_m, s.tension_kg,
                               ty + s.off_x_mm / 1000.0,
                               tz + s.off_y_mm / 1000.0,
                               tag=f"第{s.shot_id}发") for s in shots]
        self._ident_refresh()
        self.lbl_ident.setText(f"已导入 {len(self.samples)} 发实测数据，可直接开始反标定。")

    def _ident_demo(self) -> None:
        self._read_cond()
        self.samples = synthetic(cond=self.cond, mass_kg=self.spin_mass.value(),
                                 diam_m=self.spin_dia.value())
        self._ident_refresh()
        self.lbl_ident.setText(
            f"已载入 {len(self.samples)} 发示例数据（由真值 8.05 / 0.62 / 2.1° / -0.06° "
            f"加 1.5 mm 噪声生成），可用来验证反标定是否收敛。")

    def _ident_clear(self) -> None:
        self.samples = []
        self.table_ident.setRowCount(0)
        self.lbl_ident.setText("已清空")

    def _ident_run(self) -> None:
        if len(self.samples) < 3:
            self.lbl_ident.setText("样本不足：至少 3 发，建议 6 发以上。")
            return
        self._read_cond()
        self.pill.set_state("反标定中", C["accent2"])
        self.repaint()
        t0 = time.perf_counter()
        try:
            res = ident_fit(self.samples, self.cond, self.spin_mass.value(),
                            self.spin_dia.value(),
                            (self.spin_gain.value(), self.spin_cd.value(),
                             self.spin_pitch.value(), self.spin_yaw.value()))
        except Exception as exc:                       # 数值异常时给出明确提示
            self.lbl_ident.setText(f"反标定失败：{exc}")
            self.pill.set_state("失败", C["danger"])
            return
        ms = (time.perf_counter() - t0) * 1000
        self._ident = res
        for i, v in enumerate(res.resid_after_mm):
            self.table_ident.setItem(i, 5, QTableWidgetItem("—" if v != v else f"{v:.1f}"))
        self.lbl_ident.setText(
            f"速度系数 <b>{res.gain:.3f}</b> · 阻力系数 <b>{res.cd:.3f}</b><br>"
            f"等效仰角 <b>{res.pitch_deg:.2f}°</b> · Yaw 零偏 <b>{res.yaw_deg:+.3f}°</b><br>"
            f"RMSE <b>{res.rmse_before_mm:.1f} mm → {res.rmse_after_mm:.1f} mm</b> · "
            f"{res.iters} 次迭代 / {res.evals} 次积分 · {ms:.0f} ms")
        self.pill.set_state("反标定完成", C["ok"])

    def _ident_apply(self) -> None:
        res = getattr(self, "_ident", None)
        if res is None:
            self.lbl_ident.setText("先跑一次反标定，再应用结果。")
            return
        self.spin_gain.setValue(round(res.gain, 3))
        self.spin_cd.setValue(round(res.cd, 3))
        self._recalc()
        self.lbl_ident.setText(self.lbl_ident.text() +
                               "<br><span style='color:#4bd18b'>已写入正解参数并重算轨迹。</span>")
        self.pill.set_state("已应用", C["ok"])

    def _scroll(self, w: QWidget) -> QScrollArea:
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.NoFrame)
        vp = area.viewport()
        vp.setAttribute(Qt.WA_StyledBackground, True)
        vp.setStyleSheet(f"background:{C['bg']};")
        area.setWidget(w)
        return area

    # ------------------------------------------------------------------ 配置
    def _load_cfg(self) -> None:
        cfg = self.ctl.cfg
        self.spin_h.setValue(float(cfg.get("ballistic", "height_m", 0.85)))
        self.spin_wind.setValue(float(cfg.get("ballistic", "wind", 0.0)))
        self.spin_wdir.setValue(float(cfg.get("ballistic", "wind_dir", 0.0)))
        self.spin_gain.setValue(float(cfg.get("ballistic", "v0_gain", 8.4)))
        self.spin_mass.setValue(float(cfg.get("ballistic", "mass_kg", 0.15)))
        self.spin_cd.setValue(float(cfg.get("ballistic", "cd", 0.55)))
        self.spin_dist.setValue(float(cfg.get("ballistic", "distance", 16.0)))

    def _save_cfg(self) -> None:
        cfg = self.ctl.cfg
        cfg.set("ballistic", "height_m", self.spin_h.value())
        cfg.set("ballistic", "wind", self.spin_wind.value())
        cfg.set("ballistic", "wind_dir", self.spin_wdir.value())
        cfg.set("ballistic", "v0_gain", self.spin_gain.value())
        cfg.set("ballistic", "mass_kg", self.spin_mass.value())
        cfg.set("ballistic", "cd", self.spin_cd.value())
        cfg.set("ballistic", "distance", self.spin_dist.value())

    # ------------------------------------------------------------------ 计算
    def _read_cond(self) -> None:
        self.cond = Conditions(
            height_m=self.spin_h.value(), wind_speed=self.spin_wind.value(),
            wind_dir_deg=self.spin_wdir.value(), temp_c=self.spin_temp.value(),
            pressure_kpa=self.spin_press.value(),
        )
        self.spec = DartSpec(mass_kg=self.spin_mass.value(), diameter_m=self.spin_dia.value(),
                             drag_cd=self.spin_cd.value(), v0_gain=self.spin_gain.value())
        self.launch = Launch(self.spin_tension.value(), self.spin_pitch.value(), self.spin_yaw.value())
        self.target = (self.spin_dist.value(), self.spin_ty.value(), self.spin_tz.value(),
                       self.spin_tw.value(), self.spin_th.value())

    def _recalc(self) -> None:
        self._read_cond()
        self.view.set_spread(None)          # 参数已变，旧散布不再对应当前弹道
        self.spread = None
        t0 = time.perf_counter()
        self.traj = simulate(self.cond, self.spec, self.launch, self.target[0])
        no_wind = Conditions(self.cond.height_m, 0.0, 0.0, self.cond.temp_c, self.cond.pressure_kpa)
        self.ref = simulate(no_wind, self.spec, self.launch, self.target[0])
        ms = (time.perf_counter() - t0) * 1000.0

        self.view.set_trajectory(self.traj, self.ref, self.cond, self.target)
        ty, tz = self.target[1], self.target[2]
        meas = [(ty + s.off_x_mm / 1000.0, tz + s.off_y_mm / 1000.0)
                for s in self.ctl.session.shots
                if abs(s.distance_m - self.target[0]) < 0.5][-20:]
        self.view.set_measured(meas)
        hit = self.traj.target_hit
        if hit is not None:
            px, py, _ = self.view.plate_point(*hit)
            dy = (py - self.target[1]) * 1000.0
            dx = (px - self.target[0]) * 1000.0
            self.k_land.set(f"{dy:+.0f} / {dx:+.0f}", "横向 / 纵向")
            ok = abs(dy) <= self.target[3] * 500 and abs(dx) <= self.target[4] * 500
            self.pill.set_state("命中" if ok else "未命中", C["ok"] if ok else C["warn"])
        else:
            self.k_land.set("—", "未到达靶面")
            self.pill.set_state("落地提前", C["warn"])
        self.k_fly.set(f"{self.traj.t_hit if hit is not None and ok else self.traj.flight_time:.3f}",
                       "到达靶面" if hit is not None and ok else "落地")
        if self.req_tension and abs(self.launch.tension_kg - self.req_tension) < 0.05:
            self.k_req.set(f"{self.launch.tension_kg:.2f}", "反解结果")
        else:
            self.k_req.set(f"{self.launch.tension_kg:.1f}", "当前架体力度")
        self.k_wind.set(f"{self.launch.yaw_deg:+.2f}", "当前 Yaw 偏置")

        idx = min(self.view._end_idx, len(self.traj.speed) - 1)
        self.lbl_fwd.setText(
            f"出膛 {self.spec.muzzle_speed(self.launch.tension_kg):.1f} m/s · "
            f"最高 {self.traj.apex_m:.2f} m · 地面落点 {self.traj.ground[0]:.2f} m / "
            f"横向 {self.traj.ground[1]:+.2f} m · "
            f"着靶速度 {self.traj.speed[idx]:.1f} m/s · 着角 {self.traj.cross_angle_deg:.1f}°<br>"
            f"空气密度 {self.cond.density:.3f} kg/m³ · 解算耗时 {ms:.1f} ms")
        self._save_cfg()
        self._update_time_label()

    def _solve(self) -> None:
        self._read_cond()
        self.pill.set_state("解算中", C["accent2"])
        self.repaint()
        t0 = time.perf_counter()
        if self.cmb_mode.currentIndex() == 0:
            res = solve_tension(self.cond, self.spec, self.launch.pitch_deg,
                                self.launch.yaw_deg, self.target[:3])
            ms = (time.perf_counter() - t0) * 1000
            if res is None:
                self.lbl_inv.setText("该仰角下不可达：目标高于最大力度弹道或低于最小力度弹道。")
                self.pill.set_state("无解", C["danger"])
                return
            tension, resid = res
            self.req_tension = tension
            self.spin_tension.setValue(round(tension, 2))
            self.lbl_inv.setText(
                f"所需力度 <b>{tension:.2f} kg</b>（当前仰角 {self.launch.pitch_deg:.2f}°）<br>"
                f"高度残差 {resid * 1000:+.1f} mm · 求解 {ms:.0f} ms<br>"
                f"先把力度拉到 {tension:.2f} kg，再微调 Yaw 抵消风偏。")
            self._recalc()
            self.k_req.set(f"{tension:.2f}", "反解结果")
        else:
            pitch = solve_pitch(self.cond, self.spec, self.launch.tension_kg,
                                self.launch.yaw_deg, self.target[:3])
            ms = (time.perf_counter() - t0) * 1000
            if pitch is None:
                self.lbl_inv.setText("该力度下无可行仰角，请改变发射位或换更大力度。")
                self.pill.set_state("无解", C["danger"])
                return
            self.spin_pitch.setValue(round(pitch, 3))
            self.lbl_inv.setText(
                f"所需仰角 <b>{pitch:.2f}°</b>（当前力度 {self.launch.tension_kg:.2f} kg）<br>"
                f"求解 {ms:.0f} ms")
        self.pill.set_state("已求解", C["ok"])
        self._recalc()

    def _wind_fix(self) -> None:
        self._read_cond()
        cond = Conditions(self.cond.height_m, self.spin_w2.value(), self.spin_wd2.value(),
                          self.cond.temp_c, self.cond.pressure_kpa)
        yaw = solve_yaw(cond, self.spec, self.launch, self.target[:3])
        base = solve_tension(Conditions(cond.height_m, 0, 0, cond.temp_c, cond.pressure_kpa),
                             self.spec, self.launch.pitch_deg, self.launch.yaw_deg, self.target[:3])
        windy = solve_tension(cond, self.spec, self.launch.pitch_deg,
                              yaw if yaw is not None else self.launch.yaw_deg, self.target[:3])
        if yaw is None or windy is None:
            self.lbl_wind.setText("当前风速下无法配平，检查风向或提高力度上限。")
            self.pill.set_state("不可达", C["danger"])
            return
        self._yaw_fix = yaw
        self._ten_fix = windy[0]
        d_t = (windy[0] - (base[0] if base else self.launch.tension_kg))
        self.k_wind.set(f"{yaw:+.2f}", "补偿后 Yaw")
        self.lbl_wind.setText(
            f"风 {cond.wind_speed:.1f} m/s @ {cond.wind_dir_deg:.0f}°<br>"
            f"Yaw 补偿 <b>{yaw:+.3f}°</b>（相对零偏置）<br>"
            f"力度补偿 <b>{d_t:+.2f} kg</b> → {windy[0]:.2f} kg<br>"
            f"写入后 705 风偏增益与 706 仰角偏置即可让下位机自动跟随。")
        self.pill.set_state("已补偿", C["accent"])

    def _run_mc(self) -> None:
        self._read_cond()
        t0 = time.perf_counter()
        res = monte_carlo(self.cond, self.spec, self.launch, self.target[:3],
                          (self.target[3], self.target[4]),
                          sigma_tension_pct=self.spin_st.value(),
                          sigma_wind=self.spin_sw.value(),
                          sigma_yaw_deg=self.spin_sy.value(),
                          n=self.spin_n.value())
        ms = (time.perf_counter() - t0) * 1000
        self.spread = res
        self.view.set_spread(res)

        # 水平靶面判据：把每条弹道在 x=靶距处的 (y,z) 折算成靶面上的 (横向, 纵向)
        x_t, y_t, _z_t, w, d = self.target
        mapped = self.view.mapped_spread()      # 复用视图缓存的折算结果，与椭圆同源
        if mapped is not None and len(mapped):
            dx = mapped[:, 0] - x_t
            dy = mapped[:, 1] - y_t
            hit = (np.abs(dy) <= w / 2) & (np.abs(dx) <= d / 2)
            ratio = float(hit.mean())
            cep = float(np.percentile(np.hypot(dx, dy), 50) * 1000)
            sy, sx = float(np.std(dy) * 1000), float(np.std(dx) * 1000)
            my, mx = float(dy.mean() * 1000), float(dx.mean() * 1000)
        else:
            ratio = cep = sy = sx = my = mx = 0.0
        n_mapped = 0 if mapped is None else len(mapped)

        self.k_hit.set(f"{ratio * 100:.0f}", f"{n_mapped} 次抽样")
        self.lbl_mc.setText(
            f"命中率 <b>{ratio * 100:.1f}%</b> · CEP {cep:.1f} mm<br>"
            f"σ 横向 {sy:.1f} mm · σ 纵向 {sx:.1f} mm<br>"
            f"平均偏差 横向 {my:+.1f} mm / 纵向 {mx:+.1f} mm<br>"
            f"{n_mapped} 条弹道向量化积分，耗时 {ms:.0f} ms")
        self.pill.set_state(f"命中率 {ratio * 100:.0f}%",
                            C["ok"] if ratio > 0.75 else C["warn"])

    # ------------------------------------------------------------------ 下发
    def _play(self) -> None:
        if self.traj is None:
            self._recalc()
        self.view.play()

    def _jump(self, frac: float) -> None:
        if self.traj is None:
            self._recalc()
        self.view.playing = False
        self.view.progress = frac
        self.view.update()
        if frac >= 0.999:
            self.view.trigger_impact()       # 跳到"命中"时给一次反馈
        self.slider_t.setValue(round(frac * 1000))
        self._update_time_label()

    def _on_shot_feedback(self, rec) -> None:
        """真实发射回报到达时，在靶面播放命中/脱靶反馈。"""
        if not self.target or abs(rec.distance_m - self.target[0]) > 0.5:
            return
        y = self.target[1] + rec.off_x_mm / 1000.0
        z = self.target[2] + rec.off_y_mm / 1000.0
        if rec.hit:
            px, py, _ = self.view.plate_point(y, z)
            self.view.flash_hit(px, py, self.target[2], True)
        else:                                   # 脱靶：反馈打在真实地面落点
            gx, gy, _ = self.view.ground_point(y, z)
            self.view.flash_hit(gx, gy, 0.0, False)

    # ------------------------------------------------------------------ 时间轴
    def _seek(self, value: int) -> None:
        if self._seek_lock:
            return
        self.view.playing = False
        self.view.progress = value / 1000.0
        self.view.update()
        self._update_time_label()

    def _on_progress(self, progress: float) -> None:
        self._seek_lock = True
        self.slider_t.setValue(round(progress * 1000))
        self._seek_lock = False
        self._update_time_label()

    def _update_time_label(self) -> None:
        if self.traj is None:
            self.lbl_t.setText("t --")
            return
        t_end = self.view._end_time()
        t = self.view.progress * t_end
        idx = self.view._dart_index()
        speed = float(self.traj.speed[idx])
        self.lbl_t.setText(
            f"t {t:.3f} / {t_end:.3f} s　·　v {speed:.1f} m/s")

    def _apply_tension(self) -> None:
        tension = self.req_tension or self.spin_tension.value()
        self.ctl.set_tension(tension)
        self.ctl.event.emit(EventRecord(time.time(), 1, 0,
                                        f"弹道解算下发力度 {tension:.2f} kg"))
        self.pill.set_state(f"已下发 {tension:.1f} kg", C["accent"])

    def _write_wind(self) -> None:
        yaw = getattr(self, "_yaw_fix", 0.0)
        gain = abs(yaw) * 2.0 if abs(yaw) > 0.001 else 0.0
        self.ctl.set_param(705, round(gain, 2))
        self.ctl.set_param(706, round(-yaw, 3))
        self.ctl.event.emit(EventRecord(time.time(), 1, 0,
                                        f"写入风偏补偿 gain={gain:.2f} pitch_offset={-yaw:+.3f}°"))
        self.pill.set_state("已写补偿", C["ok"])
