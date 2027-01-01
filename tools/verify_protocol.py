"""离线自检：协议编解码、模拟下位机联调、关键数据链路验证（不依赖 GUI）。"""
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from dart_hmi.core import protocol as P
from dart_hmi.core.params import PARAMS
from dart_hmi.core.simulator import SimulatedDevice


def check(name, ok, detail=""):
    print(("  OK  " if ok else " FAIL ") + name + (f"   {detail}" if detail else ""))
    if not ok:
        globals()["FAILED"] = True


FAILED = False

# ---- CRC 标准向量
check("CRC16 标准向量 123456789", P.crc16(b"123456789") == 0x29B1, hex(P.crc16(b"123456789")))

# ---- 帧往返
f = P.Frame(cmd=P.Cmd.AIM, seq=7, payload=P.pack_aim(1234, -56))
data = f.to_bytes()
parser = P.FrameParser()
out = parser.feed(data)
check("帧解析往返", len(out) == 1 and out[0].cmd == P.Cmd.AIM and out[0].seq == 7)
check("帧长度", len(data) == 5 + 6 + 2, str(len(data)))

# ---- 粘包 + 噪点 + 半包
p2 = P.Frame(cmd=P.Cmd.PING, seq=9, payload=P.pack_u16(1)).to_bytes()
p3 = P.Frame(cmd=P.Cmd.ESTOP, seq=10).to_bytes()
stream = b"\x00\x11" + data[:4]
p = P.FrameParser()
check("半包返回空", p.feed(stream) == [])
frames = p.feed(data[4:] + p2 + p3)
check("粘包解析 3 帧", len(frames) == 3, str([hex(x.cmd) for x in frames]))
check("丢弃噪声字节", p.dropped_bytes == 2, str(p.dropped_bytes))

# ---- 遥测结构
check("遥测结构 44 字节", P.TELEMETRY_SIZE == 44, str(P.TELEMETRY_SIZE))
d = dict(tick_ms=1234, state=5, mode=2, faults=0, yaw_mdeg=-1234, yaw_target_mdeg=2000,
         roll_mdeg=20, pitch_mdeg=-3, tension_ckg=2910, tension_target_ckg=2930,
         m8010_cur_ca=650, yaw_cur_ca=120, feed_cur_ca=5,
         m8010_temp=41, yaw_temp=38, feed_temp=33, darts_left=3, shots=1,
         battery_mv=15800, io_bits=0x21, shot_id=1, cycle_ms=8123)
rt = P.unpack_telemetry(P.pack_telemetry(d))
check("遥测编解码一致", all(rt[k] == v for k, v in d.items()), str(rt))

# ---- 参数表
check("参数数量", len(PARAMS) >= 60, str(len(PARAMS)))
check("参数 ID 唯一", len({p.id for p in PARAMS}) == len(PARAMS))
check("参数 key 唯一", len({p.key for p in PARAMS}) == len(PARAMS))
check("默认值在范围内", all(p.vmin <= p.default <= p.vmax for p in PARAMS),
      str([p.key for p in PARAMS if not p.vmin <= p.default <= p.vmax]))

# ---- 模拟下位机：完整任务链
dev = SimulatedDevice()
def pump(dev, seconds=0.2):
    buf = b""
    t0 = time.monotonic()
    while time.monotonic() - t0 < seconds:
        buf += dev.tick()
        time.sleep(0.005)
    return buf

pump(dev, 1.6)
frames = P.FrameParser().feed(pump(dev, 0.1))
tel = [f for f in frames if f.cmd == P.Cmd.TELEMETRY]
check("遥测帧产生", len(tel) >= 3, f"{len(tel)} 帧")
tm = P.unpack_telemetry(tel[-1].payload)
check("自检后进入待机", tm["state"] == P.State.IDLE, P.STATE_NAMES.get(tm["state"]))

# 下发目标 + 蓄力
resp = dev.on_bytes(P.Frame(cmd=P.Cmd.SET_TARGET, seq=1,
                            payload=P.pack_target(P.Target.MANUAL, 1600, 5000)).to_bytes())
