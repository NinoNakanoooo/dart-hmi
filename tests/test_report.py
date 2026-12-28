"""报告单测：分组统计口径、质量评分单调性、HTML 结构与转义。"""
from __future__ import annotations

import re

import pytest

from dart_hmi.core.calibration import CalibPoint, fit
from dart_hmi.core.report import (
    calibration_report_html,
    group_stats,
    quality_of,
    write_calibration_report,
)


def make_points() -> list[CalibPoint]:
    return [
        CalibPoint(16.0, 28.0, 10.0, -8.0, "左上一发"),
        CalibPoint(16.0, 28.5, 14.0, -6.0, ""),
        CalibPoint(20.0, 33.0, -5.0, 4.0, ""),
        CalibPoint(25.6, 41.0, 20.0, -15.0, "远距离"),
    ]


def test_group_stats_aggregate_by_distance():
    points = make_points()
    groups = group_stats(points, threshold_mm=60.0)
    assert [g.distance_m for g in groups] == [16.0, 20.0, 25.6]
    g16 = groups[0]
    assert g16.n == 2
    assert g16.mean_x_mm == pytest.approx(12.0)
    assert g16.mean_y_mm == pytest.approx(-7.0)
    assert g16.tension_mean == pytest.approx(28.25)
    # 组内散布：两点绕质心的 RMS
    assert g16.sigma_mm == pytest.approx((2 ** 2 + 1 ** 2) ** 0.5, rel=1e-6)
    assert g16.all_within             # 半径 ~12.8 / 15.2 mm，均在 60 mm 阈值内


def test_group_stats_respects_threshold():
    groups = group_stats([CalibPoint(16.0, 28.0, 40.0, 30.0)], threshold_mm=20.0)
    assert groups[0].all_within is False
    groups = group_stats([CalibPoint(16.0, 28.0, 4.0, 3.0)], threshold_mm=20.0)
    assert groups[0].all_within is True


def test_group_stats_ignores_invalid_points():
    assert group_stats([CalibPoint(0.0, 10.0, 0, 0), CalibPoint(16.0, 0.0, 0, 0)], 60.0) == []


def test_quality_score_is_monotonic():
    points = make_points()
    good = fit(points, order=1)
    assert good is not None
    q_good = quality_of(good, points, threshold_mm=60.0)
    q_none = quality_of(None, points, 60.0)
    assert q_good.score > q_none.score
    assert q_good.grade in ("A", "B", "C", "D")
    assert 0 <= q_good.score <= 100
    assert q_good.coverage == pytest.approx(1.0)


def test_quality_drops_when_points_overshoot():
    fit_res = fit(make_points(), order=1)
    q = quality_of(fit_res, [CalibPoint(16.0, 28.0, 200.0, 0.0, "脱靶")], threshold_mm=60.0)
    assert q.coverage == 0.0
    assert q.score < 100


def test_report_html_contains_key_sections():
    points = make_points()
    res = fit(points, order=1)
    html_text = calibration_report_html(points, res, threshold_mm=60.0,
                                        robot="DART-01", operator="测试员")
    assert html_text.startswith("<!DOCTYPE html>")
    assert "飞镖标定" in html_text and "报告" in html_text
    assert res.describe() in html_text
    assert "R²" in html_text and "RMSE" in html_text
    assert "分组统计" in html_text and "结论与建议" in html_text
    assert "DART-01" in html_text and "测试员" in html_text
    assert html_text.count("<svg") == 2
    assert "<script" not in html_text.lower()      # 无脚本，可安全分享


def test_report_escapes_user_text():
    p = CalibPoint(16.0, 28.0, 1.0, 1.0, '<img src=x onerror="alert(1)">')
    html_text = calibration_report_html([p], fit([p], 1), note="<b>备注</b>")
    assert "<img src=x" not in html_text
    assert "&lt;img src=x" in html_text
    assert "<b>备注</b>" not in html_text


def test_report_without_fit_is_still_valid():
    html_text = calibration_report_html([], None)
    assert "未拟合" in html_text
    assert "无有效标定点" in html_text
    assert html_text.count("<svg") == 2


def test_write_report_to_disk(tmp_path):
    points = make_points()
    out = write_calibration_report(tmp_path / "r" / "report.html", points, fit(points, 1))
    assert out.exists()
    text = out.read_text(encoding="utf-8")
    assert "飞镖标定" in text
    # 不应残留未格式化的占位符
    assert not re.search(r"\{[a-z_]+\}", text)
