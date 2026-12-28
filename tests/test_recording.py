"""录制/回放数据层单测：落盘格式、异常行容错、时间轴排序、往返一致性。"""
from __future__ import annotations

import json

import pytest

from dart_hmi.core import protocol as P
from dart_hmi.core.recording import (
    FORMAT,
    SUFFIX,
    SessionRecorder,
    load_recording,
)


def frames() -> list[P.Frame]:
    return [
        P.Frame(P.Cmd.TELEMETRY, 1, P.pack_telemetry({"state": P.State.IDLE})),
        P.Frame(P.Cmd.TELEMETRY, 2, P.pack_telemetry({"state": P.State.ARMING})),
        P.Frame(P.Cmd.ACK, 3, b"\x03\x02\x00\x00\x00", direction="tx"),
    ]


def test_record_and_reload_roundtrip(tmp_path):
    rec = SessionRecorder(tmp_path)
    path = rec.start(note="单测")
    assert path.exists() and path.suffix == ".jsonl"
    assert path.name.endswith(SUFFIX)
    for f in frames():
        rec.append(f)
    assert rec.frames == 3
    assert rec.active
    closed = rec.stop()
    assert closed == path and not rec.active

    info, loaded = load_recording(path)
    assert info.frames == 3 and info.skipped == 0
    assert info.note == "单测"
    assert [f.cmd for f in loaded] == [P.Cmd.TELEMETRY, P.Cmd.TELEMETRY, P.Cmd.ACK]
    assert [f.direction for f in loaded] == ["rx", "rx", "tx"]
    assert P.unpack_telemetry(loaded[1].payload)["state"] == P.State.ARMING
    assert all(a.t <= b.t for a, b in zip(loaded, loaded[1:]))


def test_header_is_documented_json(tmp_path):
    rec = SessionRecorder(tmp_path)
    path = rec.start(note="header")
    rec.stop()
    header = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert header["format"] == FORMAT
    assert header["version"] == 1
    assert header["note"] == "header"
    assert header["created"] > 1e9


def test_appending_when_idle_is_noop(tmp_path):
    rec = SessionRecorder(tmp_path)
    rec.append(frames()[0])
    assert rec.frames == 0
    assert rec.stop() is None


def test_restart_creates_new_file(tmp_path):
    rec = SessionRecorder(tmp_path)
    first = rec.start()
    rec.append(frames()[0])
    second = rec.start()
    assert second != first
    assert rec.frames == 0
    rec.stop()


def test_truncated_and_bad_lines_are_skipped(tmp_path):
    rec = SessionRecorder(tmp_path)
    path = rec.start()
    for f in frames():
        rec.append(f)
    rec.stop()

    text = path.read_text(encoding="utf-8").rstrip("\n")
    path.write_text(text + "\n{broken json\n" + '{"t": 9}\n', encoding="utf-8")

    info, loaded = load_recording(path)
    assert info.frames == 3
    assert info.skipped == 2          # 坏 JSON + 缺字段
    assert info.duration == pytest.approx(loaded[-1].t)


def test_rejects_foreign_file(tmp_path):
    path = tmp_path / "x.jsonl"
    path.write_text('{"format": "something-else"}\n', encoding="utf-8")
    with pytest.raises(ValueError):
        load_recording(path)

    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(ValueError):
        load_recording(empty)
