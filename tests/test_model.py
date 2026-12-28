"""时间与显示口径单测：内部单调时钟到墙钟的换算。"""
from __future__ import annotations

import time

from dart_hmi.core.model import EventRecord, wall_time


def test_wall_time_maps_monotonic_to_epoch():
    """内部 ts 是 monotonic，展示前必须换算；否则界面会显示 1970 年。"""
    now = time.monotonic()
    assert abs(wall_time(now) - time.time()) < 2.0


def test_wall_time_preserves_intervals():
    base = time.monotonic()
    assert wall_time(base + 1.5) - wall_time(base) == 1.5


def test_event_time_str_uses_wall_clock():
    ts = time.monotonic()
    text = EventRecord(ts, 1, 0, "x").time_str
    assert 8 <= len(text) <= 12
    hh, mm, ss = (int(v) for v in text.split(":"))
    now = time.localtime()
    assert (hh, mm) == (now.tm_hour, now.tm_min) or abs(hh * 60 + mm - now.tm_hour * 60 - now.tm_min) <= 1
    assert 0 <= ss < 60
