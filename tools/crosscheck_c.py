"""交叉校验：C 端参数表 / 命令字 / 遥测结构与 Python 规格是否一致。"""
import re
import sys

sys.path.insert(0, r"C:\Users\12440\Documents\Trae-CN\temp_20261228_01")

from dart_hmi.core import protocol as P
from dart_hmi.core.params import PARAMS

BASE = r"C:\Users\12440\Documents\Trae-CN\temp_20261228_01\stm32\dart_proto"
ok = True


def fail(msg):
    global ok
    ok = False
    print("FAIL", msg)


h = open(BASE + r"\dart_params.h", encoding="utf-8").read()
c = open(BASE + r"\dart_params.c", encoding="utf-8").read()
hdr = open(BASE + r"\dart_protocol.h", encoding="utf-8").read()

# ---- 参数枚举数量
ids_c = {m.group(1): int(m.group(2)) for m in re.finditer(r"DART_P_([A-Z0-9_]+)\s*=\s*(\d+)", h)}
print(("OK   " if len(ids_c) == len(PARAMS) else "FAIL ") + f"参数枚举 {len(ids_c)} / Python {len(PARAMS)}")
if len(ids_c) != len(PARAMS):
    ok = False

# ---- 默认值表
block = re.search(r"dart_param_defaults\[[^\]]*\]\s*=\s*\{(.*?)\};", c, re.S)
if not block:
    fail("找不到 dart_param_defaults 表")
else:
    vals = [float(v) for v in re.findall(r"([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)f", block.group(1))]
    py_vals = [p.default for p in PARAMS]
    if len(vals) != len(py_vals):
        fail(f"defaults 数量 {len(vals)} != {len(py_vals)}")
    else:
        bad = [(i, a, b, PARAMS[i].key) for i, (a, b) in enumerate(zip(vals, py_vals))
               if abs(a - b) > 1e-6]
        print(("OK   " if not bad else "FAIL ") + f"默认值表 {len(vals)} 项，差异 {len(bad)} 处")
        for i, a, b, k in bad[:8]:
            print(f"     第{i}项 {k}: C={a} Py={b}")
        if bad:
            ok = False

# ---- 遥测结构
m = re.search(r"#pragma pack\(push, 1\)\s*typedef struct \{(.*?)\} dart_telemetry_t;", hdr, re.S)
if not m:
    fail("找不到 dart_telemetry_t")
else:
    fields = re.findall(r"^\s*(?:const\s+)?(?:u?int(?:8|16|32)_t|float)\s+(\w+)\s*;", m.group(1), re.M)
    py_fields = [n for n, _ in P.TELEMETRY_FIELDS]
    if fields != py_fields:
        fail(f"遥测字段不一致\nC ={fields}\nPy={py_fields}")
    else:
        print(f"OK   遥测字段 {len(fields)} 个且顺序一致（44 字节静态断言存在: "
              f"{'yes' if 'must be 44 bytes' in hdr else 'no'}）")

# ---- 命令字
cmds = {m.group(1): int(m.group(2).rstrip("uU"), 0)
        for m in re.finditer(r"#define\s+DART_CMD_(\w+)\s+(0x[0-9A-Fa-f]+|\d+)u?", hdr)}
py_cmds = {k: v for k, v in vars(P.Cmd).items() if k.isupper() and isinstance(v, int)}
bad = [(k, cmds.get(k), v) for k, v in py_cmds.items() if cmds.get(k) != v]
print(("OK   " if not bad else "FAIL ") + f"命令字 {len(py_cmds)} 条，不一致 {len(bad)} 条")
for k, a, b in bad[:8]:
    print(f"     {k}: C={a} Py={hex(b)}")
if bad:
    ok = False

print()
print("结果：" + ("全部一致" if ok else "存在不一致"))
sys.exit(0 if ok else 1)
