"""飞镖上位机通信协议（与下位机 C 端逐字节对齐）。

帧格式
------
    偏移  长度  字段
    0     2     SOF = 0xAA 0x55
    2     1     LEN   负载长度 0..250
    3     1     CMD   命令字
    4     1     SEQ   序号（0..255 循环）
    5     LEN   PAYLOAD
    5+LEN 2     CRC16/CCITT-FALSE，小端，覆盖 LEN..PAYLOAD

    CRC 参数：poly=0x1021 init=0xFFFF refin=false refout=false xorout=0x0000

所有多字节字段均为小端（little-endian）。下位机结构体必须 `#pragma pack(1)`。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Any

SOF0 = 0xAA
SOF1 = 0x55
MAX_PAYLOAD = 250
HEADER_LEN = 5


# --------------------------------------------------------------------------- CRC
def _crc_table() -> list[int]:
    table = []
    for i in range(256):
        crc = i << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
        table.append(crc)
    return table


_CRC_TABLE = _crc_table()


def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc = ((crc << 8) & 0xFFFF) ^ _CRC_TABLE[((crc >> 8) ^ b) & 0xFF]
    return crc


# ------------------------------------------------------------------- 命令字定义
class Cmd:
    """上位机 -> 下位机 0x0x，下位机 -> 上位机 0x8x。"""

    # ---- Host -> MCU
    HEARTBEAT = 0x01
    GET_PARAM = 0x02
    SET_PARAM = 0x03
    GET_ALL_PARAMS = 0x04
    SAVE_PARAMS = 0x05
    LOAD_DEFAULT_PARAMS = 0x06
    ACTION = 0x07
    SET_MODE = 0x08
    AIM = 0x09
    SET_TARGET = 0x0A
    CALIB_POINT = 0x0B
    CALIB_WRITE = 0x0C
    ESTOP = 0x0D
    CLEAR_FAULT = 0x0E
    PING = 0x0F
    SET_TENSION = 0x10
    MOTOR_TEST = 0x11
    VISION_TARGET = 0x12

    # ---- MCU -> Host
    TELEMETRY = 0x80
    PARAM_VALUE = 0x81
    ACK = 0x82
    EVENT = 0x83
    SHOT_REPORT = 0x84
    SELFCHECK = 0x85
    PONG = 0x86
    VERSION = 0x87
    PARAM_LIST_END = 0x88
    DEBUG_TEXT = 0x89


CMD_NAMES: dict[int, str] = {
    Cmd.HEARTBEAT: "心跳",
    Cmd.GET_PARAM: "读参数",
    Cmd.SET_PARAM: "写参数",
    Cmd.GET_ALL_PARAMS: "读全部参数",
    Cmd.SAVE_PARAMS: "参数存Flash",
    Cmd.LOAD_DEFAULT_PARAMS: "恢复默认参数",
    Cmd.ACTION: "动作指令",
    Cmd.SET_MODE: "设置模式",
    Cmd.AIM: "瞄准",
    Cmd.SET_TARGET: "设置目标",
    Cmd.CALIB_POINT: "标定点",
    Cmd.CALIB_WRITE: "下发标定表",
    Cmd.ESTOP: "急停",
    Cmd.CLEAR_FAULT: "清故障",
    Cmd.PING: "延迟探测",
    Cmd.SET_TENSION: "手动拉力",
    Cmd.MOTOR_TEST: "电机测试",
    Cmd.VISION_TARGET: "视觉目标",
    Cmd.TELEMETRY: "遥测",
    Cmd.PARAM_VALUE: "参数值",
    Cmd.ACK: "应答",
    Cmd.EVENT: "事件",
    Cmd.SHOT_REPORT: "发射报告",
    Cmd.SELFCHECK: "自检结果",
    Cmd.PONG: "延迟应答",
    Cmd.VERSION: "版本",
    Cmd.PARAM_LIST_END: "参数读取结束",
    Cmd.DEBUG_TEXT: "调试文本",
}


# --------------------------------------------------------------------- 动作/枚举
class Action:
    SELF_CHECK = 0      # 自检
    ARM_LOCKED = 1      # 准备（待发射锁死）
    GATE_OPEN = 2       # 开闸
    FIRE = 3            # 发射
    GATE_CLOSE = 4      # 关闸
    COOLDOWN = 5        # 冷却
    FEED = 6            # 换弹
    CHARGE = 7          # 蓄力
    RELEASE_TENSION = 8 # 泄力
    HOME = 9            # 回零
    ESTOP = 10          # 急停
    RECOVER = 11        # 解除急停
    ABORT = 12          # 中止任务


ACTION_NAMES = {
    Action.SELF_CHECK: "自检",
    Action.ARM_LOCKED: "准备(锁死)",
    Action.GATE_OPEN: "开闸",
    Action.FIRE: "发射",
    Action.GATE_CLOSE: "关闸",
    Action.COOLDOWN: "冷却",
    Action.FEED: "换弹",
    Action.CHARGE: "蓄力",
    Action.RELEASE_TENSION: "泄力",
    Action.HOME: "回零",
    Action.ESTOP: "急停",
    Action.RECOVER: "解除急停",
    Action.ABORT: "中止任务",
}


class State:
    """下位机主状态机，与赛季规划中“自检-准备-开闸-发射-关闸-冷却”时序一致。"""

    BOOT = 0
    SELF_CHECK = 1
    IDLE = 2
    ARMING = 3
    READY_LOCKED = 4
    GATE_OPEN = 5
    FIRING = 6
    GATE_CLOSE = 7
    COOLDOWN = 8
    FEEDING = 9
    FAULT = 10
    ESTOP = 11
    CALIB = 12
    MANUAL = 13


STATE_NAMES = {
    State.BOOT: "上电启动",
    State.SELF_CHECK: "自检中",
    State.IDLE: "待机",
    State.ARMING: "蓄力中",
    State.READY_LOCKED: "待发射(锁死)",
    State.GATE_OPEN: "开闸",
    State.FIRING: "发射中",
    State.GATE_CLOSE: "关闸",
    State.COOLDOWN: "冷却",
    State.FEEDING: "换弹中",
    State.FAULT: "故障",
    State.ESTOP: "急停",
    State.CALIB: "标定中",
    State.MANUAL: "手动调试",
}

STATE_COLORS = {
    State.BOOT: "#8b95a5",
    State.SELF_CHECK: "#4c9aff",
    State.IDLE: "#8b95a5",
    State.ARMING: "#f5a623",
    State.READY_LOCKED: "#f5a623",
    State.GATE_OPEN: "#4c9aff",
    State.FIRING: "#e5484d",
    State.GATE_CLOSE: "#4c9aff",
    State.COOLDOWN: "#9b7bf5",
    State.FEEDING: "#22c55e",
    State.FAULT: "#e5484d",
    State.ESTOP: "#ff2d55",
    State.CALIB: "#22c55e",
    State.MANUAL: "#12b5cb",
}

# 自动发射时序链（用于界面流程指示）
AUTO_SEQUENCE = [
    State.SELF_CHECK, State.READY_LOCKED, State.GATE_OPEN,
    State.FIRING, State.GATE_CLOSE, State.COOLDOWN,
]


class Mode:
    MANUAL = 0
    SEMI_AUTO = 1
    AUTO = 2
    DEBUG = 3


MODE_NAMES = {
    Mode.MANUAL: "手动",
    Mode.SEMI_AUTO: "半自动",
    Mode.AUTO: "全自动",
    Mode.DEBUG: "调试",
}


class Fault:
    OVERCURRENT = 0        # 储能电机过流
    OVERTEMP = 1           # 电机/驱动过温
    LOW_VOLTAGE = 2        # 电池低压
    ARM_TIMEOUT = 3        # 满弓超时
    FEED_JAM = 4           # 卡弹 / 换弹超时
    RELEASE_FAIL = 5       # 撒放失败
    ENCODER_ERR = 6        # 编码器异常
    ESTOP_TRIGGERED = 7    # 急停触发
    VISION_LOST = 8        # 视觉目标丢失
    PARAM_CRC = 9          # 参数区 CRC 错误
    CAN_BUS = 10           # CAN 总线错误
    LIMIT_CONFLICT = 11    # 限位冲突
    TRIGGER_OFFLINE = 12   # 镖体触发装置离线
    SELFCHECK_FAIL = 13    # 自检未通过


FAULT_NAMES = {
    Fault.OVERCURRENT: "储能电机过流",
    Fault.OVERTEMP: "电机过温",
    Fault.LOW_VOLTAGE: "电池低压",
    Fault.ARM_TIMEOUT: "满弓超时",
    Fault.FEED_JAM: "卡弹/换弹超时",
    Fault.RELEASE_FAIL: "撒放失败",
    Fault.ENCODER_ERR: "编码器异常",
    Fault.ESTOP_TRIGGERED: "急停已触发",
    Fault.VISION_LOST: "视觉目标丢失",
    Fault.PARAM_CRC: "参数区CRC错误",
    Fault.CAN_BUS: "CAN总线错误",
    Fault.LIMIT_CONFLICT: "限位信号冲突",
    Fault.TRIGGER_OFFLINE: "触发装置离线",
    Fault.SELFCHECK_FAIL: "自检未通过",
}


class IoBit:
    GATE_OPEN_LS = 0
    GATE_CLOSE_LS = 1
    BOW_FULL = 2
    RELEASE_READY = 3
    FEED_INDEX = 4
    ARM_OUT = 5
    ARM_IN = 6
    MAGNET_ON = 7
    TRIGGER_ONLINE = 8
    LOW_BATT_LED = 9
    ESTOP_BTN = 10
    LOAD_MOS = 11
    VISION_LINK = 12


IO_NAMES = {
    IoBit.GATE_OPEN_LS: "闸门开限位",
    IoBit.GATE_CLOSE_LS: "闸门关限位",
    IoBit.BOW_FULL: "满弓到位",
    IoBit.RELEASE_READY: "撒放器就位",
    IoBit.FEED_INDEX: "转盘到位",
    IoBit.ARM_OUT: "换弹臂伸出到位",
    IoBit.ARM_IN: "换弹臂收回到位",
    IoBit.MAGNET_ON: "磁吸通电",
    IoBit.TRIGGER_ONLINE: "触发装置在线",
    IoBit.LOW_BATT_LED: "低电指示",
    IoBit.ESTOP_BTN: "急停按钮",
    IoBit.LOAD_MOS: "负载MOS导通",
    IoBit.VISION_LINK: "视觉链路在线",
}


class Target:
    SENTRY_POST = 0   # 前哨站（16 m）
    BASE = 1          # 基地（25.6 m）
    MANUAL = 2        # 自定义距离


TARGET_NAMES = {Target.SENTRY_POST: "前哨站", Target.BASE: "基地", Target.MANUAL: "自定义"}

# 自检项位定义，与 SELFCHECK 帧的 passed/failed 掩码对应
SELFCHECK_ITEMS: list[tuple[int, str, str]] = [
    (0, "通信链路", "上位机 <-> 运动主控收发正常"),
    (1, "电池电压", "高于低压告警阈值"),
    (2, "储能电机", "M8010 在线、编码器反馈有效"),
    (3, "Yaw 电机", "2006 在线、零位与限位正常"),
    (4, "转盘电机", "6020 在线、镖位索引正常"),
    (5, "限位信号", "闸门开/关限位状态不冲突"),
    (6, "触发装置", "镖体触发板串口在线"),
    (7, "参数 CRC", "Flash 参数区校验通过"),
    (8, "视觉链路", "STM32H7 视觉板回传正常"),
    (9, "急停释放", "急停按钮未被按下"),
    (10, "镖位余量", "转盘内剩余飞镖 ≥ 1"),
    (11, "标定表", "已写入有效标定版本"),
]


# ------------------------------------------------------------------- 遥测结构体
# 与 C 端 dart_telemetry_t 完全一致（44 字节，pack(1)）
TELEMETRY_FIELDS: list[tuple[str, str]] = [
    ("tick_ms", "<I"),
    ("state", "<B"),
    ("mode", "<B"),
    ("faults", "<H"),
    ("yaw_mdeg", "<i"),
    ("yaw_target_mdeg", "<i"),
    ("roll_mdeg", "<h"),
    ("pitch_mdeg", "<h"),
    ("tension_ckg", "<H"),
    ("tension_target_ckg", "<H"),
    ("m8010_cur_ca", "<h"),
    ("yaw_cur_ca", "<h"),
    ("feed_cur_ca", "<h"),
    ("m8010_temp", "<b"),
    ("yaw_temp", "<b"),
    ("feed_temp", "<b"),
    ("resv0", "<B"),
    ("darts_left", "<B"),
    ("shots", "<B"),
    ("battery_mv", "<H"),
    ("io_bits", "<H"),
    ("shot_id", "<H"),
    ("cycle_ms", "<H"),
]

TELEMETRY_FMT = "<" + "".join(f for _, f in TELEMETRY_FIELDS).replace("<", "")
TELEMETRY_SIZE = struct.calcsize(TELEMETRY_FMT)
_TELEMETRY_NAMES = [n for n, _ in TELEMETRY_FIELDS]


def telemetry_layout() -> list[tuple[str, str, int]]:
    """返回 (字段, 类型, 偏移) 便于生成 C 结构体与文档。"""
    out, off = [], 0
    for name, fmt in TELEMETRY_FIELDS:
        size = struct.calcsize(fmt)
        out.append((name, fmt.strip("<"), off))
        off += size
    return out


def pack_telemetry(values: dict[str, Any]) -> bytes:
    return struct.pack(TELEMETRY_FMT, *[values.get(n, 0) for n in _TELEMETRY_NAMES])


def unpack_telemetry(payload: bytes) -> dict[str, Any]:
    if len(payload) < TELEMETRY_SIZE:
        raise ValueError(f"遥测帧长度不足: {len(payload)} < {TELEMETRY_SIZE}")
    vals = struct.unpack_from(TELEMETRY_FMT, payload, 0)
    return dict(zip(_TELEMETRY_NAMES, vals))


# --------------------------------------------------------------------- 帧编解码
@dataclass
class Frame:
    cmd: int
    seq: int
    payload: bytes = b""
    ts: float = 0.0
    direction: str = "rx"   # rx = 下位机->上位机, tx = 上位机->下位机
    valid: bool = True
    note: str = ""

    @property
    def cmd_name(self) -> str:
        return CMD_NAMES.get(self.cmd, f"0x{self.cmd:02X}")

    @property
    def hex(self) -> str:
        return self.payload.hex(" ").upper()

    def to_bytes(self) -> bytes:
        body = bytes([len(self.payload) & 0xFF, self.cmd & 0xFF, self.seq & 0xFF]) + self.payload
        crc = crc16(body)
        return bytes([SOF0, SOF1]) + body + struct.pack("<H", crc)


class FrameParser:
    """流式解帧，处理粘包/半包/噪声字节，统计错误。"""

    def __init__(self) -> None:
        self._buf = bytearray()
        self.crc_errors = 0
        self.overflow_errors = 0
        self.dropped_bytes = 0

    def reset(self) -> None:
        self._buf.clear()

    def feed(self, data: bytes) -> list[Frame]:
        self._buf.extend(data)
        frames: list[Frame] = []
        while True:
            # 找帧头
            idx = self._buf.find(bytes([SOF0, SOF1]))
            if idx < 0:
                # 保留最后 1 字节，可能是半个帧头
                if len(self._buf) > 1:
                    self.dropped_bytes += len(self._buf) - 1
                    del self._buf[: len(self._buf) - 1]
                break
            if idx > 0:
                self.dropped_bytes += idx
                del self._buf[:idx]
            if len(self._buf) < HEADER_LEN + 2:
                break
            length = self._buf[2]
            if length > MAX_PAYLOAD:
                self.overflow_errors += 1
                del self._buf[:2]
                continue
            total = HEADER_LEN + length + 2
            if len(self._buf) < total:
                break
            body = bytes(self._buf[2:HEADER_LEN + length])
            crc_rx = struct.unpack_from("<H", self._buf, HEADER_LEN + length)[0]
            if crc16(body) != crc_rx:
                self.crc_errors += 1
                del self._buf[:2]   # 跳过伪帧头重新同步
                continue
            frames.append(Frame(cmd=self._buf[3], seq=self._buf[4], payload=body[3:]))
            del self._buf[:total]
        return frames


# ------------------------------------------------------------- 负载编解码小工具
def pack_u8(v: int) -> bytes:
    return struct.pack("<B", v & 0xFF)


def pack_u16(v: int) -> bytes:
    return struct.pack("<H", v & 0xFFFF)


def pack_i32(v: int) -> bytes:
    return struct.pack("<i", int(v))


def pack_f32(v: float) -> bytes:
    return struct.pack("<f", float(v))


def pack_param_set(param_id: int, value: float) -> bytes:
    return struct.pack("<Hf", param_id, float(value))


def pack_action(action: int, arg: int = 0) -> bytes:
    return struct.pack("<BH", action & 0xFF, arg & 0xFFFF)


def pack_aim(yaw_mdeg: int, offset_mdeg: int) -> bytes:
    return struct.pack("<ih", int(yaw_mdeg), int(offset_mdeg))


def pack_target(target_type: int, distance_cm: int, yaw_mdeg: int) -> bytes:
    return struct.pack("<BHi", target_type & 0xFF, distance_cm & 0xFFFF, int(yaw_mdeg))


def pack_vision(valid: bool, yaw_mdeg: int, pitch_mdeg: int, dist_cm: int) -> bytes:
    return struct.pack("<Bihi", 1 if valid else 0, int(yaw_mdeg), int(pitch_mdeg), int(dist_cm))


def pack_motor_test(motor_id: int, value: float, duration_ms: int) -> bytes:
    return struct.pack("<BfH", motor_id & 0xFF, float(value), duration_ms & 0xFFFF)


@dataclass
class AckInfo:
    acked_cmd: int = 0
    acked_seq: int = 0
    code: int = 0
    detail: int = 0

    @property
    def ok(self) -> bool:
        return self.code == 0


@dataclass
class EventInfo:
    level: int = 0
    code: int = 0
    text: str = ""


@dataclass
class ShotReport:
    shot_id: int = 0
    distance_cm: int = 0
    tension_kg: float = 0.0
    yaw_mdeg: int = 0
    off_x_mm: int = 0
    off_y_mm: int = 0
    hit: bool = False
    darts_left: int = 0
    ts: float = 0.0


def unpack_ack(payload: bytes) -> AckInfo:
    if len(payload) >= 5:
        c, s, code, detail = struct.unpack_from("<BBBH", payload)
        return AckInfo(c, s, code, detail)
    if len(payload) >= 3:
        c, s, code = struct.unpack_from("<BBB", payload)
        return AckInfo(c, s, code, 0)
    return AckInfo()


def unpack_event(payload: bytes) -> EventInfo:
    if len(payload) < 3:
        return EventInfo()
    level, code = struct.unpack_from("<BH", payload)
    text = payload[3:].decode("utf-8", errors="replace")
    return EventInfo(level, code, text)


def unpack_shot(payload: bytes) -> ShotReport:
    if len(payload) < 18:
        raise ValueError("发射报告长度不足")
    sid, dist, ten, yaw, ox, oy, hit, left = struct.unpack_from("<HHfihhBB", payload)
    return ShotReport(sid, dist, ten, yaw, ox, oy, bool(hit), left)


def unpack_param_value(payload: bytes) -> tuple[int, float]:
    if len(payload) < 6:
        raise ValueError("参数帧长度不足")
    pid, val = struct.unpack_from("<Hf", payload)
    return pid, val


def pack_calib_write(points: list[tuple[float, float]], k: float, b: float, quad: float = 0.0) -> bytes:
    """标定表负载布局：

    u16 点数 | f32 k | f32 b | f32 二次项 | u8 flags | N * (u16 距离cm, f32 拉力kg)
    """
    out = bytearray(struct.pack("<HfffB", len(points), k, b, quad, 0))
    for dist_m, tension in points:
        out += struct.pack("<Hf", int(round(dist_m * 100)), tension)
    return bytes(out)


def unpack_calib_write(payload: bytes) -> tuple[list[tuple[float, float]], float, float, float]:
    if len(payload) < 15:
        raise ValueError("标定表长度不足")
    n, k, b, quad, _flags = struct.unpack_from("<HfffB", payload)
    pts = []
    off = 15
    for _ in range(n):
        if off + 6 > len(payload):
            break
        d, t = struct.unpack_from("<Hf", payload, off)
        pts.append((d / 100.0, t))
        off += 6
    return pts, k, b, quad


def pack_calib_point(shot_id: int, distance_m: float, off_mm: float) -> bytes:
    return struct.pack("<HHf", shot_id & 0xFFFF, int(round(distance_m * 100)) & 0xFFFF, off_mm)
