"""标定：落点数据 -> 拉力/距离最小二乘拟合 -> 下发下位机。

对应赛季规划中的标定流程：
    识别引导灯 -> 调 Yaw 使目标居中 -> 发射录屏 -> 点击落点得水平偏移
    -> 记录 (距离, 拉力, 偏移) -> 最小二乘拟合“拉力—距离”关系 -> 保存/下发
"""
from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np


@dataclass
class CalibPoint:
    distance_m: float
    tension_kg: float
    off_x_mm: float
    off_y_mm: float
    note: str = ""
    ts: float = field(default_factory=time.time)

    @property
    def radius_mm(self) -> float:
        return math.hypot(self.off_x_mm, self.off_y_mm)


@dataclass
class FitResult:
    order: int                     # 1 线性 / 2 二次
    coeffs: list[float]            # 高次在前：[k, b] 或 [a, b, c]
    r2: float
    rmse: float
    residuals: list[float]
    n: int

    @property
    def k(self) -> float:
        """下发给下位机的线性斜率 T = quad·d² + k·d + b。"""
        return self.coeffs[0] if self.order == 1 else self.coeffs[1]

    @property
    def b(self) -> float:
        return self.coeffs[1] if self.order == 1 else self.coeffs[2]

    @property
    def quad(self) -> float:
        return 0.0 if self.order == 1 else self.coeffs[0]

    def predict(self, d: float) -> float:
        if self.order == 1:
            return self.coeffs[0] * d + self.coeffs[1]
        a, b, c = self.coeffs
        return a * d * d + b * d + c

    def describe(self) -> str:
        if self.order == 1:
            return f"T = {self.coeffs[0]:.4f}·d + {self.coeffs[1]:.3f}"
        a, b, c = self.coeffs
        return f"T = {a:.5f}·d² + {b:.4f}·d + {c:.3f}"


def _stats(y: np.ndarray, yhat: np.ndarray) -> tuple[float, float]:
    ss_res = float(np.sum((y - yhat) ** 2))
    ss_tot = float(np.sum((y - np.mean(y)) ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 1e-12 else 1.0
    rmse = math.sqrt(ss_res / len(y)) if len(y) else 0.0
    return r2, rmse


def fit(points: list[CalibPoint], order: int = 1) -> FitResult | None:
    """以「距离」为自变量、「拉力」为因变量做最小二乘拟合。"""
    pts = [p for p in points if p.distance_m > 0 and p.tension_kg > 0]
    n = len(pts)
    if n < order + 1:
        return None
    d = np.array([p.distance_m for p in pts], dtype=float)
    t = np.array([p.tension_kg for p in pts], dtype=float)
    deg = 1 if order == 1 else 2
    coeffs = np.polyfit(d, t, deg)
    yhat = np.polyval(coeffs, d)
    r2, rmse = _stats(t, yhat)
    return FitResult(
        order=order,
        coeffs=[float(c) for c in coeffs],
        r2=r2,
        rmse=rmse,
        residuals=[float(v) for v in (t - yhat)],
        n=n,
    )


def suggest_tension(points: list[CalibPoint], distance_m: float, order: int = 1) -> float | None:
    res = fit(points, order)
    return None if res is None else res.predict(distance_m)


class CalibStore:
    """标定点持久化，供多次调试累积。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.points: list[CalibPoint] = []
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self.points = [CalibPoint(**p) for p in raw.get("points", [])]
        except (OSError, TypeError, ValueError):
            self.points = []

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"updated": time.time(), "points": [asdict(p) for p in self.points]}
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def add(self, p: CalibPoint) -> None:
        self.points.append(p)
        self.save()

    def remove(self, index: int) -> None:
        if 0 <= index < len(self.points):
            self.points.pop(index)
            self.save()

    def clear(self) -> None:
        self.points.clear()
        self.save()