resp += dev.on_bytes(P.Frame(cmd=P.Cmd.ACTION, seq=2, payload=P.pack_action(P.Action.ARM_LOCKED)).to_bytes())
pump(dev, 0.1)
frames = P.FrameParser().feed(pump(dev, 3.2))
tm = P.unpack_telemetry([f for f in frames if f.cmd == P.Cmd.TELEMETRY][-1].payload)
check("蓄力进入待发射", tm["state"] == P.State.READY_LOCKED, P.STATE_NAMES.get(tm["state"]))
check("拉力达到目标", abs(tm["tension_ckg"] / 100 - 29.06) < 1.0, str(tm["tension_ckg"] / 100))

# 开闸 + 发射
dev.on_bytes(P.Frame(cmd=P.Cmd.ACTION, seq=3, payload=P.pack_action(P.Action.GATE_OPEN)).to_bytes())
pump(dev, 0.5)
dev.on_bytes(P.Frame(cmd=P.Cmd.ACTION, seq=4, payload=P.pack_action(P.Action.FIRE)).to_bytes())
frames = P.FrameParser().feed(pump(dev, 0.6))
shots = [f for f in frames if f.cmd == P.Cmd.SHOT_REPORT]
check("收到发射报告", len(shots) == 1)
if shots:
    r = P.unpack_shot(shots[0].payload)
    check("落点合理", abs(r.off_y_mm) < 80 and abs(r.off_x_mm) < 80,
          f"x={r.off_x_mm} y={r.off_y_mm} 命中={r.hit}")

# 自动换弹 -> 再蓄力
frames = P.FrameParser().feed(pump(dev, 4.0))
states = [P.unpack_telemetry(f.payload)["state"] for f in frames if f.cmd == P.Cmd.TELEMETRY]
check("经过冷却->换弹", P.State.COOLDOWN in states or P.State.FEEDING in states, str(sorted(set(states))))
check("自动再蓄力", states and states[-1] in (P.State.ARMING, P.State.READY_LOCKED),
      P.STATE_NAMES.get(states[-1]) if states else "-")
check("镖数递减", dev.darts_left == 3, str(dev.darts_left))

# 参数读写
frames = P.FrameParser().feed(dev.on_bytes(
    P.Frame(cmd=P.Cmd.SET_PARAM, seq=5, payload=P.pack_param_set(700, 1.5)).to_bytes()) + pump(dev, 0.05))
acks = [f for f in frames if f.cmd == P.Cmd.ACK]
check("写参数有 ACK", len(acks) >= 1 and P.unpack_ack(acks[0].payload).ok)
check("参数已生效", abs(dev.params[700] - 1.5) < 1e-6, str(dev.params[700]))

# 急停
dev.on_bytes(P.Frame(cmd=P.Cmd.ACTION, seq=6, payload=P.pack_action(P.Action.ESTOP)).to_bytes())
pump(dev, 0.1)
check("急停生效", dev.state == P.State.ESTOP and dev.faults & (1 << P.Fault.ESTOP_TRIGGERED),
      P.STATE_NAMES.get(dev.state))

# 标定表下发
pts = [(12.0, 23.5), (16.0, 29.3), (20.0, 35.0), (25.6, 43.2)]
dev.on_bytes(P.Frame(cmd=P.Cmd.CALIB_WRITE, seq=7,
                     payload=P.pack_calib_write(pts, 1.32, 7.9, 0.004)).to_bytes())
pump(dev, 0.05)
back, k, b, q = P.unpack_calib_write(P.pack_calib_write(pts, 1.32, 7.9, 0.004))
check("标定表编解码", len(back) == 4 and abs(k - 1.32) < 1e-6 and abs(q - 0.004) < 1e-6)
check("标定已写入下位机", abs(dev.params[700] - 1.32) < 1e-6)

# 拟合
from dart_hmi.core.calibration import CalibPoint, fit

cp = [CalibPoint(12.0, 23.5, 2, 3), CalibPoint(16.0, 29.3, 1, -2),
      CalibPoint(20.0, 35.1, -3, 1), CalibPoint(25.6, 43.2, 1, 2)]
res = fit(cp, 1)
check("线性拟合 R²>0.99", res is not None and res.r2 > 0.99, f"{res.r2:.5f}")
check("拟合预测 16m 接近 29.3", abs(res.predict(16.0) - 29.3) < 0.6, f"{res.predict(16.0):.2f}")
res2 = fit(cp, 2)
check("二次拟合可用", res2 is not None and res2.order == 2)

print()
print("结果：" + ("存在失败项" if FAILED else "全部通过"))
sys.exit(1 if FAILED else 0)
