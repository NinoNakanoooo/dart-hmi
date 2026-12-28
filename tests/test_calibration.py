"""标定拟合单测：线性/二次最小二乘、R²/RMSE、异常点过滤、持久化。"""
from __future__ import annotations

import math

import pytest

from dart_hmi.core.calibration import CalibPoint, CalibStore, fit, suggest_tension


def pts(pairs: list[tuple[float, float]]) -> list[CalibPoint]:
    return [CalibPoint(d, t, 0.0, 0.0) for d, t in pairs]


def test_linear_fit_recovers_coefficients():
    res = fit(pts([(10.0, 20.0), (16.0, 28.0), (22.0, 36.0)]), order=1)
    assert res is not None
    assert res.order == 1
    assert res.k == pytest.approx(1.3333333, abs=1e-6)
    assert res.b == pytest.approx(6.6666667, abs=1e-6)
    assert res.quad == 0.0
    assert res.r2 == pytest.approx(1.0, abs=1e-12)
    assert res.rmse == pytest.approx(0.0, abs=1e-9)
    assert res.n == 3 and len(res.residuals) == 3
    assert res.predict(16.0) == pytest.approx(28.0, abs=1e-6)


def test_quadratic_fit_maps_to_mcu_fields():
    """下位机只认 T = quad·d² + k·d + b，二次拟合必须把三个系数摆对位置。"""
    truth = (0.004, 1.24, 8.2)
    pairs = [(d, truth[0] * d * d + truth[1] * d + truth[2]) for d in (8.0, 12.0, 16.0, 20.0, 25.6)]
    res = fit(pts(pairs), order=2)
    assert res is not None
    assert res.quad == pytest.approx(truth[0], abs=1e-12)
    assert res.k == pytest.approx(truth[1], abs=1e-9)
    assert res.b == pytest.approx(truth[2], abs=1e-9)
    assert "d²" in res.describe()


def test_fit_reports_quality_on_noisy_data():
    pairs = [(10.0, 20.0), (12.0, 24.5), (14.0, 27.0), (16.0, 31.5), (18.0, 33.0)]
    res = fit(pts(pairs), order=1)
    assert res is not None
    assert 0.9 < res.r2 < 1.0
    assert res.rmse > 0.1
    # 残差和应为 0（最小二乘的正规方程性质）
    assert abs(sum(res.residuals)) < 1e-9
    assert math.isfinite(res.predict(30.0))


def test_fit_requires_enough_points():
    assert fit(pts([(10.0, 20.0), (16.0, 28.0)]), order=2) is None
    assert fit([], order=1) is None


def test_fit_filters_invalid_points():
    raw = pts([(10.0, 20.0), (16.0, 28.0), (22.0, 36.0)])
    raw.append(CalibPoint(0.0, 30.0, 0, 0))        # 距离非法
    raw.append(CalibPoint(18.0, 0.0, 0, 0))        # 拉力非法
    res = fit(raw, order=1)
    assert res is not None and res.n == 3


def test_suggest_tension_uses_fit():
    data = pts([(10.0, 20.0), (16.0, 28.0), (22.0, 36.0)])
    assert suggest_tension(data, 19.0) == pytest.approx(32.0, abs=1e-6)
    assert suggest_tension([], 16.0) is None


def test_store_persists_points(tmp_path):
    path = tmp_path / "calib.json"
    store = CalibStore(path)
    store.add(CalibPoint(16.0, 28.5, 3.0, -4.0, "首点"))
    store.add(CalibPoint(25.6, 41.0, -2.0, 5.0, "远点"))
    assert path.exists()

    reloaded = CalibStore(path)
    assert len(reloaded.points) == 2
    assert reloaded.points[0].note == "首点"
    assert reloaded.points[1].radius_mm == pytest.approx(math.hypot(-2.0, 5.0))

    reloaded.remove(0)
    assert [p.distance_m for p in CalibStore(path).points] == [25.6]

    reloaded.clear()
    assert CalibStore(path).points == []


def test_store_survives_broken_file(tmp_path):
    path = tmp_path / "calib.json"
    path.write_text("{not json", encoding="utf-8")
    assert CalibStore(path).points == []
