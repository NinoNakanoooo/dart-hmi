"""暗色主题与配色常量，支持多套强调色一键切换。"""
from __future__ import annotations

C = {
    "bg": "#0d1319",
    "bg_deep": "#080d12",
    "panel": "#141c26",
    "panel2": "#18222e",
    "card": "#101821",
    "border": "#22303f",
    "border_soft": "#1a2532",
    "text": "#d8e2ee",
    "text_dim": "#8a9bb0",
    "text_faint": "#5b6b7d",
    "accent": "#12b5cb",
    "accent2": "#4c9aff",
    "ok": "#22c55e",
    "warn": "#f5a623",
    "danger": "#e5484d",
    "purple": "#9b7bf5",
    "gold": "#d4b106",
}

# 主题强调色（机甲风五套），切换后 accent/accent2 全局生效
THEMES: dict[str, dict[str, str]] = {
    "科技青": {"accent": "#12b5cb", "accent2": "#4c9aff"},
    "电光蓝": {"accent": "#3f8cff", "accent2": "#12b5cb"},
    "幻影紫": {"accent": "#8a6cf0", "accent2": "#c084fc"},
    "赤焰橙": {"accent": "#ff7a2f", "accent2": "#f5a623"},
    "能量绿": {"accent": "#2fd473", "accent2": "#12b5cb"},
}
DEFAULT_THEME = "科技青"


def _mix(a: str, b: str, t: float) -> str:
    """把颜色 b 按比例 t 混入颜色 a（0=t 纯 a，1=纯 b）。"""
    ca = tuple(int(a[i:i + 2], 16) for i in (1, 3, 5))
    cb = tuple(int(b[i:i + 2], 16) for i in (1, 3, 5))
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(ca, cb))


