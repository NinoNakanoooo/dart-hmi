"""会话回放：按录制时的时间轴把帧重新注入控制器。

回放不走网络、不碰串口，只复用 Controller 的解析路径（`inject_frames`），
所以界面上的状态机、波形、发射记录表现与现场完全一致，便于离线复现故障。
"""
from __future__ import annotations

import time
from bisect import bisect_left
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from ..core.recording import RecordingInfo, load_recording


class ReplayPlayer(QObject):
    """定时器驱动的帧调度器；支持倍速、暂停与拖动进度。"""

    frames_due = Signal(list)            # list[P.Frame]
    progress = Signal(float, float)      # 已播放秒, 总时长
    state_changed = Signal(bool)         # True = 正在播放
    finished = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.info: RecordingInfo | None = None
        self.speed = 1.0
        self._frames = []
        self._times: list[float] = []
        self._idx = 0
        self._clock = 0.0
        self._duration = 0.0
        self._last_tick = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(20)
        self._timer.timeout.connect(self._tick)

    # ------------------------------------------------------------------ 状态
    @property
    def loaded(self) -> bool:
        return bool(self._frames)

    @property
    def playing(self) -> bool:
        return self._timer.isActive()

    @property
    def duration(self) -> float:
        return self._duration

    @property
    def clock(self) -> float:
        return self._clock

    # ------------------------------------------------------------------ 载入
    def load(self, path: str | Path) -> RecordingInfo:
        info, frames = load_recording(path)
        self.info = info
        self._frames = frames
        self._times = [f.t for f in frames]
        self._idx = 0
        self._clock = 0.0
        self._duration = info.duration
        self.progress.emit(0.0, self._duration)
        return info

    # ------------------------------------------------------------------ 控制
    def play(self) -> None:
        if not self._frames:
            return
        if self._idx >= len(self._frames):
            self.seek(0.0)
        self._last_tick = time.monotonic()
        self._timer.start()
        self.state_changed.emit(True)

    def pause(self) -> None:
        if self._timer.isActive():
            self._timer.stop()
            self.state_changed.emit(False)

    def stop(self) -> None:
        self.pause()
        self.seek(0.0)

    def seek(self, seconds: float) -> None:
        self._clock = max(0.0, min(self._duration, float(seconds)))
        self._idx = bisect_left(self._times, self._clock)
        self.progress.emit(self._clock, self._duration)

    def seek_fraction(self, frac: float) -> None:
        self.seek(max(0.0, min(1.0, frac)) * self._duration)

    # ------------------------------------------------------------------ 调度
    def _tick(self) -> None:
        now = time.monotonic()
        dt = min(0.25, max(0.0, now - self._last_tick))
        self._last_tick = now
        self._clock = min(self._duration, self._clock + dt * self.speed)

        due = []
        wall = time.time()
        while self._idx < len(self._frames) and self._times[self._idx] <= self._clock:
            rec = self._frames[self._idx]
            # 保留帧间相对时间，监视页的时间列看起来与现场一致
            due.append(rec.to_frame(wall - (self._clock - rec.t)))
            self._idx += 1
            if len(due) >= 400:          # 倍速下防止单次事件循环被拖爆
                break
        if due:
            self.frames_due.emit(due)
        self.progress.emit(self._clock, self._duration)

        if self._idx >= len(self._frames) and self._clock >= self._duration - 1e-9:
            self.pause()
            self.finished.emit()
