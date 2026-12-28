"""协议说明：由 protocol.py 的数据结构自动生成，避免文档与代码脱节。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ...core import protocol as P
from ...core.params import PARAMS
from ..theme import C

HOST_CMDS = {
    P.Cmd.HEARTBEAT: ("u32 主机毫秒时间戳", "100 ms 周期，下位机据此判断上位机在线"),
    P.Cmd.GET_PARAM: ("u16 参数ID", "读取单个参数"),
    P.Cmd.SET_PARAM: ("u16 参数ID + f32 值", "写入单个参数，立即生效（掉电丢失）"),
    P.Cmd.GET_ALL_PARAMS: ("—", "下位机连续回 PARAM_VALUE，最后回 PARAM_LIST_END"),
    P.Cmd.SAVE_PARAMS: ("—", "参数区写入 Flash"),
    P.Cmd.LOAD_DEFAULT_PARAMS: ("—", "恢复固件默认参数"),
    P.Cmd.ACTION: ("u8 动作码 + u16 参数", "自检/蓄力/开闸/发射/换弹等，见动作表"),
    P.Cmd.SET_MODE: ("u8 模式", "0 手动 / 1 半自动 / 2 全自动 / 3 调试"),
    P.Cmd.AIM: ("i32 Yaw目标(m°) + i16 偏置(m°)", "仅转向，不改变拉力"),
    P.Cmd.SET_TARGET: ("u8 目标类型 + u16 距离(cm) + i32 Yaw(m°)", "目标类型 0 前哨站 / 1 基地 / 2 自定义"),
    P.Cmd.CALIB_POINT: ("u16 弹序 + u16 距离(cm) + f32 水平偏移(mm)", "单点标定记录"),
    P.Cmd.CALIB_WRITE: ("u16 点数 + f32 k + f32 b + f32 二次项 + u8 flags + N×(u16 距离cm + f32 拉力kg)",
                        "拟合结果与标定表一起下发"),
    P.Cmd.ESTOP: ("u8 原因", "急停，立即关断负载 MOS"),
    P.Cmd.CLEAR_FAULT: ("—", "清除故障位并恢复待机"),
    P.Cmd.PING: ("u32 主机毫秒时间戳", "用于往返延迟统计"),
    P.Cmd.SET_TENSION: ("f32 拉力(kg)", "手动给定拉力，进入手动调试状态"),
    P.Cmd.MOTOR_TEST: ("u8 电机ID + f32 值 + u16 时长(ms)", "单电机点动测试"),
    P.Cmd.VISION_TARGET: ("u8 有效 + i32 Yaw(m°) + i16 Pitch(m°) + u16 距离(cm)", "视觉板/上位机下发目标"),
}

MCU_CMDS = {
    P.Cmd.TELEMETRY: ("44 字节遥测结构", "默认 50 Hz 上报"),
    P.Cmd.PARAM_VALUE: ("u16 参数ID + f32 值", ""),
    P.Cmd.ACK: ("u8 被应答命令 + u8 序号 + u8 结果码 + u16 附加", "结果码 0 成功 / 1 不支持 / 2 参数错 / 3 状态不允许 / 4 急停中"),
    P.Cmd.EVENT: ("u8 级别 + u16 事件码 + UTF-8 文本", "级别 0 调试 / 1 信息 / 2 警告 / 3 错误"),
    P.Cmd.SHOT_REPORT: ("u16 弹序 + u16 距离cm + f32 拉力 + i32 Yaw + i16 X偏移 + i16 Y偏移 + u8 命中 + u8 剩余",
                        "每次发射后回传，形成落点样本"),
    P.Cmd.SELFCHECK: ("u16 通过掩码 + u16 失败掩码", "位定义见自检项"),
    P.Cmd.PONG: ("u32 主机时间戳回显 + u32 下位机毫秒", "上位机用差值算往返延迟"),
    P.Cmd.VERSION: ("u8 主版本 + u8 次版本 + u8 修订 + 字符串", "固件与板卡标识"),
    P.Cmd.PARAM_LIST_END: ("—", "参数批量读取结束标志"),
    P.Cmd.DEBUG_TEXT: ("UTF-8 文本", "调试回显，默认关闭"),
}

TELE_DESC = {
    "tick_ms": "下位机上电毫秒计数",
    "state": "主状态机（见状态表）",
    "mode": "运行模式",
    "faults": "故障位图（见故障表）",
    "yaw_mdeg": "Yaw 实际角度",
    "yaw_target_mdeg": "Yaw 目标角度",
    "roll_mdeg": "Roll 当前偏移",
    "pitch_mdeg": "Pitch 当前角",
    "tension_ckg": "弓弦拉力",
    "tension_target_ckg": "目标拉力（按距离解算）",
    "m8010_cur_ca": "储能电机电流",
    "yaw_cur_ca": "Yaw 电机电流",
    "feed_cur_ca": "转盘电机电流",
    "m8010_temp": "M8010 温度",
    "yaw_temp": "2006 温度",
    "feed_temp": "6020 温度",
    "resv0": "保留",
    "darts_left": "剩余镖数",
    "shots": "累计发射数",
    "battery_mv": "电池电压",
    "io_bits": "I/O 位图（见 I/O 表）",
    "shot_id": "最近一发编号",
    "cycle_ms": "上一发完整换弹周期",
}

TELE_UNIT = {
    "yaw_mdeg": "0.001°", "yaw_target_mdeg": "0.001°", "roll_mdeg": "0.001°", "pitch_mdeg": "0.001°",
    "tension_ckg": "0.01 kg", "tension_target_ckg": "0.01 kg",
    "m8010_cur_ca": "0.01 A", "yaw_cur_ca": "0.01 A", "feed_cur_ca": "0.01 A",
    "m8010_temp": "°C", "yaw_temp": "°C", "feed_temp": "°C",
    "battery_mv": "mV", "cycle_ms": "ms", "tick_ms": "ms",
}


class ProtocolPage(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        title = QLabel("通信协议")
        title.setObjectName("PageTitle")
        hint = QLabel("上位机与运动主控（STM32F401）通过串口通信；下位机侧可移植 C 实现见 stm32/dart_proto")
        hint.setObjectName("PageHint")
        root.addWidget(title)
        root.addWidget(hint)

        tabs = QTabWidget()
        tabs.addTab(self._overview(), "帧格式")
        tabs.addTab(self._cmds(), "命令")
        tabs.addTab(self._telemetry(), "遥测结构")
        tabs.addTab(self._params(), "参数表")
        tabs.addTab(self._enums(), "状态与动作")
        root.addWidget(tabs, 1)

    # ------------------------------------------------------------------ 页面
    def _overview(self) -> QWidget:
        w = QTextBrowser()
        w.setStyleSheet(
            f"background:{C['panel']}; border:1px solid {C['border_soft']}; border-radius:8px; padding:10px;")
        rows = "".join(
            f"<tr><td style='padding:3px 10px;color:{C['text_dim']}'>{off}</td>"
            f"<td style='padding:3px 10px'>{size}</td><td style='padding:3px 10px'>{name}</td></tr>"
            for off, size, name in [
                (0, 2, "SOF = 0xAA 0x55"), (2, 1, "LEN 负载长度 0~250"),
                (3, 1, "CMD 命令字"), (4, 1, "SEQ 序号 0~255"),
                (5, "LEN", "PAYLOAD 负载"), ("5+LEN", 2, "CRC16 小端"),
            ])
        w.setHtml(f"""
        <div style="font-family:'Microsoft YaHei UI'; color:{C['text']}; font-size:13px; line-height:1.8">
        <h3 style="color:{C['accent']}">一帧的结构</h3>
        <table style="border-collapse:collapse">{rows}</table>
        <h3 style="color:{C['accent']}">校验与字节序</h3>
        <p>CRC16/CCITT-FALSE：poly=0x1021，init=0xFFFF，不反转，xorout=0；校验范围从 LEN 到 PAYLOAD 末尾。<br>
        所有多字节字段为小端；下位机结构体必须 <code>#pragma pack(1)</code>，否则偏移会错。</p>
        <h3 style="color:{C['accent']}">链路参数</h3>
        <p>默认 921600-8-N-1，USB-TTL 直连主控 USART；若使用隔离模块可降到 460800。<br>
        上位机每 100 ms 发一次 HEARTBEAT，超过 1 s 无遥测判定链路丢失；下位机收到心跳超时须立即<br>
        关断负载 MOS（对应赛季规划中“检测到自身离线立即硬件级断电，防止闸门误动作”）。</p>
        <h3 style="color:{C['accent']}">典型交互</h3>
        <p>① 连接 → GET_ALL_PARAMS → 界面同步 60 项参数<br>
        ② 下发 SET_TARGET（目标+距离+Yaw）→ ACTION(蓄力) → 等 telemetry 张力到位 → ACTION(开闸)<br>
        → ACTION(发射) → 收到 SHOT_REPORT → 记录落点 → 冷却 → 自动换弹<br>
        ③ 出错时下位机置 faults 位并进 FAULT，上位机弹事件；CLEAR_FAULT 后回 IDLE</p>
        <h3 style="color:{C['accent']}">下位机实现</h3>
        <p>可移植 C 代码在 <code>stm32/dart_proto/</code>：协议编解码、参数表、状态机与遥测打包均与平台无关，<br>
        只需实现 <code>dart_port_t</code> 中的串口发送、毫秒计时和电机/IO 回调即可移植到 F401 / F407 / H743。</p>
        </div>""")
        return w

    def _cmds(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(10)
        lay.addWidget(self._label("上位机 → 下位机"))
        t1 = self._table(["命令字", "名称", "负载", "说明"], [
            [f"0x{k:02X}", P.CMD_NAMES.get(k, ""), v[0], v[1]] for k, v in HOST_CMDS.items()])
        lay.addWidget(t1, 1)
        lay.addWidget(self._label("下位机 → 上位机"))
        t2 = self._table(["命令字", "名称", "负载", "说明"], [
            [f"0x{k:02X}", P.CMD_NAMES.get(k, ""), v[0], v[1]] for k, v in MCU_CMDS.items()])
        lay.addWidget(t2, 1)
        return w

    def _telemetry(self) -> QWidget:
        rows = []
        for name, typ, off in P.telemetry_layout():
            rows.append([str(off), typ, name, TELE_UNIT.get(name, ""), TELE_DESC.get(name, "")])
        t = self._table(["偏移", "类型", "字段", "量纲", "含义"], rows)
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 8, 0, 0)
        info = QLabel(f"共 {P.TELEMETRY_SIZE} 字节，50 Hz 时约 {P.TELEMETRY_SIZE * 50 * 10 / 1024:.1f} kbps，"
                      f"921600 波特率余量充足")
        info.setObjectName("PageHint")
        lay.addWidget(info)
        lay.addWidget(t, 1)
        return w

    def _params(self) -> QWidget:
        rows = []
        for p in PARAMS:
            rows.append([p.group, str(p.id), p.key, p.name, p.unit, f"{p.default:g}",
                         f"{p.vmin:g} ~ {p.vmax:g}"])
        return self._table(["分组", "ID", "键名", "名称", "单位", "默认", "范围"], rows)

    def _enums(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(10)
        left = self._table(["值", "状态"], [[str(k), v] for k, v in P.STATE_NAMES.items()])
        mid = self._table(["值", "动作"], [[str(k), v] for k, v in P.ACTION_NAMES.items()])
        right = self._table(["位", "故障"], [[str(k), v] for k, v in P.FAULT_NAMES.items()])
        io = self._table(["位", "I/O 信号"], [[str(k), v] for k, v in P.IO_NAMES.items()])
        lay.addWidget(self._label("主状态机"))
        lay.addWidget(left, 1)
        lay.addWidget(self._label("动作码"))
        lay.addWidget(mid, 1)
        lay.addWidget(self._label("故障位 / I/O 位"))
        lay.addWidget(right, 1)
        lay.addWidget(io, 1)
        return w

    # ------------------------------------------------------------------ 工具
    def _label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setStyleSheet(f"color:{C['accent']}; font-weight:600;")
        return lbl

    def _table(self, headers: list[str], rows: list[list[str]]) -> QTableWidget:
        t = QTableWidget(len(rows), len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.verticalHeader().setVisible(False)
        t.setAlternatingRowColors(True)
        t.setEditTriggers(QTableWidget.NoEditTriggers)
        t.setWordWrap(False)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        t.setStyleSheet("font-size:12px;")
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                item = QTableWidgetItem(v)
                if c <= 1:
                    item.setTextAlignment(Qt.AlignCenter)
                t.setItem(r, c, item)
        return t
