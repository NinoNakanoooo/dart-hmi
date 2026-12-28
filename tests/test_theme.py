"""主题系统：多套强调色切换、QSS 重建与校验。"""
from __future__ import annotations

import pytest

from dart_hmi.ui import theme


def test_default_theme_accent():
    assert theme.C["accent"] == "#12b5cb"
    assert theme.DEFAULT_THEME == "科技青"


def test_apply_theme_rebuilds_qss_and_restores():
    theme.apply_theme("赤焰橙")
    assert theme.C["accent"] == "#ff7a2f"
    assert "#ff7a2f" in theme.QSS          # QSS 已按新强调色重建
    assert theme.LEVEL_COLORS[1] == theme.C["accent2"]
    theme.apply_theme(theme.DEFAULT_THEME)  # 还原，避免影响其他用例
    assert theme.C["accent"] == "#12b5cb"
    assert "#12b5cb" in theme.QSS


def test_unknown_theme_raises():
    with pytest.raises(ValueError):
        theme.apply_theme("不存在的主题")


def test_all_themes_valid_palette():
    for name, pal in theme.THEMES.items():
        assert name
        for value in pal.values():
            assert value.startswith("#") and len(value) == 7
