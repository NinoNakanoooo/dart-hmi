"""数据模型：遥测缓存、波形环形缓冲、发射记录与统计。"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

import numpy as np

from . import protocol as P

# 内部时间轴统一用 time.monotonic()：不会被用户改系统时间或 NTP 校时打乱，
# 波形窗口、超时判断都依赖它的单调性。展示给用户时才换算成墙钟。
_WALL_OFFSET = time.time() - time.monotonic()


def wall_time(ts: float) -> float:
    """把 monotonic 时间戳换算为墙钟时间（epoch 秒）。"""
    return ts + _WALL_OFFSET


# --------------------------------------------------------------------- 遥测快照
@dataclass
class Telemetry:
    tick_ms: int = 0
    state: int = P.State.BOOT
    mode: int = P.Mode.AUTO
    faults: int = 0
    yaw_mdeg: int = 0
    yaw_target_mdeg: int = 0
    roll_mdeg: int = 0
    pitch_mdeg: int = 0
    tension_ckg: int = 0
    tension_target_ckg: int = 0
    m8010_cur_ca: int = 0
    yaw_cur_ca: int = 0
    feed_cur_ca: int = 0
    m8010_temp: int = 0
    yaw_temp: int = 0
    feed_temp: int = 0
    darts_left: int = 0
    shots: int = 0
    battery_mv: int = 0
    io_bits: int = 0
    shot_id: int = 0
    cycle_ms: int = 0
    ts: float = field(default_factory=time.monotonic)

    # ---- 便捷属性
    @property
    def yaw(self) -> float:
        return self.yaw_mdeg / 1000.0

    @property
    def yaw_target(self) -> float:
        return self.yaw_target_mdeg / 1000.0

    @property
    def yaw_err(self) -> float:
        return self.yaw - self.yaw_target

    @property
    def tension(self) -> float:
        return self.tension_ckg / 100.0

    @property
    def tension_target(self) -> float:
        return self.tension_target_ckg / 100.0

    @property
    def voltage(self) -> float:
        return self.battery_mv / 1000.0

    @property
    def state_name(self) -> str:
        return P.STATE_NAMES.get(self.state, f"未知({self.state})")

    def io(self, bit: int) -> bool:
        return bool(self.io_bits & (1 << bit))

    def fault_bits(self) -> list[int]:
        return [b for b in range(16) if self.faults & (1 << b)]

    def fault_names(self) -> list[str]:
        return [P.FAULT_NAMES.get(b, f"故障{b}") for b in self.fault_bits()]

    @classmethod
    def from_dict(cls, d: dict) -> "Telemetry":
        keys = {f for f in cls.__dataclass_fields__ if f != "ts"}
        return cls(**{k: v for k, v in d.items() if k in keys})


# ------------------------------------------------------------------ 波形通道表
WAVE_CHANNELS: dict[str, tuple[str, str, str]] = {
    # key: (显示名, 单位, 颜色)
    "yaw": ("Yaw 实际", "°", "#4c9aff"),
    "yaw_target": ("Yaw 目标", "°", "#8b95a5"),
    "yaw_err": ("Yaw 误差", "°", "#f5a623"),
    "tension": ("拉力", "kg", "#22c55e"),
    "tension_target": ("目标拉力", "kg", "#14532d"),
    "cur_m8010": ("M8010 电流", "A", "#e5484d"),
    "cur_yaw": ("Yaw 电流", "A", "#9b7bf5"),
    "cur_feed": ("转盘电流", "A", "#12b5cb"),
    "temp_m8010": ("M8010 温度", "°C", "#ff8a3d"),
    "battery": ("电池电压", "V", "#d4b106"),
    "cycle": ("换弹周期", "ms", "#a3a3a3"),
}


class WaveBuffer:
    """定长环形缓冲，50Hz 下可存 20 分钟。"""

    def __init__(self, capacity: int = 60_000) -> None:
        self.capacity = capacity
        self.t = np.zeros(capacity, dtype=np.float64)
        self.data = {k: np.zeros(capacity, dtype=np.float32) for k in WAVE_CHANNELS}
        self.head = 0
        self.count = 0

    def clear(self) -> None:
        self.head = 0
        self.count = 0

    def append(self, t: float, tm: Telemetry) -> None:
        i = self.head
        self.t[i] = t
        d = self.data
        d["yaw"][i] = tm.yaw
        d["yaw_target"][i] = tm.yaw_target
        d["yaw_err"][i] = tm.yaw_err
        d["tension"][i] = tm.tension
        d["tension_target"][i] = tm.tension_target
        d["cur_m8010"][i] = tm.m8010_cur_ca / 100.0
        d["cur_yaw"][i] = tm.yaw_cur_ca / 100.0
        d["cur_feed"][i] = tm.feed_cur_ca / 100.0
        d["temp_m8010"][i] = tm.m8010_temp
        d["battery"][i] = tm.voltage
        d["cycle"][i] = tm.cycle_ms
        self.head = (i + 1) % self.capacity
        self.count = min(self.count + 1, self.capacity)

    def _ordered(self) -> np.ndarray:
        if self.count < self.capacity:
            return np.arange(self.count)
        return (self.head + np.arange(self.capacity)) % self.capacity

    def series(self, channel: str, window_s: float | None = None) -> tuple[np.ndarray, np.ndarray]:
        if self.count == 0:
            return np.empty(0), np.empty(0)
        idx = self._ordered()
        tt = self.t[idx]
        yy = self.data[channel][idx]
        if window_s and len(tt):
            t_end = tt[-1]
            mask = tt >= (t_end - window_s)
            return tt[mask], yy[mask]
        return tt, yy

    def sample_rate(self) -> float:
        if self.count < 10:
            return 0.0
        tt, _ = self.series("yaw", 2.0)
        if len(tt) < 2:
            return 0.0
        span = tt[-1] - tt[0]
        return (len(tt) - 1) / span if span > 0 else 0.0


# ---------------------------------------------------------------------- 发射记录
@dataclass
class ShotRecord:
    ts: float
    shot_id: int
    distance_m: float
    tension_kg: float
    yaw_deg: float
    off_x_mm: int
    off_y_mm: int
    hit: bool
    darts_left: int
    note: str = ""

    @property
    def offset_mm(self) -> float:
        return math.hypot(self.off_x_mm, self.off_y_mm)

    @property
    def time_str(self) -> str:
        return time.strftime("%H:%M:%S", time.localtime(wall_time(self.ts)))


@dataclass
class EventRecord:
    ts: float
    level: int
    code: int
    text: str

    @property
    def time_str(self) -> str:
        return time.strftime("%H:%M:%S", time.localtime(wall_time(self.ts)))

    @property
    def level_name(self) -> str:
        return {0: "调试", 1: "信息", 2: "警告", 3: "错误"}.get(self.level, "信息")


class SessionData:
    """一次连接期间产生的全部记录与统计。"""

    GROUP_SIZE = 4
    REQUIRED_HITS = 3          # 4 发至少 3 中 = 75%

    def __init__(self) -> None:
        self.shots: list[ShotRecord] = []
        self.events: list[EventRecord] = []
        self.shot_marks: list[tuple[float, int]] = []    # (时间戳, 环数) 用于波形标记
        self.t0 = time.monotonic()

    def clear(self) -> None:
        self.shots.clear()
        self.events.clear()
        self.shot_marks.clear()
        self.t0 = time.monotonic()

    def add_shot(self, r: ShotRecord) -> None:
        self.shots.append(r)
        self.shot_marks.append((r.ts, r.shot_id))

    def add_event(self, e: EventRecord) -> None:
        self.events.append(e)

    # ---------------------------------------------------------------- 统计
    @property
    def total(self) -> int:
        return len(self.shots)

    @property
    def hits(self) -> int:
        return sum(1 for s in self.shots if s.hit)

    @property
    def hit_rate(self) -> float:
        return (self.hits / self.total * 100.0) if self.total else 0.0

    def groups(self) -> list[dict]:
        out = []
        for i in range(0, len(self.shots), self.GROUP_SIZE):
            chunk = self.shots[i:i + self.GROUP_SIZE]
            h = sum(1 for s in chunk if s.hit)
            out.append({
                "index": i // self.GROUP_SIZE + 1,
                "shots": len(chunk),
                "hits": h,
                "rate": h / len(chunk) * 100.0 if chunk else 0.0,
                "passed": h >= self.REQUIRED_HITS and len(chunk) == self.GROUP_SIZE,
                "complete": len(chunk) == self.GROUP_SIZE,
            })
        return out

    def passed_groups(self) -> tuple[int, int]:
        gs = [g for g in self.groups() if g["complete"]]
        return sum(1 for g in gs if g["passed"]), len(gs)

    def dispersion_mm(self) -> float:
        """最近一组完整 4 发的最大偏移半径，用于对照“一块装甲板”验收。"""
        if len(self.shots) < 2:
            return 0.0
        chunk = self.shots[-self.GROUP_SIZE:]
        cx = sum(s.off_x_mm for s in chunk) / len(chunk)
        cy = sum(s.off_y_mm for s in chunk) / len(chunk)
        return max(math.hypot(s.off_x_mm - cx, s.off_y_mm - cy) for s in chunk)

    def last_shot(self) -> ShotRecord | None:
        return self.shots[-1] if self.shots else None
