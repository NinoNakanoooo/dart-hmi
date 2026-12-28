"""弹道模型单测：正解物理合理性、批量/单条一致性、反解闭环、蒙特卡洛可复现。"""
from __future__ import annotations

import numpy as np
import pytest

from dart_hmi.core.ballistics import (
    Conditions,
    DartSpec,
    Launch,
    monte_carlo,
    simulate,
    simulate_many,
    solve_pitch,
    solve_tension,
    solve_yaw,
)


def spec() -> DartSpec:
    return DartSpec()


def test_muzzle_speed_follows_energy_model():
    s = DartSpec(v0_gain=8.4)
    assert s.muzzle_speed(25.0) == pytest.approx(42.0)
    assert s.muzzle_speed(0.0) == 0.0


def test_forward_trajectory_is_physically_sane():
    cond = Conditions(height_m=0.85)
    traj = simulate(cond, spec(), Launch(29.0, 2.5, 0.0), x_target=16.0)

    assert traj.ground[2] == pytest.approx(0.0, abs=1e-9)
    assert 0.2 < traj.flight_time < 1.5
    assert traj.apex_m > cond.height_m
    assert traj.speed[-1] < traj.speed[0]                 # 阻力让速度单调下降
    assert np.all(np.diff(traj.t) > 0)                    # 时间轴严格递增
    assert traj.target_hit is not None
    assert traj.target_hit[0] == pytest.approx(0.0, abs=1e-9)   # 无风无 yaw -> 横向 0
    assert 0.0 < traj.t_hit <= traj.flight_time


def test_no_target_hit_when_target_beyond_impact():
    traj = simulate(Conditions(), spec(), Launch(29.0, 2.5, 0.0), x_target=60.0)
    assert traj.target_hit is None


def test_batch_matches_single_trajectory():
    cond = Conditions(height_m=0.85, wind_speed=2.0, wind_dir_deg=90.0)
    launch = Launch(29.0, 2.5, -0.2)
    single = simulate(cond, spec(), launch, 16.0, dt=0.002)
    batch = simulate_many(cond, spec(), [launch], 16.0, dt=0.002)
    assert single.target_hit is not None
    assert batch[0, 0] == pytest.approx(single.target_hit[0], abs=1e-9)
    assert batch[0, 1] == pytest.approx(single.target_hit[1], abs=1e-9)


def test_batch_beyond_range_yields_nan():
    out = simulate_many(Conditions(), spec(), [Launch(12.0, 2.5, 0.0)], 60.0, dt=0.004)
    assert out.shape == (1, 2) and np.isnan(out[0, 0])


def test_solve_tension_closes_the_loop():
    cond = Conditions(height_m=0.85)
    target = (16.0, 0.0, 1.0)
    res = solve_tension(cond, spec(), 2.5, 0.0, target, tol=0.002)
    assert res is not None
    tension, resid = res
    assert 8.0 <= tension <= 60.0
    assert abs(resid) < 0.005

    traj = simulate(cond, spec(), Launch(tension, 2.5, 0.0), 16.0)
    assert traj.target_hit is not None
    assert traj.target_hit[1] == pytest.approx(1.0, abs=0.01)


def test_solve_pitch_closes_the_loop():
    cond = Conditions(height_m=0.85)
    target = (16.0, 0.0, 0.95)
    pitch = solve_pitch(cond, spec(), 29.0, 0.0, target, tol=0.002)
    assert pitch is not None
    traj = simulate(cond, spec(), Launch(29.0, pitch, 0.0), 16.0)
    assert traj.target_hit is not None
    assert traj.target_hit[1] == pytest.approx(0.95, abs=0.01)


def test_solve_yaw_cancels_crosswind():
    cond = Conditions(height_m=0.85, wind_speed=4.0, wind_dir_deg=90.0)
    launch = Launch(29.0, 2.5, 0.0)
    yaw = solve_yaw(cond, spec(), launch, (16.0, 0.0, 0.95))
    assert yaw is not None
    assert yaw < 0.0                      # 风从左吹向右，必须向左修正

    traj = simulate(cond, spec(), Launch(launch.tension_kg, launch.pitch_deg, yaw), 16.0)
    assert traj.target_hit is not None
    assert abs(traj.target_hit[0]) < 0.005


def test_monte_carlo_is_reproducible_and_bounded():
    kwargs = dict(
        cond=Conditions(height_m=0.85, wind_speed=1.5, wind_dir_deg=45.0),
        spec=spec(), launch=Launch(29.0, 2.5, 0.0),
        target=(16.0, 0.0, 0.9), target_size=(0.3, 0.3), n=120,
    )
    a = monte_carlo(**kwargs)
    b = monte_carlo(**kwargs)
    assert a.n > 80
    assert a.samples.shape[1] == 2
    assert a.hit_ratio == pytest.approx(b.hit_ratio)
    assert a.cep_mm == pytest.approx(b.cep_mm)
    assert 0.0 <= a.hit_ratio <= 1.0
    assert a.cep_mm < 200.0               # 1.5% 力度误差 @16m 不应离谱


def test_monte_carlo_wider_sigma_means_more_spread():
    cond = Conditions(height_m=0.85)
    kw = dict(cond=cond, spec=spec(), launch=Launch(29.0, 2.5, 0.0),
              target=(16.0, 0.0, 0.9), target_size=(0.3, 0.3), n=160)
    tight = monte_carlo(sigma_tension_pct=0.3, **kw)
    loose = monte_carlo(sigma_tension_pct=4.0, **kw)
    assert loose.cep_mm > tight.cep_mm
    assert loose.hit_ratio <= tight.hit_ratio
