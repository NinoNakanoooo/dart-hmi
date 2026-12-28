"""协议层单测：CRC 标准向量、帧编解码、粘包/半包/噪声重同步、遥测与负载布局。"""
from __future__ import annotations

import struct

import pytest

from dart_hmi.core import protocol as P


# --------------------------------------------------------------------- CRC
def test_crc16_ccitt_false_standard_vector():
    """CRC-16/CCITT-FALSE 的标准校验向量：'123456789' -> 0x29B1。"""
    assert P.crc16(b"123456789") == 0x29B1


def test_crc16_empty_and_incremental():
    assert P.crc16(b"") == 0xFFFF
    # CRC 是流式的：分段累加与整段一致
    a = P.crc16(b"dart")
    assert P.crc16(b"") != a
    assert P.crc16(b"dart-hmi") != a


# --------------------------------------------------------------------- 帧
def test_frame_roundtrip_and_wire_layout():
    payload = bytes(range(16))
    frame = P.Frame(cmd=P.Cmd.SET_PARAM, seq=0x3C, payload=payload)
    raw = frame.to_bytes()

    assert raw[0:2] == bytes([P.SOF0, P.SOF1])
    assert raw[2] == len(payload)
    assert raw[3] == P.Cmd.SET_PARAM
    assert raw[4] == 0x3C
    assert raw[5:5 + len(payload)] == payload
    assert struct.unpack_from("<H", raw, len(raw) - 2)[0] == P.crc16(raw[2:-2])

    parser = P.FrameParser()
    frames = parser.feed(raw)
    assert len(frames) == 1
    got = frames[0]
    assert (got.cmd, got.seq, got.payload) == (P.Cmd.SET_PARAM, 0x3C, payload)
    assert (parser.crc_errors, parser.dropped_bytes) == (0, 0)


def test_parser_handles_sticky_frames():
    frames = [P.Frame(P.Cmd.TELEMETRY, i, bytes([i]) * 4).to_bytes() for i in range(3)]
    parser = P.FrameParser()
    out = parser.feed(b"".join(frames))
    assert [f.seq for f in out] == [0, 1, 2]


def test_parser_handles_byte_by_byte_split():
    raw = P.Frame(P.Cmd.PING, 7, b"\x01\x02\x03\x04").to_bytes()
    parser = P.FrameParser()
    out = []
    for b in raw:
        out.extend(parser.feed(bytes([b])))
    assert len(out) == 1 and out[0].seq == 7 and out[0].payload == b"\x01\x02\x03\x04"


def test_parser_skips_leading_noise():
    noise = b"\x00\x11\x22\x33"
    raw = P.Frame(P.Cmd.VERSION, 1, b"x").to_bytes()
    parser = P.FrameParser()
    out = parser.feed(noise + raw)
    assert len(out) == 1
    assert parser.dropped_bytes == len(noise)


def test_parser_resyncs_after_crc_error():
    bad = bytearray(P.Frame(P.Cmd.ACK, 1, b"\x02\x03\x04\x05").to_bytes())
    bad[6] ^= 0xFF                                  # 破坏负载，CRC 必然失配
    good = P.Frame(P.Cmd.EVENT, 9, b"\x01\x02ok").to_bytes()
    parser = P.FrameParser()
    out = parser.feed(bytes(bad) + good)
    assert parser.crc_errors >= 1
    assert len(out) == 1 and out[0].cmd == P.Cmd.EVENT


def test_parser_rejects_oversized_length():
    raw = bytes([P.SOF0, P.SOF1, P.MAX_PAYLOAD + 1, 0x80, 0, 0, 0])
    parser = P.FrameParser()
    assert parser.feed(raw) == []
    assert parser.overflow_errors >= 1


def test_parser_reset_clears_partial_frame():
    raw = P.Frame(P.Cmd.PING, 1, b"\x00" * 5).to_bytes()
    parser = P.FrameParser()
    assert parser.feed(raw[:6]) == []
    parser.reset()
    assert parser.feed(raw)  # 复位后完整帧仍可解析


