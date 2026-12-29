"""反标定单测：合成真值 -> Nelder-Mead 收敛 -> 残差显著下降。"""
from __future__ import annotations

import pytest

from dart_hmi.core.ballistics import Conditions
from dart_hmi.core.identify import fit, synthetic

TRUTH = (8.05, 0.62, 2.1, -0.06)


def test_identify_recovers_synthetic_truth():
    cond = Conditions(height_m=0.85)
    samples = synthetic(truth=TRUTH, cond=cond)
    assert len(samples) == 8

    res = fit(samples, cond, mass_kg=0.15, diameter_m=0.040,
              init=(8.4, 0.55, 2.5, 0.0), max_iter=160)

    assert res.improved
    assert res.rmse_before_mm > 20.0          # 初值与真值差距明显
    assert res.rmse_after_mm < 8.0           # 收敛后应接近噪声下限（1.5 mm/轴）
    assert res.gain == pytest.approx(TRUTH[0], abs=0.35)
    assert res.cd == pytest.approx(TRUTH[1], abs=0.15)
    assert res.pitch_deg == pytest.approx(TRUTH[2], abs=0.6)
    assert len(res.resid_after_mm) == len(samples)
    assert res.evals >= len(samples)


def test_identify_recovers_from_far_pitch_guess():
    """现场操作员常把当前仰角（如 20°）当初始值，结果不应依赖这个猜测。"""
    cond = Conditions(height_m=0.85)
    samples = synthetic(truth=TRUTH, cond=cond)

    res = fit(samples, cond, mass_kg=0.15, diameter_m=0.040,
              init=(8.4, 0.55, 20.0, -0.22), max_iter=120)

    assert res.rmse_after_mm < 8.0
    assert res.gain == pytest.approx(TRUTH[0], abs=0.35)
    assert res.pitch_deg == pytest.approx(TRUTH[2], abs=0.6)


def test_identify_rejects_too_few_samples():
    cond = Conditions()
    with pytest.raises(ValueError):
        fit(synthetic()[:2], cond, 0.15, 0.040, (8.4, 0.55, 2.5, 0.0))


def test_synthetic_is_deterministic():
    a = synthetic(seed=7)
    b = synthetic(seed=7)
    assert [(s.distance_m, s.tension_kg, s.y_m, s.z_m) for s in a] == \
           [(s.distance_m, s.tension_kg, s.y_m, s.z_m) for s in b]
