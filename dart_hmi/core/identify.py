"""用实测弹道反标气动参数：拟合速度系数、阻力系数与等效发射角。

思路：
    实测落点 (y, z) 同时受出膛速度、阻力、仰角、Yaw 零偏影响。
    固定镖质量与直径，用 Nelder-Mead 在 4 维空间里最小化
        Σ[(y_pred - y_meas)² + (z_pred - z_meas)²]
    每轮迭代按距离分组，用向量化积分一次算出整组弹道。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .ballistics import Conditions, DartSpec, Launch, simulate_many


@dataclass
class Sample:
    distance_m: float
    tension_kg: float
    y_m: float
    z_m: float
    tag: str = ""

    @property
    def label(self) -> str:
        return self.tag or f"{self.distance_m:.1f}m/{self.tension_kg:.1f}kg"


@dataclass
class IdentResult:
    gain: float
    cd: float
    pitch_deg: float
    yaw_deg: float
    rmse_before_mm: float
    rmse_after_mm: float
    iters: int
    evals: int
    samples: list[Sample] = field(default_factory=list)
    resid_before_mm: list[float] = field(default_factory=list)
    resid_after_mm: list[float] = field(default_factory=list)

    @property
    def improved(self) -> bool:
        return self.rmse_after_mm < self.rmse_before_mm


BOUNDS = ((5.0, 12.5), (0.15, 1.20), (-8.0, 15.0), (-4.0, 4.0))


def _clamp(p: np.ndarray) -> np.ndarray:
    return np.array([min(max(p[i], BOUNDS[i][0]), BOUNDS[i][1]) for i in range(len(p))])


def _predict(params: np.ndarray, samples: list[Sample], cond: Conditions,
             mass: float, dia: float, dt: float = 0.004) -> np.ndarray:
    """返回每条样本在靶面处的 (y, z)，未到达靶面为 nan。"""
    gain, cd, pitch, yaw = _clamp(params)
    spec = DartSpec(mass_kg=mass, diameter_m=dia, drag_cd=float(cd), v0_gain=float(gain))

    groups: dict[float, list[int]] = {}
    for i, s in enumerate(samples):
        groups.setdefault(round(s.distance_m, 3), []).append(i)

    out = np.full((len(samples), 2), np.nan)
    for dist, idx in groups.items():
        launches = [Launch(samples[i].tension_kg, float(pitch), float(yaw)) for i in idx]
        arr = simulate_many(cond, spec, launches, dist, dt=dt)
        for k, i in enumerate(idx):
            out[i] = arr[k]
    return out


def _cost(params: np.ndarray, samples: list[Sample], cond: Conditions,
          mass: float, dia: float, dt: float = 0.004) -> float:
    pred = _predict(params, samples, cond, mass, dia, dt)
    r = np.hypot(pred[:, 0] - np.array([s.y_m for s in samples]),
                 pred[:, 1] - np.array([s.z_m for s in samples]))
    r = np.where(np.isnan(r), 1.0, r)
    return float(np.sqrt(np.mean(r * r)))


def _nelder_mead(f, x0: np.ndarray, step: np.ndarray,
                 max_iter: int = 220, tol: float = 1e-5) -> tuple[np.ndarray, float, int, int]:
    n = len(x0)
    sim = [np.asarray(x0, float)]
    for i in range(n):
        p = np.asarray(x0, float).copy()
        p[i] += step[i]
        sim.append(p)
    vals = [f(p) for p in sim]
    evals = len(vals)
    it = 0
    for it in range(1, max_iter + 1):
        order = np.argsort(vals)
        sim = [sim[i] for i in order]
        vals = [vals[i] for i in order]
        if abs(vals[-1] - vals[0]) <= tol:
            break
        centroid = np.mean(sim[:-1], axis=0)
        xr = centroid + (centroid - sim[-1])
        fr = f(xr)
        evals += 1
        if fr < vals[0]:
            xe = centroid + 2.0 * (centroid - sim[-1])
            fe = f(xe)
            evals += 1
            sim[-1], vals[-1] = (xe, fe) if fe < fr else (xr, fr)
        elif fr < vals[-2]:
            sim[-1], vals[-1] = xr, fr
        else:
            xc = centroid + 0.5 * (sim[-1] - centroid)
            fc = f(xc)
            evals += 1
            if fc < vals[-1]:
                sim[-1], vals[-1] = xc, fc
            else:
                for i in range(1, n + 1):
                    sim[i] = sim[0] + 0.5 * (sim[i] - sim[0])
                    vals[i] = f(sim[i])
                    evals += 1
    best = int(np.argmin(vals))
    return _clamp(sim[best]), vals[best], it, evals


def fit(samples: list[Sample], cond: Conditions, mass_kg: float, diameter_m: float,
        init: tuple[float, float, float, float],
        max_iter: int = 220) -> IdentResult:
    """执行反标定；init = (速度系数, 阻力系数, 仰角, Yaw)。

    仰角与速度系数对落点的影响高度相关，单点出发的 Nelder-Mead 容易沿脊线滑到边界。
    这里先按仰角做多起点粗搜（现场仰角通常落在 -6°~10°），再从最优起点精修，
    使结果不依赖 init 里的仰角猜测。
    """
    if len(samples) < 3:
        raise ValueError("样本不足：至少需要 3 发实测弹道，建议 6 发以上并覆盖两个力度")

    x0 = np.array(init, float)
    f = lambda p: _cost(p, samples, cond, mass_kg, diameter_m)   # noqa: E731
    before = _cost(x0, samples, cond, mass_kg, diameter_m)

    step = np.array([0.45, 0.10, 1.2, 0.25])
    starts = [float(x0[2])] + [-6.0, -3.0, 0.0, 3.0, 6.0, 10.0]
    f_coarse = lambda p: _cost(p, samples, cond, mass_kg, diameter_m, 0.012)   # noqa: E731
    best: np.ndarray | None = None
    cost_best = float("inf")
    evals = 0
    for p_deg in starts:                                  # 阶段一：粗搜（大步长）
        p0 = x0.copy()
        p0[2] = p_deg
        cand, c, _it, ev = _nelder_mead(f_coarse, p0, step, max_iter=40)
        evals += ev
        if c < cost_best:
            best, cost_best = cand, c
    assert best is not None
    best, cost_best, iters, ev = _nelder_mead(                # 阶段二：精修
        f, best, np.array([0.25, 0.06, 0.35, 0.12]), max_iter=max_iter)
    evals += ev

    pred_b = _predict(x0, samples, cond, mass_kg, diameter_m)
    pred_a = _predict(best, samples, cond, mass_kg, diameter_m)
    meas = np.array([[s.y_m, s.z_m] for s in samples])

    def per_sample(pred: np.ndarray) -> list[float]:
        d = np.hypot(pred[:, 0] - meas[:, 0], pred[:, 1] - meas[:, 1]) * 1000.0
        return [float(v) if not np.isnan(v) else float("nan") for v in d]

    return IdentResult(
        gain=float(best[0]), cd=float(best[1]),
        pitch_deg=float(best[2]), yaw_deg=float(best[3]),
        rmse_before_mm=before * 1000.0, rmse_after_mm=cost_best * 1000.0,
        iters=iters, evals=evals, samples=list(samples),
        resid_before_mm=per_sample(pred_b), resid_after_mm=per_sample(pred_a),
    )


def synthetic(truth: tuple[float, float, float, float] = (8.05, 0.62, 2.1, -0.06),
              cond: Conditions | None = None, mass_kg: float = 0.15,
              diam_m: float = 0.040, noise_mm: float = 1.5,
              seed: int = 27) -> list[Sample]:
    """按给定真值生成一组带噪声的实测样本，用于演示与自检。"""
    cond = cond or Conditions(height_m=0.85, wind_speed=0.0)
    gain, cd, pitch, yaw = truth
    spec = DartSpec(mass_kg=mass_kg, diameter_m=diam_m, drag_cd=cd, v0_gain=gain)
    rng = np.random.default_rng(seed)

    plan = [(16.0, t) for t in (24.0, 26.0, 28.0, 30.0, 32.0)] + \
           [(25.6, t) for t in (34.0, 38.0, 42.0)]
    out: list[Sample] = []
    for dist, tension in plan:
        arr = simulate_many(cond, spec, [Launch(tension, pitch, yaw)], dist, dt=0.002)
        y, z = arr[0]
        out.append(Sample(dist, tension,
                          float(y + rng.normal(0, noise_mm / 1000)),
                          float(z + rng.normal(0, noise_mm / 1000)),
                          tag="示例"))
    return out
