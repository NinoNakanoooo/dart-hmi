"""参数调校：在线读写、差异标记、批量下发、导入导出。"""
from __future__ import annotations

import json
import time
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...core.controller import Controller
from ...core.model import EventRecord
from ...core.params import GROUPS, PARAM_BY_ID, PARAMS, by_group
from ..theme import C
from ..widgets import DragSpinBox


class ParamPage(QWidget):
    COL_NAME, COL_VAL, COL_UNIT, COL_RANGE, COL_DESC, COL_STATE = range(6)

    def __init__(self, ctl: Controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctl = ctl
        self._spins: dict[int, DragSpinBox] = {}
        self._items: dict[int, QTreeWidgetItem] = {}
        self._updating = False
        self._build()
        ctl.param_value.connect(self._on_param_value)
        ctl.params_loaded.connect(self._on_params_loaded)

    # ------------------------------------------------------------------ 构建
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        title = QLabel("参数调校")
        title.setObjectName("PageTitle")
        hint = QLabel("直接对下位机在线读写参数；数值可左右拖动微调，黄色为未同步改动，写入后需“存 Flash”才能掉电保持")
        hint.setObjectName("PageHint")
        root.addWidget(title)
        root.addWidget(hint)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.edit_search = QLineEdit()
        self.edit_search.setPlaceholderText("搜索参数名 / 键名 / 说明…")
        self.edit_search.setClearButtonEnabled(True)
        self.edit_search.textChanged.connect(self._filter)
        self.edit_search.setFixedWidth(260)
        bar.addWidget(self.edit_search)

        self.chk_only_dirty = QCheckBox("仅显示已修改")
        self.chk_only_dirty.toggled.connect(self._filter)
        bar.addWidget(self.chk_only_dirty)

        self.chk_auto = QCheckBox("编辑后自动下发")
        self.chk_auto.setChecked(True)
        bar.addWidget(self.chk_auto)

        bar.addStretch(1)

        for text, slot, kind in (
            ("读取全部", self._read_all, ""),
            ("写入已修改", self._write_dirty, "Primary"),
            ("写入全部", self._write_all, ""),
            ("存 Flash", self._save_flash, ""),
            ("恢复默认", self._load_default, "Ghost"),
            ("导出", self._export, "Ghost"),
            ("导入", self._import, "Ghost"),
        ):
            btn = QPushButton(text)
            if kind:
                btn.setObjectName(kind)
            btn.clicked.connect(slot)
            bar.addWidget(btn)
        root.addLayout(bar)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(6)
        self.tree.setHeaderLabels(["参数", "值", "单位", "范围", "说明", "状态"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setRootIsDecorated(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setIndentation(14)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Interactive)
        self.tree.header().setSectionResizeMode(1, QHeaderView.Fixed)
        self.tree.header().setSectionResizeMode(2, QHeaderView.Fixed)
        self.tree.header().setSectionResizeMode(3, QHeaderView.Fixed)
        self.tree.header().setSectionResizeMode(4, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(5, QHeaderView.Fixed)
        self.tree.setColumnWidth(0, 220)
        self.tree.setColumnWidth(1, 120)
        self.tree.setColumnWidth(2, 60)
        self.tree.setColumnWidth(3, 130)
        self.tree.setColumnWidth(5, 80)
        root.addWidget(self.tree, 1)

        self.lbl_stat = QLabel("未连接")
        self.lbl_stat.setObjectName("PageHint")
        root.addWidget(self.lbl_stat)

        self._populate()
        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._refresh_states)
        self._timer.start()

    def _populate(self) -> None:
        bold = QFont()
        bold.setBold(True)
        for group in GROUPS:
            top = QTreeWidgetItem([group, "", "", "", "", ""])
            top.setFont(0, bold)
            top.setForeground(0, QColor(C["accent"]))
            top.setFirstColumnSpanned(False)
            self.tree.addTopLevelItem(top)
            for p in by_group(group):
                item = QTreeWidgetItem(["", "", p.unit, f"{p.vmin:g} ~ {p.vmax:g}", p.desc, ""])
                item.setText(0, p.name)
                item.setToolTip(0, f"{p.name}   (key: {p.key}, id: {p.id})")
                item.setForeground(0, QColor(C["text"]))
                item.setForeground(4, QColor(C["text_faint"]))
                item.setForeground(3, QColor(C["text_faint"]))
                spin = DragSpinBox()
                spin.setRange(p.vmin, p.vmax)
                spin.setSingleStep(p.step)
                spin.setDecimals(p.decimals)
                spin.setValue(p.default)
                spin.setKeyboardTracking(False)
                spin.setFrame(False)
                spin.setStyleSheet(
                    "QDoubleSpinBox{background:transparent;border:none;color:#d8e2ee;}")
                spin.valueChanged.connect(
                    lambda v, pid=p.id, s=spin: self._on_edit(pid, v, dragging=s._dragging))
                spin.dragReleased.connect(lambda pid=p.id, s=spin: self._on_edit(pid, s.value()))
                top.addChild(item)          # 必须先入树，setItemWidget 才生效
                self.tree.setItemWidget(item, self.COL_VAL, spin)
                self._spins[p.id] = spin
                self._items[p.id] = item
            top.setExpanded(group in ("Yaw 控制", "储能与拉力"))

    # ------------------------------------------------------------------ 交互
    def _on_edit(self, pid: int, value: float, dragging: bool = False) -> None:
        if self._updating:
            return
        self._update_state(pid)
        if dragging:                 # 拖动中只标脏，松手后再下发
            return
        if self.chk_auto.isChecked() and self.ctl.connected:
            self.ctl.set_param(pid, value)
            self._items[pid].setText(self.COL_STATE, "已下发")

    def _on_param_value(self, pid: int, value: float) -> None:
        if pid not in self._spins:
            return
        self._updating = True
        self._spins[pid].setValue(value)
        self._updating = False
        self._update_state(pid)

    def _on_params_loaded(self, loaded: dict) -> None:
        self._updating = True
        for pid, val in loaded.items():
            if pid in self._spins:
                self._spins[pid].setValue(val)
        self._updating = False
        for pid in self._spins:
            self._update_state(pid)
        self.lbl_stat.setText(f"已从下位机读取 {len(loaded)} 个参数   ·   "
                              f"{time.strftime('%H:%M:%S')}")

    def _update_state(self, pid: int) -> None:
        item = self._items.get(pid)
        spin = self._spins.get(pid)
        if not item or not spin:
            return
        mcu = self.ctl.params.get(pid, PARAM_BY_ID[pid].default)
        diff = abs(spin.value() - mcu) > (10 ** -PARAM_BY_ID[pid].decimals) / 2
        if diff:
            item.setForeground(0, QColor(C["warn"]))
            item.setText(self.COL_STATE, "未同步")
            item.setForeground(self.COL_STATE, QColor(C["warn"]))
        else:
            item.setForeground(0, QColor(C["text"]))
            item.setText(self.COL_STATE, "同步")
            item.setForeground(self.COL_STATE, QColor(C["ok"]))
        self._apply_filter_to_item(item)

    def _refresh_states(self) -> None:
        if self.ctl.connected:
            self.lbl_stat.setText(
                f"已连接   ·   参数 {len(PARAMS)} 项   ·   自动下发{'开' if self.chk_auto.isChecked() else '关'}"
                f"   ·   {time.strftime('%H:%M:%S')}")
        else:
            self.lbl_stat.setText("未连接下位机，当前显示的是本地默认值")

    def _filter(self) -> None:
        for pid, item in self._items.items():
            self._apply_filter_to_item(item)
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            visible = any(not top.child(j).isHidden() for j in range(top.childCount()))
            top.setHidden(not visible)

    def _apply_filter_to_item(self, item: QTreeWidgetItem) -> None:
        text = self.edit_search.text().strip().lower()
        pid = next((k for k, v in self._items.items() if v is item), None)
        if pid is None:
            return
        p = PARAM_BY_ID[pid]
        hay = f"{p.name} {p.key} {p.desc} {p.id}".lower()
        match = (not text) or (text in hay)
        if self.chk_only_dirty.isChecked():
            mcu = self.ctl.params.get(pid, p.default)
            match = match and abs(self._spins[pid].value() - mcu) > (10 ** -p.decimals) / 2
        item.setHidden(not match)

    # ------------------------------------------------------------------ 批量
    def _read_all(self) -> None:
        if not self.ctl.connected:
            QMessageBox.information(self, "未连接", "请先连接下位机")
            return
        self.ctl.get_all_params()

    def _write_dirty(self) -> None:
        n = 0
        for pid, spin in self._spins.items():
            mcu = self.ctl.params.get(pid, PARAM_BY_ID[pid].default)
            if abs(spin.value() - mcu) > 1e-6:
                self.ctl.set_param(pid, spin.value())
                n += 1
        self.ctl.event.emit(EventRecord(time.time(), 1, 0, f"已下发 {n} 个修改参数"))

    def _write_all(self) -> None:
        for pid, spin in self._spins.items():
            self.ctl.set_param(pid, spin.value())
        self.ctl.event.emit(EventRecord(time.time(), 1, 0, f"已下发全部 {len(self._spins)} 个参数"))

    def _save_flash(self) -> None:
        self.ctl.save_params()

    def _load_default(self) -> None:
        ans = QMessageBox.question(self, "恢复默认", "将下位机参数恢复为固件默认值？",
                                   QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans == QMessageBox.Yes:
            self.ctl.load_default_params()

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "导出参数", f"params_{time.strftime('%Y%m%d_%H%M%S')}.json", "JSON (*.json)")
        if not path:
            return
        data = {PARAM_BY_ID[pid].key: spin.value() for pid, spin in self._spins.items()}
        Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        self.ctl.event.emit(EventRecord(time.time(), 1, 0, f"参数已导出：{path}"))

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "导入参数", "", "JSON (*.json)")
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "导入失败", str(exc))
            return
        n = 0
        self._updating = True
        for pid, spin in self._spins.items():
            key = PARAM_BY_ID[pid].key
            if key in data:
                try:
                    spin.setValue(float(data[key]))
                    n += 1
                except (TypeError, ValueError):
                    continue
        self._updating = False
        for pid in self._spins:
            self._update_state(pid)
        self.ctl.event.emit(EventRecord(time.time(), 1, 0, f"已导入 {n} 个参数（未下发）"))
