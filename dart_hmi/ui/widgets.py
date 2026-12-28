"""通用控件：页面头、卡片、KPI、仪表条、指示灯、流程条、表格助手。"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from .theme import C


class PageHeader(QWidget):
    """统一页面头：标题 + 说明 + 右侧动作区，避免每页各写一套间距。"""

    def __init__(self, title: str, hint: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.title = QLabel(title)
        self.title.setObjectName("PageTitle")
        row.addWidget(self.title)
        row.addStretch(1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        row.addLayout(self.actions)
        lay.addLayout(row)

        self.hint = QLabel(hint)
        self.hint.setObjectName("PageHint")
        self.hint.setWordWrap(True)
        self.hint.setVisible(bool(hint))
        lay.addWidget(self.hint)

    def add_action(self, widget: QWidget) -> QWidget:
        self.actions.addWidget(widget)
        return widget


def make_table(headers: list[str], widths: list[int] | None = None,
               stretch_last: bool = False, parent: QWidget | None = None) -> QTableWidget:
    """统一的只读数据表：斑马纹、无行号、不可编辑。"""
    table = QTableWidget(0, len(headers), parent)
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().setVisible(False)
    table.setAlternatingRowColors(True)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    head = table.horizontalHeader()
    if widths:
        for i, w in enumerate(widths):
            head.setSectionResizeMode(i, QHeaderView.Fixed)
            table.setColumnWidth(i, w)
        head.setSectionResizeMode(len(widths), QHeaderView.Stretch)
    else:
        head.setSectionResizeMode(QHeaderView.Stretch)
    return table


class Card(QFrame):
    """带标题的卡片容器，内容放进 self.body 布局。"""

    def __init__(self, title: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 10, 14, 12)
        outer.setSpacing(8)
        self.title_label = QLabel(title.upper() if title else "")
        self.title_label.setObjectName("CardTitle")
        outer.addWidget(self.title_label)
        self.title_label.setVisible(bool(title))
        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(8)
        outer.addLayout(self.body, 1)

    def set_title(self, text: str) -> None:
        self.title_label.setText(text)
        self.title_label.setVisible(bool(text))


class Kpi(QFrame):
    """大数字指标块。"""

    def __init__(self, title: str, unit: str = "", color: str | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self._color = color or C["accent"]
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(2)
        self.t_title = QLabel(title)
        self.t_title.setObjectName("KpiTitle")
        row = QHBoxLayout()
        row.setSpacing(5)
        self.t_value = QLabel("--")
        self.t_value.setObjectName("KpiValue")
        self.t_value.setStyleSheet(f"color:{self._color};")
        self.t_unit = QLabel(unit)
        self.t_unit.setObjectName("KpiUnit")
        row.addWidget(self.t_value)
        row.addWidget(self.t_unit, 0, Qt.AlignBottom)
        row.addStretch(1)
        self.t_sub = QLabel("")
        self.t_sub.setObjectName("KpiSub")
        lay.addWidget(self.t_title)
        lay.addLayout(row)
        lay.addWidget(self.t_sub)

    def set(self, value: str, sub: str = "", color: str | None = None) -> None:
        self.t_value.setText(value)
        self.t_sub.setText(sub)
        if color:
            self.t_value.setStyleSheet(f"color:{color};")


class Led(QWidget):
    """圆形状态灯，可带呼吸感（仅静态绘制）。"""

    def __init__(self, color: str = C["ok"], size: int = 10, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = QColor(color)
        self._size = size
        self.setFixedSize(QSize(size + 6, size + 6))

    def set_color(self, color: str) -> None:
        self._color = QColor(color)
        self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self._size / 2
        cx, cy = self.width() / 2, self.height() / 2
        glow = QColor(self._color)
        glow.setAlpha(60)
        p.setBrush(glow)
        p.setPen(Qt.NoPen)
        p.drawEllipse(int(cx - r - 2), int(cy - r - 2), int(self._size + 4), int(self._size + 4))
        p.setBrush(self._color)
        p.drawEllipse(int(cx - r), int(cy - r), int(self._size), int(self._size))


class StatusPill(QLabel):
    def __init__(self, text: str = "--", color: str = C["text_dim"],
                 parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setAlignment(Qt.AlignCenter)
        self.set_state(text, color)

    def set_state(self, text: str, color: str) -> None:
        self.setText(text)
        self.setStyleSheet(
            f"background: rgba(255,255,255,0.04); color:{color};"
            f"border:1px solid {color}; border-radius:11px;"
            "padding:2px 12px; font-weight:600; font-size:12px;"
        )


class Meter(QWidget):
    """带标签的横向刻度条，超出阈值变红。"""

    def __init__(self, label: str, maximum: float, unit: str = "",
                 warn: float = 0.8, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.maximum = maximum
        self.warn = warn
        self.unit = unit
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        top = QHBoxLayout()
        top.setSpacing(4)
        self.t_name = QLabel(label)
        self.t_name.setObjectName("KpiSub")
        self.t_val = QLabel("--")
        self.t_val.setObjectName("KpiSub")
        self.t_val.setAlignment(Qt.AlignRight)
        top.addWidget(self.t_name)
        top.addStretch(1)
        top.addWidget(self.t_val)
        lay.addLayout(top)
        self.bar = QFrame()
        self.bar.setFixedHeight(6)
        self.bar.setStyleSheet("background:#0b131b; border-radius:3px;")
        self.fill = QFrame(self.bar)
        self.fill.setGeometry(0, 0, 0, 6)
        self.fill.setStyleSheet(f"background:{C['accent']}; border-radius:3px;")
        lay.addWidget(self.bar)

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        self._repaint_fill()

    def set_value(self, value: float) -> None:
        self._value = value
        self.t_val.setText(f"{value:.2f}{self.unit}")
        self._repaint_fill()

    def _repaint_fill(self) -> None:
        v = getattr(self, "_value", 0.0)
        ratio = max(0.0, min(1.0, v / self.maximum if self.maximum else 0.0))
        color = C["danger"] if ratio >= self.warn else (C["warn"] if ratio >= self.warn * 0.8 else C["accent"])
        self.fill.setStyleSheet(f"background:{color}; border-radius:3px;")
        self.fill.setGeometry(0, 0, int(self.bar.width() * ratio), 6)


class StepBar(QWidget):
    """发射时序流程指示：自检 -> 准备 -> 开闸 -> 发射 -> 关闸 -> 冷却。"""

    def __init__(self, steps: list[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.steps = steps
        self.active = -1
        self.setMinimumHeight(46)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_active(self, index: int) -> None:
        if index != self.active:
            self.active = index
            self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        n = len(self.steps)
        if n == 0:
            return
        w = self.width()
        seg = w / n
        f = QFont(self.font())
        f.setPointSizeF(8.5)
        for i, name in enumerate(self.steps):
            x = i * seg
            cx = x + seg / 2
            done = i < self.active
            cur = i == self.active
            color = QColor(C["accent"] if cur else (C["ok"] if done else "#33465a"))
            # 连线
            if i < n - 1:
                p.setPen(QPen(QColor(C["ok"] if i < self.active else "#27384a"), 2))
                p.drawLine(int(cx + 9), 14, int(x + seg + seg / 2 - 9), 14)
            p.setBrush(color if (cur or done) else QColor("#101a24"))
            p.setPen(QPen(color, 2))
            p.drawEllipse(int(cx - 8), 6, 16, 16)
            if done:
                p.setPen(QPen(QColor("#06121a"), 2))
                p.drawLine(int(cx - 3), 14, int(cx - 1), 17)
                p.drawLine(int(cx - 1), 17, int(cx + 4), 11)
            p.setPen(QPen(QColor("#e8f4ff" if cur else C["text_faint"])))
            p.setFont(f)
            p.drawText(int(x), 30, int(seg), 14, Qt.AlignHCenter, name)


class Divider(QFrame):
    def __init__(self, horizontal: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setStyleSheet(f"background:{C['border_soft']};")
        if horizontal:
            self.setFixedHeight(1)
        else:
            self.setFixedWidth(1)


class _DragValueMixin:
    """数值框的拖动调值行为：按住左右拖动连续调节，单击则进入键盘输入。

    以 8 px 为一档；Shift 加速 10×，Ctrl 减速到 0.1×，与三维软件的手感一致。
    """

    _PX_PER_STEP = 8.0

    def _init_drag(self) -> None:
        self.setToolTip("左右拖动调值 · 单击输入 · 滚轮微调")
        self.lineEdit().setCursor(Qt.SizeHorCursor)
        self.setAccelerated(True)
        self._drag_x: float | None = None
        self._drag_val = 0.0
        self._dragging = False

    def _in_edit(self, pos) -> bool:
        return self.lineEdit().geometry().contains(pos.toPoint())

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        if ev.button() == Qt.LeftButton and self._in_edit(ev.position()):
            self.setFocus(Qt.MouseFocusReason)
            self._drag_x = ev.position().x()
            self._drag_val = float(self.value())
            self._dragging = False
            ev.accept()
            return
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev) -> None:  # noqa: N802
        if self._drag_x is None:
            super().mouseMoveEvent(ev)
            return
        dx = ev.position().x() - self._drag_x
        if not self._dragging:
            if abs(dx) < 3.0:
                return
            self._dragging = True
            self.lineEdit().deselect()
        mult = 10.0 if ev.modifiers() & Qt.ShiftModifier else (
            0.1 if ev.modifiers() & Qt.ControlModifier else 1.0)
        step = self.singleStep() * mult
        self.setValue(self._drag_val + round(dx / self._PX_PER_STEP) * step)
        ev.accept()

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        if self._drag_x is not None:
            if not self._dragging:          # 没拖动 = 单击，按落点放光标，便于只改一位数字
                le = self.lineEdit()
                le.setCursorPosition(le.cursorPositionAt(le.mapFrom(self, ev.position().toPoint())))
            else:
                self.dragReleased.emit()    # 松手后一次性提交（避免拖动过程刷屏下发）
            self._drag_x = None
            self._dragging = False
            ev.accept()
            return
        super().mouseReleaseEvent(ev)


class DragSpinBox(_DragValueMixin, QDoubleSpinBox):
    """可拖动调值的浮点数值框。"""

    dragReleased = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._init_drag()


class DragSpinBoxInt(_DragValueMixin, QSpinBox):
    """可拖动调值的整数数值框。"""

    dragReleased = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._init_drag()

    def setValue(self, val: float) -> None:  # noqa: N802
        super().setValue(int(round(val)))


class SliderSpin(QWidget):
    """数值框 + 下方滑杆：滑杆往右拖数值变大，与输入框双向同步。

    对外接口与 QDoubleSpinBox 保持一致（value / setValue / setRange /
    setDecimals / setSingleStep / setSuffix / valueChanged），可直接替换。
    """

    valueChanged = Signal(float)

    def __init__(self, parent: QWidget | None = None, integer: bool = False) -> None:
        super().__init__(parent)
        self._int = integer
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.spin = DragSpinBoxInt() if integer else DragSpinBox()
        lay.addWidget(self.spin)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setFixedHeight(12)
        self.slider.setCursor(Qt.PointingHandCursor)
        self.slider.setFocusPolicy(Qt.NoFocus)
        self.slider.setToolTip("往右拖数值变大 · 与输入框同步")
        lay.addWidget(self.slider)
        self._guard = False
        self._step = 0.1
        self.spin.valueChanged.connect(self._on_spin)
        self.slider.valueChanged.connect(self._on_slider)
        self._rescale()

    # ---------------------------------------------------------- 兼容接口
    def setRange(self, lo: float, hi: float) -> None:  # noqa: N802
        self.spin.setRange(lo, hi)
        self._rescale()

    def setDecimals(self, dec: int) -> None:  # noqa: N802
        if hasattr(self.spin, "setDecimals"):
            self.spin.setDecimals(dec)
        self._rescale()

    def setSingleStep(self, step: float) -> None:  # noqa: N802
        self.spin.setSingleStep(step)
        self._rescale()

    def setSuffix(self, suffix: str) -> None:  # noqa: N802
        self.spin.setSuffix(suffix)

    def setValue(self, val: float) -> None:  # noqa: N802
        self.spin.setValue(val)

    def value(self) -> float:
        return self.spin.value()

    def setToolTip(self, text: str) -> None:  # noqa: N802
        super().setToolTip(text)
        self.spin.setToolTip(text)

    # ---------------------------------------------------------- 同步逻辑
    def _rescale(self) -> None:
        """按范围与步长重建滑杆刻度；跨度大时格数自适应。"""
        lo, hi = self.spin.minimum(), self.spin.maximum()
        raw = self.spin.singleStep() or 0.1
        n = max(1, min(2000, int(round((hi - lo) / raw))))
        self._step = (hi - lo) / n
        self._guard = True
        self.slider.setRange(0, n)
        self.slider.setPageStep(max(1, n // 10))
        self.slider.setValue(int(round((self.spin.value() - lo) / self._step)))
        self._guard = False

    def _on_spin(self, val: float) -> None:
        if not self._guard:
            self._guard = True
            self.slider.setValue(int(round((val - self.spin.minimum()) / self._step)))
            self._guard = False
        self.valueChanged.emit(val)

    def _on_slider(self, idx: int) -> None:
        if self._guard:
            return
        val = self.spin.minimum() + idx * self._step
        self._guard = True
        if self._int:
            self.spin.setValue(int(round(val)))
        else:
            self.spin.setValue(round(val, self.spin.decimals()))
        self._guard = False


class FieldRow(QWidget):
    """一行“标签 + 控件”。"""

    def __init__(self, label: str, widget: QWidget, label_width: int = 78,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.label = QLabel(label)
        self.label.setObjectName("KpiSub")
        self.label.setFixedWidth(label_width)
        lay.addWidget(self.label)
        lay.addWidget(widget, 1)


def kpi_grid(items: list[Kpi], columns: int = 4) -> QWidget:
    w = QWidget()
    g = QGridLayout(w)
    g.setContentsMargins(0, 0, 0, 0)
    g.setSpacing(12)
    for i, kpi in enumerate(items):
        g.addWidget(kpi, i // columns, i % columns)
    return w
