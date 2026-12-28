"""View3D 几何语义回归：水平靶面折算、命中判据、散布缓存与相机缓存。"""
from __future__ import annotations

import os
import sys

if sys.platform == "win32":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
else:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest

from dart_hmi.core.ballistics import (
    Conditions,
    DartSpec,
    Launch,
    Trajectory,
    monte_carlo,
    simulate,
)
from dart_hmi.ui.pages.ballistic import View3D


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _view(app, *, yaw: float = 0.0) -> tuple[View3D, Trajectory]:
    cond = Conditions(0.85, 2.5, 90)
    tr = simulate(cond, DartSpec(), Launch(3.57, 20.0, yaw), 16)
    v = View3D()
    v.resize(800, 500)
    v.set_trajectory(tr, None, cond, (16, 0, 0.85, 0.3, 0.3))
    return v, tr


def test_plate_point_extends_by_descent_slope(app):
    """高度差按落角斜率折成纵向距离：高于靶面 → 落点越过靶心。"""
    v, tr = _view(app, yaw=-0.22)
    assert tr.target_hit is not None
    _y, z = tr.target_hit
    px_hi, _, _ = v.plate_point(_y, z + 0.02)
    px_lo, _, _ = v.plate_point(_y, z - 0.02)
    assert px_hi > 16.0 > px_lo          # 下降段：高→远、低→近
    gx, gy, gz = v.ground_point(_y, z + 0.02)
    assert gz == 0.0
    assert gx > 16.0


def test_nominal_hit_classification_and_truncation(app):
    """命中停在靶面（截断）；脱靶继续到地面（全轨迹）。"""
    v_hit, _ = _view(app, yaw=-0.22)
    assert v_hit._hit_ok is True
    assert v_hit._end_idx < len(v_hit.traj.pos) - 1
    v_miss, _ = _view(app, yaw=2.2)
    assert v_miss._hit_ok is False
    assert v_miss._end_idx == len(v_miss.traj.pos) - 1
    assert v_miss._end_time() == v_miss.traj.flight_time


def test_mapped_spread_cached_and_finite(app):
    """散布样本折算到靶面，结果缓存且与椭圆同源。"""
    cond = Conditions(0.85, 2.5, 90)
    mc = monte_carlo(cond, DartSpec(), Launch(3.57, 20.0, -0.22),
                     (16, 0, 0.85), (0.30, 0.30),
                     sigma_tension_pct=1.0, sigma_wind=0.2, n=150)
    v, _ = _view(app, yaw=-0.22)
    v.set_spread(mc)
    mapped = v.mapped_spread()
    assert mapped is not None and len(mapped) >= 100
    assert np.isfinite(mapped).all()
    assert v.mapped_spread() is mapped          # 二次调用命中缓存
    assert v._spread_geom is not None
    assert "rings" in v._spread_geom and "center" in v._spread_geom


def test_camera_basis_cached_until_change(app):
    """相机参数不变时基向量复用；参数变化后重算。"""
    v, _ = _view(app)
    b1 = v._cam_basis()
    assert v._cam_basis() is b1                 # 同一对象 = 缓存命中
    v.cam_yaw += 5.0
    assert v._cam_basis() is not b1
    b2 = v._cam_basis()
    assert v._cam_basis() is b2
