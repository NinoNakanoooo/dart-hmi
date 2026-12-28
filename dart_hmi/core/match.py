"""赛场场景模型：比赛计时、飞镖窗口、战术阶段与命中收益。

数值来源：
  * 场地 28 m × 15 m、7 分钟比赛时长 —— RMUC 赛制
  * 前哨站 1000 血 / 基地 10000 血、16 m 与 25.6 m 打击距离、每局 4 发镖、
    两个飞镖窗口 —— 本队 27 赛季规划中依据官方规则整理的数据
  * 飞镖系统 1 台发射器 + 4 发镖、由指挥手控制、基地禁区对飞镖开放（官方答疑）、
    可被空中系统拦截 —— RoboMaster 2027 规则手册与官方答疑
窗口的具体开启时刻每个赛季不同，这里做成可配置项，赛前按官方通告填入。
"""
from __future__ import annotations

from dataclasses import dataclass

FIELD_LEN_M = 28.0
FIELD_WIDTH_M = 15.0
MATCH_DURATION_S = 420.0          # 7 分钟

# 己方发射位到目标的标准距离（米），与标定页共用
TARGET_DISTANCE = {"前哨站": 16.0, "基地": 25.6}

PHASES = [
    ("准备期", 0.0, 0.0, "标定距离与 Roll 偏移，确认参数与镖数"),
    ("前期", 0.0, 30.0, "一发机械镖摧毁前哨站（1000 血），优先保证命中"),
    ("中期", 30.0, 240.0, "命中基地目标：削血 / 打断增益 / 创造地面进攻窗口"),
    ("后期", 240.0, 420.0, "开甲与补刀，配合地面兵种终结比赛"),
]


@dataclass
class Window:
    start_s: float
    end_s: float

    @property
    def label(self) -> str:
        return f"{fmt_time(self.start_s)}–{fmt_time(self.end_s)}"


def fmt_time(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


class MatchClock:
    """比赛计时：外部每 200 ms 调用 tick(dt)，不依赖 Qt。"""

    def __init__(self) -> None:
        self.duration = MATCH_DURATION_S
        self.elapsed = 0.0
        self.running = False
        self.windows: list[Window] = [Window(30, 180), Window(210, 420)]

    # ------------------------------------------------------------------ 控制
    def start(self) -> None:
        self.running = True

    def pause(self) -> None:
        self.running = False

    def reset(self) -> None:
        self.elapsed = 0.0
        self.running = False

    def tick(self, dt: float) -> None:
        if self.running:
            self.elapsed = min(self.duration, self.elapsed + dt)

    # ------------------------------------------------------------------ 状态
    @property
    def remaining(self) -> float:
        return max(0.0, self.duration - self.elapsed)

    @property
    def finished(self) -> bool:
        return self.elapsed >= self.duration

    @property
    def phase(self) -> tuple[str, float, float, str]:
        current = PHASES[0]
        for item in PHASES:
            if self.elapsed >= item[1]:
                current = item
        return current

    def window_index(self) -> int:
        """当前处于第几个窗口（1 起），不在窗口内返回 0。"""
        for i, w in enumerate(self.windows, start=1):
            if w.start_s <= self.elapsed < w.end_s:
                return i
        return 0

    def window_open(self) -> bool:
        return self.window_index() > 0

    def next_window(self) -> Window | None:
        for w in self.windows:
            if self.elapsed < w.start_s:
                return w
        return None

    def current_window(self) -> Window | None:
        idx = self.window_index()
        return self.windows[idx - 1] if idx else None

    # ------------------------------------------------------------- 窗口剩余
    def window_remaining(self) -> float:
        w = self.current_window()
        return max(0.0, w.end_s - self.elapsed) if w else 0.0

    def until_next_window(self) -> float:
        w = self.next_window()
        return max(0.0, w.start_s - self.elapsed) if w else 0.0


# --------------------------------------------------------------------- 收益说明
HIT_EFFECTS = [
    ("命中前哨站", "前哨站 1000 血，一发有效命中即摧毁；对应增益点失效 30 s"),
    ("命中基地（随机移动目标）", "敌方存活地面机器人按血量上限 20% / 50% 扣血；"
                          "敌方操作界面遮挡 10 s；地形跨越与能量机关增益失效；己方存活步兵获得经验"),
    ("命中基地或前哨站", "对应增益点失效 30 s，可打断对方补给与持续作战"),
    ("开甲", "任意一发移动目标有效命中即展开基地护甲，为地面火力创造输出条件"),
]

SCENE_NOTES = [
    "飞镖系统 = 1 台发射器 + 4 发镖，指挥手可操控；本上位机即官方允许的 1 台自定义终端。",
    "基地禁区对飞镖开放（官方答疑），但敌方空中系统可主动迎击拦截弹道，发射前需确认空域。",
    "增益点：制高点、隧道（地形跨越）、补给区，命中对应目标后会失效 30 s。",
    "每局 4 发镖需在两个窗口内打完；验收要求 30 s 内稳定发射 2 发不卡弹。",
]

TACTIC_HINTS = {
    "准备期": [
        "标定 16 m 与 25.6 m 两个距离的拉力，写入标定表",
        "确认电压 > 15.0 V、4 发镖到位、急停释放",
    ],
    "前期": [
        "开局 30 s 内完成前哨站打击，优先级最高",
        "机械镖保底：制导异常时仍要能一发命中",
    ],
    "中期": [
        "对方拿到增益时，用飞镖打断其推进",
        "己方进攻前先削弱守点力量，再组织地面进入",
    ],
    "后期": [
        "任意一发有效命中即可开甲，为地面火力创造输出",
        "剩余镖数不足时保留 1 发用于补刀",
    ],
}