def build_qss() -> str:
    """按当前 C 生成全局 QSS；强调色相关控件由 accent 自动推色。"""
    acc = C["accent"]
    bg = "#0d1319"
    checked_bg = _mix(acc, bg, 0.18)
    checked_text = _mix(acc, "#ffffff", 0.35)
    primary_bg = _mix(acc, bg, 0.45)
    primary_border = _mix(acc, bg, 0.75)
    primary_hover = _mix(acc, bg, 0.60)
    primary_text = _mix(acc, "#ffffff", 0.45)
    sel = _mix(acc, bg, 0.35)
    sel_soft = _mix(acc, bg, 0.25)
    sel_table = _mix(acc, bg, 0.22)
    return f"""
QWidget {{
    color: {C['text']};
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}}
QMainWindow, QWidget#Root {{ background: {C['bg']}; }}
QWidget#Sidebar {{ background: {C['bg_deep']}; border-right: 1px solid {C['border_soft']}; }}
QWidget#TopBar {{ background: {C['panel']}; border-bottom: 1px solid {C['border_soft']}; }}
QWidget#PageArea {{ background: {C['bg']}; }}

QFrame#Card {{
    background: {C['panel']};
    border: 1px solid {C['border_soft']};
    border-radius: 10px;
}}
QLabel#CardTitle {{
    color: {C['text_dim']};
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 1px;
}}
QLabel#PageTitle {{ font-size: 20px; font-weight: 700; color: #eaf2fb; }}
QLabel#PageHint {{ color: {C['text_faint']}; font-size: 12px; }}
QLabel#KpiValue {{ font-size: 26px; font-weight: 700; color: #f2f7fd; }}
QLabel#KpiUnit {{ color: {C['text_dim']}; font-size: 12px; }}
QLabel#KpiTitle {{ color: {C['text_dim']}; font-size: 12px; }}
QLabel#KpiSub {{ color: {C['text_faint']}; font-size: 11px; }}
QLabel#Mono {{ font-family: "Cascadia Mono", "Consolas", monospace; }}
QLabel#Brand {{
    color: {acc}; padding-left: 16px; letter-spacing: 2px;
    font-size: 13px; font-weight: 700;
}}
QLabel#TeamTag {{
    color: {C['accent2']}; font-size: 11px; padding-left: 16px; padding-bottom: 8px;
}}
QLabel#AccentText {{ color: {acc}; font-weight: 600; }}

QPushButton {{
    background: #1b2734;
    border: 1px solid #2a3b4e;
    border-radius: 6px;
    padding: 6px 14px;
    color: #cfdcea;
}}
QPushButton:hover {{ background: #23343f; border-color: #35506a; }}
QPushButton:pressed {{ background: #2c4457; }}
QPushButton:disabled {{ color: #56636f; background: #151d26; border-color: #1e2935; }}
QPushButton:checked {{ background: {checked_bg}; border-color: {acc}; color: {checked_text}; }}
QPushButton#Primary {{ background: {primary_bg}; border-color: {primary_border}; color: {primary_text}; font-weight: 600; }}
QPushButton#Primary:hover {{ background: {primary_hover}; }}
QPushButton#Danger {{ background: #6d1d22; border-color: #a02a31; color: #ffe2e3; }}
QPushButton#Danger:hover {{ background: #8c252b; }}
QPushButton#Estop {{
    background: #b3252b; border: 2px solid #ff6b70; border-radius: 8px;
    font-size: 15px; font-weight: 800; color: #fff; padding: 8px 22px;
}}
QPushButton#Estop:hover {{ background: #cf2b32; }}
QPushButton#Ghost {{ background: transparent; border: 1px solid {C['border']}; }}
QPushButton#Ghost:hover {{ background: #1b2734; }}
QPushButton#Nav {{ background: transparent; border: none; border-left: 3px solid transparent;
                   text-align: left; padding: 10px 14px; color: #8fa1b5; border-radius: 0; }}
QPushButton#Nav:hover {{ background: #101822; color: #d8e6f5; }}
QPushButton#Nav:checked {{ background: #131f2a; border-left: 3px solid {acc};
                           color: #eaf6ff; font-weight: 600; }}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: #0f1721;
    border: 1px solid #263647;
    border-radius: 5px;
    padding: 5px 8px;
    selection-background-color: {sel};
    min-height: 20px;
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {acc}; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox QAbstractItemView {{
    background: #131d28; border: 1px solid #263647;
    selection-background-color: {sel_soft}; outline: none;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {{ width: 14px; background: #1a2632; border: none; }}

QCheckBox {{ spacing: 7px; color: {C['text_dim']}; }}
QCheckBox::indicator {{
    width: 15px; height: 15px; border-radius: 4px;
    border: 1px solid #31465b; background: #0f1721;
}}
QCheckBox::indicator:checked {{ background: {acc}; border-color: {acc}; }}

QTableWidget, QTreeWidget, QListWidget {{
    background: #0f1721;
    alternate-background-color: #121c27;
    border: 1px solid {C['border_soft']};
    border-radius: 8px;
    gridline-color: #1b2733;
    selection-background-color: {sel_table};
    selection-color: #eaf7ff;
    outline: none;
}}
QHeaderView::section {{
    background: #16212d; color: #8fa2b7; border: none;
    border-bottom: 1px solid #22303f; padding: 6px 8px; font-weight: 600;
}}
QTableWidget::item {{ padding: 3px 6px; }}
QTableCornerButton::section {{ background: #16212d; border: none; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #2a3b4c; border-radius: 5px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: #3a5170; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #2a3b4c; border-radius: 5px; min-width: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QTabWidget::pane {{ border: 1px solid {C['border_soft']}; border-radius: 8px; background: {C['panel']}; }}
QTabBar::tab {{
    background: transparent; color: {C['text_dim']}; padding: 7px 16px;
    border-bottom: 2px solid transparent;
}}
QTabBar::tab:selected {{ color: #eaf7ff; border-bottom: 2px solid {acc}; }}
QTabBar::tab:hover {{ color: #d8e6f5; }}

QGroupBox {{
    border: 1px solid {C['border_soft']}; border-radius: 8px;
    margin-top: 12px; padding-top: 8px; color: {C['text_dim']};
}}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; }}

QSplitter::handle {{ background: {C['border_soft']}; }}
QStatusBar {{ background: {C['bg_deep']}; color: {C['text_faint']}; border-top: 1px solid {C['border_soft']}; }}
QStatusBar::item {{ border: none; }}
QToolTip {{
    background: #16212d; color: #d8e6f5; border: 1px solid #2c3f52;
    padding: 5px 8px; border-radius: 5px;
}}
QProgressBar {{
    background: #0c141c; border: 1px solid {C['border_soft']}; border-radius: 4px;
    text-align: center; color: {C['text']}; font-size: 11px; height: 14px;
}}
QProgressBar::chunk {{ background: {acc}; border-radius: 3px; }}
QTextEdit, QPlainTextEdit {{
    background: #0b1219; border: 1px solid {C['border_soft']};
    border-radius: 8px; padding: 6px; font-family: "Cascadia Mono", "Consolas", monospace;
}}

QSlider::groove:horizontal {{
    height: 4px; background: #1b2a36; border-radius: 2px;
}}
QSlider::sub-page:horizontal {{ background: {acc}; border-radius: 2px; }}
QSlider::handle:horizontal {{
    background: #dce7f2; width: 12px; height: 12px;
    margin: -5px 0; border-radius: 6px;
}}
QSlider::handle:horizontal:hover {{ background: #ffffff; }}

QScrollArea#PageScroll {{ background: {C['bg']}; border: none; }}
QScrollArea#PageScroll > QWidget > QWidget {{ background: {C['bg']}; }}

QDialog#Palette {{ background: transparent; }}
QFrame#PalettePanel {{
    background: #101821; border: 1px solid #2a3b4e; border-radius: 12px;
}}
QLineEdit#PaletteInput {{
    background: #0b1219; border: 1px solid #263647; border-radius: 8px;
    padding: 10px 12px; font-size: 15px;
}}
QLineEdit#PaletteInput:focus {{ border-color: {acc}; }}
QListWidget#PaletteList {{ background: transparent; border: none; }}
QListWidget#PaletteList::item {{ border-radius: 8px; margin: 2px 4px; }}
QListWidget#PaletteList::item:selected {{ background: #17323d; }}
QLabel#PaletteTitle {{ color: #eaf2fb; font-size: 13px; font-weight: 600; }}
QLabel#PaletteSub {{ color: {C['text_faint']}; font-size: 11px; }}
QLabel#PaletteHint {{ color: {C['text_faint']}; font-size: 11px; }}
QLabel#PaletteKey {{
    color: {C['text_dim']}; background: #16212d; border: 1px solid {C['border_soft']};
    border-radius: 4px; padding: 1px 7px; font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 11px;
}}
"""


def apply_theme(name: str) -> None:
    """切换强调色主题：更新 C、重建 QSS，UI 全局即时生效。"""
    global QSS
    if name not in THEMES:
        raise ValueError(f"未知主题 {name!r}，可选：{list(THEMES)}")
    C.update(THEMES[name])
    LEVEL_COLORS.update({
        0: C["text_faint"], 1: C["accent2"], 2: C["warn"], 3: C["danger"],
    })
    QSS = build_qss()


QSS = build_qss()


def state_color(state: int) -> str:
    from ..core import protocol as P
    return P.STATE_COLORS.get(state, C["text_dim"])


LEVEL_COLORS = {0: C["text_faint"], 1: C["accent2"], 2: C["warn"], 3: C["danger"]}
