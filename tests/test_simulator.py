"""模拟下位机单测：握手、参数读写、状态机联锁、完整发射时序、故障与急停。"""
from __future__ import annotations

import time

import pytest

from dart_hmi.core import protocol as P
from dart_hmi.core.params import defaults
from dart_hmi.core.simulator import SimulatedDevice


# --------------------------------------------------------------------- 工具
def drain(dev: SimulatedDevice) -> list[P.Frame]:
    return P.FrameParser().feed(dev.tick())


def send(dev: SimulatedDevice, cmd: int, payload: bytes = b"") -> list[P.Frame]:
    dev.on_bytes(P.Frame(cmd, 1, payload).to_bytes())
    return drain(dev)


def pick(frames: list[P.Frame], cmd: int) -> list[P.Frame]:
    return [f for f in frames if f.cmd == cmd]


def ack_code(frames: list[P.Frame]) -> int:
    acks = pick(frames, P.Cmd.ACK)
    assert acks, "模拟器没有返回 ACK"
    return P.unpack_ack(acks[-1].payload).code


def booted() -> SimulatedDevice:
    dev = SimulatedDevice()
    dev.advance(1.5)                 # 跳过 1.2 s 自检
    return dev


# --------------------------------------------------------------------- 用例
def test_boot_emits_valid_telemetry_and_selfcheck():
    dev = SimulatedDevice()
    frames = drain(dev)
    tel = pick(frames, P.Cmd.TELEMETRY)
    assert tel, "上电后应持续上报遥测"
    assert len(tel[0].payload) == P.TELEMETRY_SIZE == 44
    assert dev.state == P.State.SELF_CHECK

    dev.advance(1.5)
    frames = drain(dev)
    checks = pick(frames, P.Cmd.SELFCHECK)
    assert checks, "自检完成应回传 SELFCHECK 帧"
    passed, failed = P.struct.unpack_from("<HH", checks[-1].payload)
    assert passed != 0 and failed == 0
    assert dev.state == P.State.IDLE


def test_ping_echoes_timestamp():
    dev = SimulatedDevice()
    sent = P.struct.pack("<I", 0x11223344)
    frames = send(dev, P.Cmd.PING, sent)
    pongs = pick(frames, P.Cmd.PONG)
    assert pongs
    assert pongs[-1].payload[:4] == sent


def test_get_all_params_returns_full_registry():
    dev = SimulatedDevice()
    frames = send(dev, P.Cmd.GET_ALL_PARAMS)
    vals = pick(frames, P.Cmd.PARAM_VALUE)
    assert len(vals) == len(defaults())
    assert pick(frames, P.Cmd.PARAM_LIST_END), "参数列表必须以下发结束帧收尾"
    pid, value = P.unpack_param_value(vals[0].payload)
    assert pid in defaults() and value == pytest.approx(dev.params[pid])


def test_set_param_accepts_known_and_rejects_unknown():
    dev = SimulatedDevice()
    frames = send(dev, P.Cmd.SET_PARAM, P.pack_param_set(202, 25.0))
    assert ack_code(frames) == 0
    assert dev.params[202] == pytest.approx(25.0)

    frames = send(dev, P.Cmd.SET_PARAM, P.pack_param_set(9999, 1.0))
    assert ack_code(frames) == 2          # 未知参数 ID


def test_calib_write_updates_coefficients_and_version():
    dev = SimulatedDevice()
    version0 = dev.params[707]
    frames = send(dev, P.Cmd.CALIB_WRITE,
                  P.pack_calib_write([(16.0, 28.0), (20.0, 32.5)], 1.3, 7.9, 0.005))
    assert ack_code(frames) == 0
    assert dev.params[700] == pytest.approx(1.3)
    assert dev.params[701] == pytest.approx(7.9)
    assert dev.params[702] == pytest.approx(0.005)
    assert dev.params[707] == pytest.approx(version0 + 1)


def test_tension_command_enters_manual_and_tracks():
    dev = booted()
    frames = send(dev, P.Cmd.SET_TENSION, P.pack_f32(30.0))
    assert ack_code(frames) == 0
    assert dev.state == P.State.MANUAL
    dev.advance(2.0)
    assert dev.tension == pytest.approx(30.0, abs=0.2)


def test_fire_requires_gate_open():
    dev = booted()
    frames = send(dev, P.Cmd.ACTION, P.pack_action(P.Action.FIRE))
    assert ack_code(frames) == 3          # 当前状态不允许
    assert dev.shots == 0


def test_full_fire_cycle_produces_shot_report():
    dev = booted()

    send(dev, P.Cmd.ACTION, P.pack_action(P.Action.ARM_LOCKED))
    assert dev.state == P.State.ARMING
    dev.advance(2.5)                      # 18 kg/s 爬到 ~29 kg
    assert dev.state == P.State.READY_LOCKED

    send(dev, P.Cmd.ACTION, P.pack_action(P.Action.GATE_OPEN))
    assert dev.state == P.State.GATE_OPEN

    send(dev, P.Cmd.ACTION, P.pack_action(P.Action.FIRE))
    assert dev.state == P.State.FIRING
    time.sleep(0.05)                      # SHOT_REPORT 带 30 ms 延迟
    frames = drain(dev)
    reports = pick(frames, P.Cmd.SHOT_REPORT)
    assert reports, "发射后必须回传发射报告"
    shot = P.unpack_shot(reports[-1].payload)
    assert shot.shot_id == 1
    assert shot.distance_cm == 1600       # 默认前哨站 16 m
    assert shot.darts_left == 3
    assert dev.shots == 1

    dev.advance(2.5)                      # 关闸 -> 冷却 -> 换弹 -> 自动再蓄力
    assert dev.state in (P.State.ARMING, P.State.READY_LOCKED, P.State.IDLE)
    assert dev.darts_left == 3


def test_estop_latches_and_clear_fault_recovers():
    dev = booted()
    frames = send(dev, P.Cmd.ESTOP, P.pack_u8(1))
    assert ack_code(frames) == 0
    assert dev.state == P.State.ESTOP
    assert dev.faults & (1 << P.Fault.ESTOP_TRIGGERED)

    frames = send(dev, P.Cmd.ACTION, P.pack_action(P.Action.FIRE))
    assert ack_code(frames) == 4          # 急停中拒绝一切动作
    assert dev.shots == 0

    send(dev, P.Cmd.CLEAR_FAULT)
    assert dev.faults == 0
    assert dev.state == P.State.ESTOP      # 清故障不等于解除急停，必须显式 RECOVER

    send(dev, P.Cmd.ACTION, P.pack_action(P.Action.RECOVER))
    assert dev.state == P.State.IDLE


def test_arm_timeout_raises_fault():
    dev = booted()
    dev.params[202] = 1.0                 # 故意把蓄力速率降到 1 kg/s
    dev.params[209] = 0.2                 # 超时 0.2 s
    send(dev, P.Cmd.ACTION, P.pack_action(P.Action.ARM_LOCKED))
    dev.advance(0.6)
    assert dev.state == P.State.FAULT
    assert dev.faults & (1 << P.Fault.ARM_TIMEOUT)


def test_low_voltage_forces_fault():
    dev = booted()
    dev.params[601] = 30000.0             # 生存电压阈值高于实际电池电压
    dev.advance(0.1)
    assert dev.state == P.State.FAULT
    assert dev.faults & (1 << P.Fault.LOW_VOLTAGE)
