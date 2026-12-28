"""命令面板：Ctrl+K 唤起，模糊搜索页面与常用动作。

设计取向：面板只负责“找得到、按得快”。所有条目都对应一个已有能力，
不引入第二套状态机；条目由主窗口统一登记，避免每个页面各自维护一份菜单。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)


@dataclass
class Command:
    title: str
    run: Callable[[], None]
    subtitle: str = ""
    shortcut: str = ""
    keywords: str = ""

    def haystack(self) -> str:
        return f"{self.title} {self.subtitle} {self.keywords}".lower()


def match_score(query: str, text: str) -> int:
    """子序列模糊匹配打分：连续命中与词首命中加权，不匹配返回 -1。"""
    if not query:
        return 0
    qi = 0
    score = 0
    last = -2
    for i, ch in enumerate(text):
        if qi < len(query) and ch == query[qi]:
            score += 3 if i == last + 1 else 1
            if i == 0 or text[i - 1] in " /·-：:":
                score += 2
            last = i
            qi += 1
            if qi == len(query):
                return score
    return -1


class _Input(QLineEdit):
    """把上下键 / 回车 / Esc 转成信号，避免在面板里再写一层事件过滤器。"""

    move = Signal(int)
    accepted = Signal()
    dismissed = Signal()

    def keyPressEvent(self, ev) -> None:  # noqa: N802
        key = ev.key()
        if key in (Qt.Key_Down, Qt.Key_Up):
            self.move.emit(1 if key == Qt.Key_Down else -1)
            return
        if key in (Qt.Key_Return, Qt.Key_Enter):
            self.accepted.emit()
            return
        if key == Qt.Key_Escape:
            self.dismissed.emit()
            return
        super().keyPressEvent(ev)


class _Row(QWidget):
    def __init__(self, cmd: Command, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_TranslucentBackground)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 6, 12, 6)
        lay.setSpacing(10)

        text = QVBoxLayout()
        text.setSpacing(1)
        self.title = QLabel(cmd.title)
        self.title.setObjectName("PaletteTitle")
        text.addWidget(self.title)
        if cmd.subtitle:
            sub = QLabel(cmd.subtitle)
            sub.setObjectName("PaletteSub")
            text.addWidget(sub)
        lay.addLayout(text, 1)

        if cmd.shortcut:
            key = QLabel(cmd.shortcut)
            key.setObjectName("PaletteKey")
            lay.addWidget(key, 0, Qt.AlignVCenter)


class CommandPalette(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Palette")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        self.resize(660, 470)
        self.picked: Command | None = None
        self._commands: list[Command] = []
        self._shown: list[Command] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        panel = QFrame()
        panel.setObjectName("PalettePanel")
        outer.addWidget(panel)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(12, 12, 12, 8)
        lay.setSpacing(8)

        self.input = _Input()
        self.input.setObjectName("PaletteInput")
        self.input.setPlaceholderText("搜索页面或命令，例如「标定」「急停」「回放」")
        self.input.textChanged.connect(self._filter)
        self.input.move.connect(self._move)
        self.input.accepted.connect(self._accept)
        self.input.dismissed.connect(self.reject)
        lay.addWidget(self.input)

        self.list = QListWidget()
        self.list.setObjectName("PaletteList")
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.list.setSelectionMode(QListWidget.SingleSelection)
        self.list.itemClicked.connect(lambda _i: self._accept())
        lay.addWidget(self.list, 1)

        hint = QLabel("↑↓ 选择　·　Enter 执行　·　Esc 关闭")
        hint.setObjectName("PaletteHint")
        hint.setAlignment(Qt.AlignRight)
        lay.addWidget(hint)

    # ------------------------------------------------------------------ 数据
    def set_commands(self, commands: list[Command]) -> None:
        self._commands = list(commands)

    def open_panel(self) -> Command | None:
        self.picked = None
        self.input.clear()
        self._filter("")
        self._center()
        if self.exec() == QDialog.Accepted:
            return self.picked
        return None

    # ------------------------------------------------------------------ 过滤
    def _filter(self, text: str) -> None:
        query = text.strip().lower()
        scored: list[tuple[int, int, Command]] = []
        for i, cmd in enumerate(self._commands):
            score = match_score(query, cmd.haystack())
            if score >= 0:
                scored.append((-score, i, cmd))
        scored.sort()
        self._shown = [c for _s, _i, c in scored[:12]]

        self.list.clear()
        for cmd in self._shown:
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, 50))
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            self.list.addItem(item)
            self.list.setItemWidget(item, _Row(cmd))
        if self._shown:
            self.list.setCurrentRow(0)

    # ------------------------------------------------------------------ 交互
    def _move(self, delta: int) -> None:
        if not self._shown:
            return
        row = self.list.currentRow()
        row = (row + delta) % len(self._shown)
        self.list.setCurrentRow(row)

    def _accept(self) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self._shown):
            self.picked = self._shown[row]
            self.accept()

    def _center(self) -> None:
        parent = self.parentWidget()
        if parent is not None:
            geo = parent.window().geometry()
            self.move(geo.center() - self.rect().center())