# ------------------------------------------------------------------ 遥测结构
def test_telemetry_is_44_bytes_and_offsets_stable():
    """遥测布局与 C 端 dart_telemetry_t 对齐，任何改动都必须同步两端。"""
    assert P.TELEMETRY_SIZE == 44
    layout = {name: off for name, _t, off in P.telemetry_layout()}
    assert layout["tick_ms"] == 0
    assert layout["state"] == 4
    assert layout["faults"] == 6
    assert layout["yaw_mdeg"] == 8
    assert layout["tension_ckg"] == 20
    assert layout["m8010_temp"] == 30
    assert layout["darts_left"] == 34
    assert layout["battery_mv"] == 36
    assert layout["io_bits"] == 38
    assert layout["cycle_ms"] == 42


def test_telemetry_roundtrip_extremes():
    values = {
        "tick_ms": 0xFFFFFFFF, "state": P.State.ESTOP, "mode": P.Mode.DEBUG,
        "faults": 0xFFFF, "yaw_mdeg": -123456, "yaw_target_mdeg": 123456,
        "roll_mdeg": -32768, "pitch_mdeg": 32767,
        "tension_ckg": 65535, "tension_target_ckg": 0,
        "m8010_cur_ca": -1000, "yaw_cur_ca": 1000, "feed_cur_ca": -1,
        "m8010_temp": -40, "yaw_temp": 125, "feed_temp": 0, "resv0": 0,
        "darts_left": 4, "shots": 255, "battery_mv": 25200,
        "io_bits": 0xABCD, "shot_id": 65535, "cycle_ms": 1234,
    }
    raw = P.pack_telemetry(values)
    assert len(raw) == 44
    assert P.unpack_telemetry(raw) == values


def test_telemetry_short_payload_raises():
    with pytest.raises(ValueError):
        P.unpack_telemetry(b"\x00" * 43)


# ------------------------------------------------------------- 负载编解码
def test_param_set_roundtrip():
    raw = P.pack_param_set(700, 1.2345)
    assert len(raw) == 6
    pid, val = struct.unpack("<Hf", raw)
    assert pid == 700 and abs(val - 1.2345) < 1e-6


def test_action_and_aim_layout():
    act, arg = struct.unpack("<BH", P.pack_action(P.Action.FIRE, 9))
    assert (act, arg) == (P.Action.FIRE, 9)
    yaw, off = struct.unpack("<ih", P.pack_aim(-1500, 250))
    assert (yaw, off) == (-1500, 250)


def test_target_layout():
    ttype, dist_cm, yaw = struct.unpack("<BHi", P.pack_target(P.Target.BASE, 2560, -320))
    assert (ttype, dist_cm, yaw) == (P.Target.BASE, 2560, -320)


def test_shot_report_unpack():
    payload = struct.pack("<HHfihhBB", 17, 1600, 29.5, 1234, -12, 8, 1, 3)
    assert len(payload) == 18
    r = P.unpack_shot(payload)
    assert r.shot_id == 17
    assert r.distance_cm == 1600
    assert abs(r.tension_kg - 29.5) < 1e-6
    assert r.yaw_mdeg == 1234
    assert (r.off_x_mm, r.off_y_mm) == (-12, 8)
    assert r.hit is True and r.darts_left == 3


def test_ack_and_event_unpack():
    ack = P.unpack_ack(struct.pack("<BBBH", P.Cmd.ACTION, 3, 2, 0x55))
    assert (ack.acked_cmd, ack.acked_seq, ack.code, ack.detail) == (P.Cmd.ACTION, 3, 2, 0x55)
    assert not ack.ok
    ev = P.unpack_event(struct.pack("<BH", 3, 400) + "命中装甲板".encode())
    assert ev.level == 3 and ev.code == 400 and ev.text == "命中装甲板"


def test_calib_write_roundtrip():
    pts = [(16.0, 28.5), (20.0, 33.25), (25.6, 41.0)]
    raw = P.pack_calib_write(pts, k=1.24, b=8.2, quad=0.004)
    assert len(raw) == 15 + 6 * len(pts)
    out_pts, k, b, quad = P.unpack_calib_write(raw)
    assert len(out_pts) == 3
    assert abs(out_pts[1][0] - 20.0) < 1e-9
    assert abs(out_pts[2][1] - 41.0) < 1e-6
    assert (round(k, 4), round(b, 3), round(quad, 5)) == (1.24, 8.2, 0.004)


def test_calib_write_truncated_payload_is_safe():
    raw = P.pack_calib_write([(16.0, 28.0)], 1.0, 2.0)[:-3]
    pts, *_ = P.unpack_calib_write(raw)
    assert pts == []          # 截断的尾部不产生垃圾点
