"""主窗口：侧边导航 + 顶部链路/急停 + 页面栈 + 状态栏。"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core import protocol as P
from ..core.config import LOG_DIR, AppConfig, ensure_dirs
from ..core.controller import Controller
from ..core.transport import available_ports
from . import theme
from .command_palette import Command, CommandPalette
from .pages.ballistic import BallisticPage
from .pages.calibration import CalibrationPage
from .pages.dashboard import DashboardPage
from .pages.monitor import MonitorPage
from .pages.parameters import ParamPage
from .pages.protocol_doc import ProtocolPage
from .pages.scene import ScenePage
from .pages.selfcheck import SelfCheckPage
from .pages.settings import SettingsPage
from .pages.shots import ShotsPage
from .pages.waveform import WaveformPage
from .theme import C
from .widgets import Led, StatusPill

NAV = [
    ("总览", DashboardPage),
    ("赛场场景", ScenePage),
    ("三维弹道", BallisticPage),
    ("实时波形", WaveformPage),
    ("参数调校", ParamPage),
    ("标定拟合", CalibrationPage),
    ("发射记录", ShotsPage),
    ("赛前自检", SelfCheckPage),
    ("通信监视", MonitorPage),
    ("协议说明", ProtocolPage),
    ("系统设置", SettingsPage),
]


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        ensure_dirs()
        self.cfg = AppConfig()
        self.ctl = Controller(self.cfg, self)
        self._pages: dict[int, QWidget] = {}
        self._scrolls: dict[int, QScrollArea] = {}
        theme.apply_theme(self.cfg.get("ui", "theme", theme.DEFAULT_THEME))
        self.setWindowTitle(f"飞镖机器人上位机 · {self.cfg.get('ui', 'team_name', '飞镖组')}")
        self.resize(1560, 940)
        self.setStyleSheet(theme.QSS)
        self._build()
        self.palette_dlg = CommandPalette(self)

        self.ctl.link_changed.connect(self._on_link_changed)
        self.ctl.latency_changed.connect(self._on_latency)
        self.ctl.event.connect(self._on_event)
        self.ctl.link_lost.connect(self._on_link_lost)
        self.ctl.version_info.connect(lambda v: self.lbl_ver.setText(v))

        self._ui_timer = QTimer(self)
        self._ui_timer.setInterval(200)
        self._ui_timer.timeout.connect(self._refresh_status)
        self._ui_timer.start()

        for keys, slot in (
            ("Ctrl+K", self._show_palette),
            ("Ctrl+E", self._estop),
            ("Ctrl+F", self._quick_fire),
            ("Ctrl+R", self._toggle_connection),
        ):
            sc = QShortcut(QKeySequence(keys), self)
            sc.activated.connect(slot)

        for i in range(len(NAV)):
            key = f"Ctrl+{(i + 1) % 10}"          # 第 10 页起用 Ctrl+0
            sc = QShortcut(QKeySequence(key), self)
            sc.activated.connect(lambda idx=i: self.goto_page(idx))

        start = int(self.cfg.get("ui", "last_page", 0) or 0)
        self.goto_page(min(max(start, 0), len(NAV) - 1))

    # ------------------------------------------------------------------ 构建
    def _build(self) -> None:
        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        lay.addWidget(self._build_sidebar())

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        right.addWidget(self._build_topbar())

        self.stack = QStackedWidget()
        self.stack.setObjectName("PageArea")
        # 懒加载：先用占位控件占住索引，首次切换时再实例化页面。
        # 11 个页面里 3D 视图与 4 个 pyqtgraph 绘图区构建成本最高，冷启动可以省掉。
        for _i in range(len(NAV)):
            self.stack.addWidget(QWidget())
        right.addWidget(self.stack, 1)
        lay.addLayout(right, 1)

        self._build_statusbar()

    # ------------------------------------------------------------------ 页面
    def _page_at(self, idx: int) -> QWidget:
        page = self._pages.get(idx)
        if page is not None:
            return page
        cls = NAV[idx][1]
        page = cls() if cls is ProtocolPage else cls(self.ctl)
        if isinstance(page, SettingsPage):
            page.personalization_changed.connect(self._on_personalization)
        # 页面内容普遍比 1366×768 的笔记本屏幕高，套一层滚动容器避免底部按钮被裁掉
        scroll = QScrollArea()
        scroll.setObjectName("PageScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(page)

        old = self.stack.widget(idx)
        self.stack.removeWidget(old)
        self.stack.insertWidget(idx, scroll)
        old.deleteLater()
        self._pages[idx] = page
        self._scrolls[idx] = scroll
        return page

    def _on_personalization(self) -> None:
        """主题/队名变化：主窗口级样式表必须重刷（窗口级 QSS 优先级高于应用级）。"""
        self.setStyleSheet(theme.QSS)
        self.refresh_personalization()

    def refresh_personalization(self) -> None:
        """队名变化时刷新侧栏标识与窗口标题。"""
        team = self.cfg.get("ui", "team_name", "飞镖组")
        self.lbl_team.setText(team)
        self.setWindowTitle(f"飞镖机器人上位机 · {team}")

    def goto_page(self, idx: int) -> None:
        if not 0 <= idx < len(NAV):
            return
        page = self._page_at(idx)
        self.stack.setCurrentWidget(self._scrolls[idx])
        btn = self.nav_group.button(idx)
        if btn is not None:
            btn.setChecked(True)
        if hasattr(page, "on_show"):
            page.on_show()

    def _build_sidebar(self) -> QWidget:
        side = QWidget()
        side.setObjectName("Sidebar")
        side.setFixedWidth(186)
        v = QVBoxLayout(side)
        v.setContentsMargins(0, 16, 0, 12)
        v.setSpacing(2)

        brand = QLabel("DART HMI")
        f = QFont()
        f.setPointSize(13)
        f.setBold(True)
        brand.setFont(f)
        brand.setObjectName("Brand")
        sub = QLabel("飞镖机器人上位机")
        sub.setStyleSheet(f"color:{C['text_faint']}; font-size:11px; padding-left:16px; padding-bottom:8px;")
        v.addWidget(brand)
        v.addWidget(sub)

        self.lbl_team = QLabel(self.cfg.get("ui", "team_name", "飞镖组"))
        self.lbl_team.setObjectName("TeamTag")
        v.addWidget(self.lbl_team)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        for i, (name, _cls) in enumerate(NAV):
            btn = QPushButton(name)
            btn.setObjectName("Nav")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            if i == 0:
                btn.setChecked(True)
            btn.clicked.connect(lambda _c=False, idx=i: self.goto_page(idx))
            self.nav_group.addButton(btn, i)
            v.addWidget(btn)

        v.addStretch(1)

        tip = QLabel("Ctrl+K 命令面板   Ctrl+E 急停\nCtrl+F 发射   Ctrl+R 连接/断开\nCtrl+1…0 切页")
        tip.setStyleSheet(f"color:{C['text_faint']}; font-size:10px; padding-left:16px;")
        v.addWidget(tip)

        ver = QLabel("v1.1.0  ·  协议 v1")
        ver.setStyleSheet(f"color:{C['text_faint']}; font-size:10px; padding-left:16px;")
        v.addWidget(ver)
        return side

    def _build_topbar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("TopBar")
        bar.setFixedHeight(58)
        h = QHBoxLayout(bar)
        h.setContentsMargins(16, 8, 16, 8)
        h.setSpacing(8)

        self.cmb_port = QComboBox()
        self.cmb_port.setEditable(True)
        self.cmb_port.setMinimumWidth(220)
        self.cmb_port.setToolTip("串口设备，可直接输入如 COM5")
        self._fill_ports()
        h.addWidget(QLabel("端口"))
        h.addWidget(self.cmb_port)

        self.cmb_baud = QComboBox()
        for b in (115200, 460800, 921600, 1500000, 2000000):
            self.cmb_baud.addItem(str(b), b)
        idx = self.cmb_baud.findData(self.cfg.get("serial", "baud", 921600))
        self.cmb_baud.setCurrentIndex(max(0, idx))
        self.cmb_baud.setFixedWidth(96)
        h.addWidget(self.cmb_baud)

        self.chk_sim = QCheckBox("模拟")
        self.chk_sim.setChecked(bool(self.cfg.get("serial", "simulated", True)))
        self.chk_sim.setToolTip("无硬件时使用内置模拟下位机，可完整演示全部功能")
        h.addWidget(self.chk_sim)

        self.btn_conn = QPushButton("连接")
        self.btn_conn.setObjectName("Primary")
        self.btn_conn.setFixedWidth(88)
        self.btn_conn.clicked.connect(self._toggle_connection)
        h.addWidget(self.btn_conn)

        h.addSpacing(10)
        self.led_link = Led(C["text_faint"], 10)
        h.addWidget(self.led_link)
        self.lbl_link = QLabel("未连接")
        self.lbl_link.setStyleSheet(f"color:{C['text_dim']};")
        h.addWidget(self.lbl_link)
        self.lbl_lat = QLabel("")
        self.lbl_lat.setStyleSheet(f"color:{C['text_faint']}; font-size:11px;")
        h.addWidget(self.lbl_lat)

        h.addStretch(1)

        self.pill_state = StatusPill("待机", C["text_dim"])
        h.addWidget(self.pill_state)

        self.cmb_mode = QComboBox()
        for k, v in P.MODE_NAMES.items():
            self.cmb_mode.addItem(f"{v}", k)
        self.cmb_mode.setCurrentIndex(2)
        self.cmb_mode.setFixedWidth(92)
        self.cmb_mode.currentIndexChanged.connect(
            lambda: self.ctl.set_mode(self.cmb_mode.currentData()) if self.ctl.connected else None)
        h.addWidget(self.cmb_mode)

        self.btn_estop = QPushButton("急  停")
        self.btn_estop.setObjectName("Estop")
        self.btn_estop.setFixedHeight(40)
        self.btn_estop.setToolTip("立即关断负载并进入急停状态（Ctrl+E）")
        self.btn_estop.clicked.connect(self._estop)
        h.addWidget(self.btn_estop)
        return bar

    def _build_statusbar(self) -> None:
        sb = self.statusBar()
        self.sb_msg = QLabel("就绪")
        self.sb_msg.setStyleSheet(f"color:{C['text_dim']}; padding-left:8px;")
        sb.addWidget(self.sb_msg, 1)
        self.sb_left = QLabel("")
        self.sb_left.setStyleSheet(f"color:{C['text_faint']}; padding-right:14px;")
        sb.addPermanentWidget(self.sb_left)
        self.lbl_ver = QLabel("MCU --")
        self.lbl_ver.setStyleSheet(f"color:{C['text_faint']}; padding-right:14px;")
        sb.addPermanentWidget(self.lbl_ver)

    # ------------------------------------------------------------------ 串口
    def _fill_ports(self) -> None:
        self.cmb_port.clear()
        for dev, desc in available_ports():
            self.cmb_port.addItem(f"{dev}  ·  {desc}", dev)
        saved = self.cfg.get("serial", "port", "")
        if saved:
            self.cmb_port.setCurrentText(saved)

    def _toggle_connection(self) -> None:
        if self.ctl.link.is_open:
            if self.cfg.get("safety", "auto_estop_on_close", True) and self.ctl.connected:
                self.ctl.estop()
            self.ctl.close()
            return
        sim = self.chk_sim.isChecked()
        port = self.cmb_port.currentData() or self.cmb_port.currentText().split("  ·  ")[0].strip()
        baud = self.cmb_baud.currentData()
        if not sim and not port:
            QMessageBox.warning(self, "缺少端口", "请选择串口，或勾选“模拟”使用内置下位机")
            return
        self.cfg.set("serial", "port", port)
        self.cfg.set("serial", "baud", baud)
        self.cfg.set("serial", "simulated", sim)
        self.cfg.save()
        self.btn_conn.setText("连接中…")
        self.btn_conn.setEnabled(False)
        self.ctl.open(sim, port, baud)

    def _on_link_changed(self, ok: bool, name: str) -> None:
        self.btn_conn.setEnabled(True)
        self.btn_conn.setText("断开" if ok else "连接")
        self.btn_conn.setObjectName("Danger" if ok else "Primary")
        self.btn_conn.style().unpolish(self.btn_conn)
        self.btn_conn.style().polish(self.btn_conn)
        if ok:
            self.led_link.set_color(C["ok"])
            self.lbl_link.setText(f"已连接  {name}")
            self.lbl_link.setStyleSheet(f"color:{C['text']};")
            self.sb_msg.setText(f"已连接：{name}")
            self.cmb_mode.setEnabled(True)
        else:
            self.led_link.set_color(C["danger"])
            self.lbl_link.setText("未连接")
            self.lbl_link.setStyleSheet(f"color:{C['text_dim']};")
            self.lbl_lat.setText("")
            self.pill_state.set_state("离线", C["text_dim"])
            self.sb_msg.setText(f"已断开：{name}")

    def _on_latency(self, ms: float) -> None:
        self.lbl_lat.setText(f"{ms:.0f} ms")

    def _on_event(self, ev) -> None:
        self.sb_msg.setText(f"{ev.time_str}  {ev.text}")
        if ev.level >= 3:
            self.sb_msg.setStyleSheet(f"color:{C['danger']}; padding-left:8px;")
        elif ev.level == 2:
            self.sb_msg.setStyleSheet(f"color:{C['warn']}; padding-left:8px;")
        else:
            self.sb_msg.setStyleSheet(f"color:{C['text_dim']}; padding-left:8px;")

    def _on_link_lost(self) -> None:
        self.sb_msg.setText("遥测超时：下位机可能已断电或串口断开")
        self.sb_msg.setStyleSheet(f"color:{C['danger']}; padding-left:8px;")

    # ------------------------------------------------------------------ 动作
    def _commands(self) -> list[Command]:
        cmds = [
            Command(name, lambda idx=i: self.goto_page(idx),
                    subtitle=f"页面 {i + 1}", shortcut=f"Ctrl+{(i + 1) % 10}",
                    keywords="nav page 跳转")
            for i, (name, _cls) in enumerate(NAV)
        ]
        cmds += [
            Command("连接 / 断开", self._toggle_connection, "串口链路", "Ctrl+R", "serial link connect"),
            Command("急停", self._estop, "立即关断负载并锁存", "Ctrl+E", "estop 停止"),
            Command("快速发射", self._quick_fire, "按当前目标发射一发", "Ctrl+F", "fire 开火"),
            Command("清除故障", lambda: self.ctl.clear_fault(), "清除锁存故障码", "", "clear fault 复位"),
            Command("切换录制", self._toggle_record_action, "开始 / 停止会话录制", "", "record 录制"),
            Command("打开会话回放", self._open_replay_page, "在通信监视页载入录制", "", "replay 回放"),
        ]
        return cmds

    def _show_palette(self) -> None:
        self.palette_dlg.set_commands(self._commands())
        picked = self.palette_dlg.open_panel()
        if picked is not None:
            picked.run()

    def _toggle_record_action(self) -> None:
        on = self.ctl.record_toggle()
        self.sb_msg.setText("开始会话录制" if on else "已停止录制")

    def _open_replay_page(self) -> None:
        self.goto_page(8)                 # 通信监视
        page = self._pages.get(8)
        if page is not None and hasattr(page, "_open_recording"):
            page._open_recording()

    def _estop(self) -> None:
        if not self.ctl.connected:
            self.sb_msg.setText("未连接，急停指令未发送")
            return
        self.ctl.estop()
        self.sb_msg.setText("已下发急停")
        self.sb_msg.setStyleSheet(f"color:{C['danger']}; padding-left:8px;")

    def _quick_fire(self) -> None:
        if not self.ctl.connected:
            return
        if self.cfg.get("ui", "confirm_fire", True):
            ans = QMessageBox.question(self, "确认发射", "确认执行发射？",
                                       QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ans != QMessageBox.Yes:
                return
        self.ctl.action(P.Action.FIRE)

    # ------------------------------------------------------------------ 刷新
    def _refresh_status(self) -> None:
        rec = ""
        if self.ctl.recorder.active:
            rec = f"● REC {self.ctl.recorder.frames} 帧   ·   "
        tm = self.ctl.last_telemetry
        if self.ctl.connected:
            color = P.STATE_COLORS.get(tm.state, C["text_dim"])
            self.pill_state.set_state(tm.state_name, color)
            rate = self.ctl.wave.sample_rate()
            self.sb_left.setText(
                f"{rec}遥测 {rate:.0f} Hz   ·   "
                f"帧 {self.ctl.link.rx_bytes / 1024:.1f}/{self.ctl.link.tx_bytes / 1024:.1f} KB"
                f"   ·   {'回放中' if self.ctl.replaying else '日志 ' + LOG_DIR.name}")
            self.lbl_lat.setText(f"{self.ctl.latency_ms:.0f} ms")
            self.lbl_lat.setStyleSheet(
                f"color:{C['ok'] if self.ctl.latency_ms < 50 else C['warn']}; font-size:11px;")
        else:
            self.sb_left.setText(f"{rec}日志目录 {LOG_DIR}")

    # ------------------------------------------------------------------ 关闭
    def closeEvent(self, ev) -> None:  # noqa: N802
        if self.ctl.connected and self.cfg.get("safety", "auto_estop_on_close", True):
            self.ctl.estop()
            time.sleep(0.05)
        for page in self._pages.values():
            if isinstance(page, WaveformPage):
                self.cfg.set("ui", "wave_window_s", page.spin_win.value())
        self.cfg.set("ui", "last_page", self.stack.currentIndex())
        self.cfg.save()
        self.ctl.record_stop()
        self.ctl.close()
        super().closeEvent(ev)
