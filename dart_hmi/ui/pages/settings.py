"""系统设置：串口默认值、界面与安全策略、路径。"""
from __future__ import annotations

import os
import subprocess

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QGridLayout, QHBoxLayout,
    QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from ...core.config import AppConfig, CALIB_PATH, LOG_DIR, ROOT, SETTINGS_PATH
from ...core.controller import Controller
from ...core.transport import available_ports
from ..theme import C
from ..widgets import Card


class SettingsPage(QWidget):
    def __init__(self, ctl: Controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctl = ctl
        self.cfg = ctl.cfg
        self._build()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        title = QLabel("系统设置")
        title.setObjectName("PageTitle")
        hint = QLabel("修改后点击“保存设置”，下次启动或重新连接生效")
        hint.setObjectName("PageHint")
        root.addWidget(title)
        root.addWidget(hint)

        row = QHBoxLayout()
        row.setSpacing(12)

        # ---- 串口
        serial_card = Card("串口与链路")
        g = QGridLayout()
        g.setSpacing(8)
        g.addWidget(QLabel("默认端口"), 0, 0)
        self.cmb_port = QComboBox()
        self.cmb_port.setEditable(True)
        self._fill_ports()
        g.addWidget(self.cmb_port, 0, 1)
        btn_refresh = QPushButton("刷新")
        btn_refresh.setObjectName("Ghost")
        btn_refresh.clicked.connect(self._fill_ports)
        g.addWidget(btn_refresh, 0, 2)

        g.addWidget(QLabel("波特率"), 1, 0)
        self.cmb_baud = QComboBox()
        for b in (115200, 460800, 921600, 1500000, 2000000):
            self.cmb_baud.addItem(str(b), b)
        self.cmb_baud.setCurrentText(str(self.cfg.get("serial", "baud", 921600)))
        g.addWidget(self.cmb_baud, 1, 1, 1, 2)

        self.chk_sim = QCheckBox("默认使用内置模拟下位机（无硬件演示）")
        self.chk_sim.setChecked(bool(self.cfg.get("serial", "simulated", True)))
        g.addWidget(self.chk_sim, 2, 0, 1, 3)

        self.chk_auto_reconnect = QCheckBox("断线后自动重连")
        self.chk_auto_reconnect.setChecked(bool(self.cfg.get("serial", "auto_reconnect", False)))
        g.addWidget(self.chk_auto_reconnect, 3, 0, 1, 3)
        serial_card.body.addLayout(g)
        serial_card.body.addStretch(1)
        row.addWidget(serial_card, 1)

        # ---- 界面 & 安全
        ui_card = Card("界面与安全")
        g2 = QGridLayout()
        g2.setSpacing(8)
        g2.addWidget(QLabel("波形默认时间窗"), 0, 0)
        self.spin_win = QDoubleSpinBox()
        self.spin_win.setRange(2.0, 120.0)
        self.spin_win.setSuffix(" s")
        self.spin_win.setValue(float(self.cfg.get("ui", "wave_window_s", 20.0)))
        g2.addWidget(self.spin_win, 0, 1)
        self.chk_confirm_fire = QCheckBox("发射前二次确认")
        self.chk_confirm_fire.setChecked(bool(self.cfg.get("ui", "confirm_fire", True)))
        g2.addWidget(self.chk_confirm_fire, 1, 0, 1, 2)
        self.chk_estop_close = QCheckBox("关闭上位机前先下发急停")
        self.chk_estop_close.setChecked(bool(self.cfg.get("safety", "auto_estop_on_close", True)))
        g2.addWidget(self.chk_estop_close, 2, 0, 1, 2)
        self.chk_require_check = QCheckBox("未通过自检时禁止发射（仅提示）")
        self.chk_require_check.setChecked(bool(self.cfg.get("safety", "require_selfcheck", True)))
        g2.addWidget(self.chk_require_check, 3, 0, 1, 2)
        ui_card.body.addLayout(g2)
        ui_card.body.addStretch(1)
        row.addWidget(ui_card, 1)

        # ---- 路径
        path_card = Card("数据与文件")
        g3 = QGridLayout()
        g3.setSpacing(8)
        g3.addWidget(QLabel("工程根目录"), 0, 0)
        lbl_root = QLabel(str(ROOT))
        lbl_root.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lbl_root.setObjectName("PageHint")
        g3.addWidget(lbl_root, 0, 1)
        g3.addWidget(QLabel("遥测日志"), 1, 0)
        lbl_log = QLabel(str(LOG_DIR))
        lbl_log.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lbl_log.setObjectName("PageHint")
        g3.addWidget(lbl_log, 1, 1)
        g3.addWidget(QLabel("配置文件"), 2, 0)
        lbl_cfg = QLabel(str(SETTINGS_PATH))
        lbl_cfg.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lbl_cfg.setObjectName("PageHint")
        g3.addWidget(lbl_cfg, 2, 1)
        g3.addWidget(QLabel("标定数据"), 3, 0)
        lbl_cal = QLabel(str(CALIB_PATH))
        lbl_cal.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lbl_cal.setObjectName("PageHint")
        g3.addWidget(lbl_cal, 3, 1)

        brow = QHBoxLayout()
        btn_log = QPushButton("打开日志目录")
        btn_log.clicked.connect(lambda: self._open_dir(LOG_DIR))
        brow.addWidget(btn_log)
        btn_cfg = QPushButton("打开配置目录")
        btn_cfg.clicked.connect(lambda: self._open_dir(SETTINGS_PATH.parent))
        brow.addWidget(btn_cfg)
        brow.addStretch(1)
        path_card.body.addLayout(g3)
        path_card.body.addLayout(brow)
        path_card.body.addStretch(1)
        row.addWidget(path_card, 1)

        root.addLayout(row)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        btn_save = QPushButton("保存设置")
        btn_save.setObjectName("Primary")
        btn_save.setMinimumWidth(120)
        btn_save.clicked.connect(self._save)
        bottom.addWidget(btn_save)
        root.addLayout(bottom)

        about = QLabel("飞镖机器人上位机 v1.0.0  ·  协议 v1  ·  适配 STM32F401 运动主控 / STM32H7 视觉板 / STM32F103 镖体板")
        about.setObjectName("PageHint")
        root.addWidget(about)
        root.addStretch(1)

    def _fill_ports(self) -> None:
        cur = self.cmb_port.currentText()
        self.cmb_port.clear()
        for dev, desc in available_ports():
            self.cmb_port.addItem(f"{dev}  ·  {desc}", dev)
        if cur:
            self.cmb_port.setCurrentText(cur)
        if not self.cmb_port.count():
            self.cmb_port.setEditText("无可用串口")

    def _save(self) -> None:
        port = self.cmb_port.currentData() or self.cmb_port.currentText().split("  ·  ")[0]
        self.cfg.set("serial", "port", port)
        self.cfg.set("serial", "baud", self.cmb_baud.currentData())
        self.cfg.set("serial", "simulated", self.chk_sim.isChecked())
        self.cfg.set("serial", "auto_reconnect", self.chk_auto_reconnect.isChecked())
        self.cfg.set("ui", "wave_window_s", self.spin_win.value())
        self.cfg.set("ui", "confirm_fire", self.chk_confirm_fire.isChecked())
        self.cfg.set("safety", "auto_estop_on_close", self.chk_estop_close.isChecked())
        self.cfg.set("safety", "require_selfcheck", self.chk_require_check.isChecked())
        self.cfg.save()
        QMessageBox.information(self, "已保存", "设置已写入 config/settings.json")

    @staticmethod
    def _open_dir(path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            subprocess.Popen(["explorer", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
