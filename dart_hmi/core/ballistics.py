"""三维弹道模型：环境（高度/风/气温/气压）+ 镖参数 -> 轨迹 / 落点 / 所需拉力。

坐标约定（右手系，单位 m）：
    x  沿射击方向（指向目标为正）
    y  横向，向右为正
    z  高度，向上为正
    发射口位于 (0, 0, height)

模型：
    * 出膛速度按弓片储能经验式 v0 = v0_gain * sqrt(T / 1kg)，T 为拉力
    * 空气阻力 F = -0.5 * rho * Cd * A * |v_rel| * v_rel，v_rel = v - wind
    * 重力 g = 9.80665 m/s²
    * RK4 定步长积分；批量积分用 numpy 向量化，一次算 N 条弹道
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

G = 9.80665
R_AIR = 287.05


@dataclass
class DartSpec:
    """镖体与发射机构的气动/质量参数。"""

    mass_kg: float = 0.15
    diameter_m: float = 0.040
    drag_cd: float = 0.55
    v0_gain: float = 8.40          # v0 = gain * sqrt(T)

    @property
    def area(self) -> float:
        return float(np.pi * (self.diameter_m / 2.0) ** 2)

    def muzzle_speed(self, tension_kg: float) -> float:
        return float(self.v0_gain * np.sqrt(max(0.0, tension_kg)))


@dataclass
class Conditions:
    """比赛现场环境。"""

    height_m: float = 0.85
    wind_speed: float = 0.0        # m/s
    wind_dir_deg: float = 0.0      # 0=顺风(+x)，90=从左吹向右(+y)
    temp_c: float = 25.0
    pressure_kpa: float = 101.3

    @property
    def density(self) -> float:
        return float(self.pressure_kpa * 1000.0 / (R_AIR * (self.temp_c + 273.15)))

    @property
    def wind_vec(self) -> np.ndarray:
        a = np.radians(self.wind_dir_deg)
        return np.array([np.cos(a), np.sin(a), 0.0]) * self.wind_speed


@dataclass
class Launch:
    tension_kg: float = 29.0
    pitch_deg: float = 2.5
    yaw_deg: float = 0.0


@dataclass
class Trajectory:
    t: np.ndarray
    pos: np.ndarray               # (N, 3)
    speed: np.ndarray
    ground: np.ndarray            # 地面落点
    flight_time: float
    apex_m: float
    impact_speed: float
    target_hit: tuple[float, float] | None = None   # 靶面处 (y, z)
    cross_angle_deg: float = 0.0
    t_hit: float = 0.0              # 到达靶面的时间

    def at_time(self, t: float) -> tuple[np.ndarray, np.ndarray]:
        idx = int(np.clip(np.searchsorted(self.t, t), 0, len(self.t) - 1))
        return self.pos[idx], self.t[idx]


def _accel(vel: np.ndarray, wind: np.ndarray, k: float) -> np.ndarray:
    vrel = vel - wind
    speed = np.linalg.norm(vrel, axis=-1, keepdims=True)
    acc = -k * speed * vrel
    acc[..., 2] -= G
    return acc


def _rk4_step(pos: np.ndarray, vel: np.ndarray, wind: np.ndarray, k: float, dt: float):
    a1 = _accel(vel, wind, k)
    v2 = vel + 0.5 * dt * a1
    p2 = pos + 0.5 * dt * vel
    a2 = _accel(v2, wind, k)
    v3 = vel + 0.5 * dt * a2
    p3 = pos + 0.5 * dt * v2
    a3 = _accel(v3, wind, k)
    v4 = vel + dt * a3
    p4 = pos + dt * v3
    a4 = _accel(v4, wind, k)
    pos_new = pos + dt / 6.0 * (vel + 2 * v2 + 2 * v3 + v4)
    vel_new = vel + dt / 6.0 * (a1 + 2 * a2 + 2 * a3 + a4)
    return pos_new, vel_new


def simulate(cond: Conditions, spec: DartSpec, launch: Launch,
             x_target: float | None = None, dt: float = 0.001,
             max_t: float = 3.0) -> Trajectory:
    """单条弹道积分，同时给出靶面交点与地面落点。"""
    v0 = spec.muzzle_speed(launch.tension_kg)
    th = np.radians(launch.pitch_deg)
    ps = np.radians(launch.yaw_deg)
    vel = np.array([v0 * np.cos(th) * np.cos(ps), v0 * np.cos(th) * np.sin(ps), v0 * np.sin(th)])
    pos = np.array([0.0, 0.0, cond.height_m])
    k = 0.5 * cond.density * spec.drag_cd * spec.area / spec.mass_kg
    wind = cond.wind_vec

    ts = [0.0]
    ps_list = [pos.copy()]
    sp_list = [float(np.linalg.norm(vel))]
    hit = None
    hit_angle = 0.0
    t_hit = 0.0

    steps = int(max_t / dt)
    for i in range(steps):
        prev_pos = pos.copy()
        prev_vel = vel.copy()
        pos, vel = _rk4_step(pos, vel, wind, k, dt)
        ts.append((i + 1) * dt)
        ps_list.append(pos.copy())
        sp_list.append(float(np.linalg.norm(vel)))

        # 靶面交点（线性插值）
        if x_target and hit is None and prev_pos[0] < x_target <= pos[0]:
            f = (x_target - prev_pos[0]) / max(1e-9, pos[0] - prev_pos[0])
            y = prev_pos[1] + f * (pos[1] - prev_pos[1])
            z = prev_pos[2] + f * (pos[2] - prev_pos[2])
            hit = (float(y), float(z))
            vh = prev_vel + f * (vel - prev_vel)
            hit_angle = float(np.degrees(np.arctan2(-vh[2], np.hypot(vh[0], vh[1]))))
            t_hit = (i + f) * dt

        if pos[2] <= 0.0:
            f = prev_pos[2] / max(1e-9, prev_pos[2] - pos[2])
            ground = prev_pos + f * (pos - prev_pos)
            ground[2] = 0.0
            break
    else:
        ground = pos.copy()

    pos_arr = np.asarray(ps_list)
    return Trajectory(
        t=np.asarray(ts),
        pos=pos_arr,
        speed=np.asarray(sp_list),
        ground=ground,
        flight_time=float(ts[-1]),
        apex_m=float(pos_arr[:, 2].max()),
        impact_speed=float(sp_list[-1]),
        target_hit=hit,
        cross_angle_deg=hit_angle,
        t_hit=t_hit,
    )


def simulate_many(cond: Conditions, spec: DartSpec, launches: list[Launch],
                  x_target: float, dt: float = 0.002, max_t: float = 3.0) -> np.ndarray:
    """批量积分，返回每条弹道在靶面处的 (y, z)，未到达靶面的为 nan。"""
    n = len(launches)
    if n == 0:
        return np.empty((0, 2))
    v0 = np.array([spec.muzzle_speed(l.tension_kg) for l in launches])
    th = np.radians([l.pitch_deg for l in launches])
    ps = np.radians([l.yaw_deg for l in launches])
    vel = np.stack([v0 * np.cos(th) * np.cos(ps),
                    v0 * np.cos(th) * np.sin(ps),
                    v0 * np.sin(th)], axis=1)
    pos = np.zeros((n, 3))
    pos[:, 2] = cond.height_m
    k = 0.5 * cond.density * spec.drag_cd * spec.area / spec.mass_kg
    wind = cond.wind_vec

    out = np.full((n, 2), np.nan)
    done = np.zeros(n, dtype=bool)
    steps = int(max_t / dt)
    for _ in range(steps):
        prev_pos = pos.copy()
        pos, vel = _rk4_step(pos, vel, wind, k, dt)
        crossed = (~done) & (prev_pos[:, 0] < x_target) & (pos[:, 0] >= x_target)
        if crossed.any():
            f = (x_target - prev_pos[crossed, 0]) / np.maximum(1e-9, pos[crossed, 0] - prev_pos[crossed, 0])
            out[crossed, 0] = prev_pos[crossed, 1] + f * (pos[crossed, 1] - prev_pos[crossed, 1])
            out[crossed, 1] = prev_pos[crossed, 2] + f * (pos[crossed, 2] - prev_pos[crossed, 2])
            done[crossed] = True
        fell = (~done) & (pos[:, 2] <= 0.0)
        done |= fell
        if done.all():
            break
    return out


# --------------------------------------------------------------------- 反解
def _bracket(f, lo: float, hi: float, n: int = 28):
    """在 [lo, hi] 上扫描出变号区间；打不到靶面（nan）按极低值处理。"""
    xs = np.linspace(lo, hi, n)
    prev_x = prev_v = None
    for x in xs:
        v = f(float(x))
        if v is None or np.isnan(v):
            v = -1e9
        if prev_v is not None and prev_v * v <= 0:
            return prev_x, x
        prev_x, prev_v = x, v
    return None


def _bisect(f, lo: float, hi: float, tol: float, iters: int = 46) -> tuple[float, float] | None:
    m_lo = f(lo)
    if m_lo is None or np.isnan(m_lo):
        m_lo = -1e9
    for _ in range(iters):
        mid = 0.5 * (lo + hi)
        m = f(mid)
        if m is None or np.isnan(m):
            m = -1e9
        if abs(m) < tol or (hi - lo) < 1e-4:
            return mid, m
        if (m > 0) == (m_lo > 0):
            lo, m_lo = mid, m
        else:
            hi = mid
    return 0.5 * (lo + hi), m


def solve_tension(cond: Conditions, spec: DartSpec, pitch_deg: float, yaw_deg: float,
                  target: tuple[float, float, float],
                  t_min: float = 8.0, t_max: float = 60.0,
                  tol: float = 0.005) -> tuple[float, float] | None:
    """给定仰角，二分求解命中目标高度所需的拉力；返回 (拉力, 高度残差米)。"""
    x_t, _y_t, z_t = target

    def miss(t: float) -> float:
        tr = simulate(cond, spec, Launch(t, pitch_deg, yaw_deg), x_t, dt=0.002)
        return np.nan if tr.target_hit is None else tr.target_hit[1] - z_t

    br = _bracket(miss, t_min, t_max)
    if not br:
        return None
    lo, hi = br
    # 二分前先把无解端替换为相邻可解点
    if np.isnan(miss(lo)):
        lo = hi - (t_max - t_min) / 27.0
    if np.isnan(miss(hi)):
        hi = lo + (t_max - t_min) / 27.0
    return _bisect(miss, lo, hi, tol)


def solve_pitch(cond: Conditions, spec: DartSpec, tension_kg: float, yaw_deg: float,
                target: tuple[float, float, float],
                p_min: float = -6.0, p_max: float = 20.0,
                tol: float = 0.005) -> float | None:
    """给定拉力，二分求解命中所需的仰角（度）。"""
    x_t, _y_t, z_t = target

    def miss(p: float) -> float:
        tr = simulate(cond, spec, Launch(tension_kg, p, yaw_deg), x_t, dt=0.002)
        return np.nan if tr.target_hit is None else tr.target_hit[1] - z_t

    br = _bracket(miss, p_min, p_max)
    if not br:
        return None
    res = _bisect(miss, br[0], br[1], tol)
    return None if res is None else res[0]


def solve_yaw(cond: Conditions, spec: DartSpec, launch: Launch,
              target: tuple[float, float, float],
              y_min: float = -8.0, y_max: float = 8.0) -> float | None:
    """给定拉力与仰角，求解抵消风偏所需的 Yaw 偏置（度）。"""
    x_t, y_t, _z = target

    def miss(yaw: float) -> float:
        tr = simulate(cond, spec, Launch(launch.tension_kg, launch.pitch_deg, yaw), x_t, dt=0.002)
        return np.nan if tr.target_hit is None else tr.target_hit[0] - y_t

    lo, hi = y_min, y_max
    m_lo, m_hi = miss(lo), miss(hi)
    if np.isnan(m_lo) or np.isnan(m_hi) or m_lo > 0 or m_hi < 0:
        return None
    for _ in range(50):
        mid = 0.5 * (lo + hi)
        m = miss(mid)
        if np.isnan(m):
            return None
        if abs(m) < 0.002 or (hi - lo) < 1e-4:
            return mid
        if m > 0:
            hi = mid
        else:
            lo = mid
    return 0.5 * (lo + hi)


# ------------------------------------------------------------------ 蒙特卡洛
@dataclass
class SpreadResult:
    samples: np.ndarray            # (N, 2) 靶面 (y, z)
    hit_ratio: float
    cep_mm: float                  # 50% 圆概率误差
    sigma_y_mm: float
    sigma_z_mm: float
    mean_y_mm: float
    mean_z_mm: float
    n: int = 0


def monte_carlo(cond: Conditions, spec: DartSpec, launch: Launch,
                target: tuple[float, float, float], target_size: tuple[float, float],
                sigma_tension_pct: float = 1.5, sigma_wind: float = 0.6,
                sigma_yaw_deg: float = 0.02, n: int = 400,
                seed: int | None = 20270101) -> SpreadResult:
    """按拉力/风/偏航误差抽样，估算散布与命中率（走批量向量化积分）。"""
    rng = np.random.default_rng(seed)
    launches = []
    for _ in range(n):
        t = launch.tension_kg * (1.0 + rng.normal(0.0, sigma_tension_pct / 100.0))
        yaw = launch.yaw_deg + rng.normal(0.0, sigma_yaw_deg)
        launches.append(Launch(max(1.0, t), launch.pitch_deg, yaw))

    wind = cond.wind_vec
    wind_noise = rng.normal(0.0, sigma_wind, size=(n, 3))
    wind_noise[:, 2] = 0.0
    samples = simulate_many(cond, spec, launches, target[0])
    # 风速扰动按飞行时间线性投影到横向与高度
    flight_t = target[0] / max(20.0, spec.muzzle_speed(launch.tension_kg))
    samples[:, 0] += wind_noise[:, 1] * flight_t * 0.5
    samples[:, 1] += rng.normal(0.0, 0.002, size=len(samples))
    samples += rng.normal(0.0, 0.0015, size=samples.shape)   # 机构/气流综合扰动
    del wind

    valid = samples[~np.isnan(samples).any(axis=1)]
    if len(valid) == 0:
        return SpreadResult(samples, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0)
    wy, wz = target_size
    hit = (np.abs(valid[:, 0] - target[1]) <= wy / 2) & (np.abs(valid[:, 1] - target[2]) <= wz / 2)
    r = np.hypot(valid[:, 0] - target[1], valid[:, 1] - target[2])
    return SpreadResult(
        samples=valid,
        hit_ratio=float(hit.mean()),
        cep_mm=float(np.percentile(r, 50) * 1000),
        sigma_y_mm=float(np.std(valid[:, 0]) * 1000),
        sigma_z_mm=float(np.std(valid[:, 1]) * 1000),
        mean_y_mm=float((valid[:, 0].mean() - target[1]) * 1000),
        mean_z_mm=float((valid[:, 1].mean() - target[2]) * 1000),
        n=len(valid),
    )
