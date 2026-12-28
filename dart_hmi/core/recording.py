"""会话录制与回放的数据层：把双向原始帧按时间轴落盘，离线复现现场问题。

为什么需要它
------------
飞镖的故障往往只发生一次：卡弹、撒放失败、拉力衰减、瞬间 CRC 错误。现场只有一次
机会，事后再问"当时电流多少、有没有 ACK"就来不及了。录下全部收发帧，回到实验室
可以原样重放，界面表现与现场完全一致。

文件格式：JSONL，首行头信息，之后逐帧一行::

    {"format": "dart-hmi-recording", "version": 1, "created": 1735..., "note": ""}
    {"t": 0.0, "d": "rx", "c": 128, "s": 1, "p": "0A0B..."}

`t` 是相对录制开始的秒数，`d` 为方向（rx 下位机->上位机 / tx 反之），
`c` 命令字，`s` 序号，`p` 负载十六进制。

选文本而不是自定义二进制：可读、可 diff、能直接 grep 某个命令字；遥测负载只有
44 字节，JSON 额外开销不到 2 倍，换来的可维护性远超压缩收益。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

from . import protocol as P

FORMAT = "dart-hmi-recording"
VERSION = 1
SUFFIX = ".dartrec.jsonl"


@dataclass(frozen=True)
class RecordedFrame:
    t: float                 # 相对录制开始的秒数
    direction: str           # "rx" / "tx"
    cmd: int
    seq: int
    payload: bytes

    def to_json(self) -> dict:
        return {"t": round(self.t, 6), "d": self.direction, "c": self.cmd,
                "s": self.seq, "p": self.payload.hex().upper()}

    @classmethod
    def from_json(cls, obj: dict) -> "RecordedFrame":
        return cls(
            t=float(obj["t"]),
            direction=str(obj.get("d", "rx")),
            cmd=int(obj["c"]) & 0xFF,
            seq=int(obj.get("s", 0)) & 0xFF,
            payload=bytes.fromhex(str(obj.get("p", ""))),
        )

    def to_frame(self, ts: float = 0.0) -> P.Frame:
        return P.Frame(cmd=self.cmd, seq=self.seq, payload=self.payload,
                       ts=ts, direction=self.direction)


@dataclass
class RecordingInfo:
    path: Path
    created: float = 0.0
    note: str = ""
    version: int = VERSION
    frames: int = 0
    duration: float = 0.0
    skipped: int = 0

    @property
    def created_str(self) -> str:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.created)) if self.created else "--"


class SessionRecorder:
    """把 Controller 收到的每一帧写成 JSONL；对调用方线程无要求，但写入串行。"""

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        self.path: Path | None = None
        self._fh = None
        self._t0 = 0.0
        self._frames = 0
        self._bytes = 0
        self._skipped = 0
        self._last_flush = 0.0
        self.note = ""

    # ------------------------------------------------------------------ 状态
    @property
    def active(self) -> bool:
        return self._fh is not None

    @property
    def frames(self) -> int:
        return self._frames

    @property
    def duration(self) -> float:
        return max(0.0, time.monotonic() - self._t0) if self.active else 0.0

    def summary(self) -> str:
        if not self.active:
            return "未录制"
        return f"录制中 {self._frames} 帧 / {self._bytes / 1024:.1f} KB / {self.duration:.1f} s"

    # ------------------------------------------------------------------ 控制
    def start(self, note: str = "") -> Path:
        self.stop()
        self.directory.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        path = self.directory / f"session_{stamp}{SUFFIX}"
        n = 1
        while path.exists():
            n += 1
            path = self.directory / f"session_{stamp}_{n}{SUFFIX}"

        self._fh = path.open("w", encoding="utf-8")
        header = {"format": FORMAT, "version": VERSION,
                  "created": time.time(), "note": note}
        self._fh.write(json.dumps(header, ensure_ascii=False) + "\n")
        self._fh.flush()

        self.path = path
        self.note = note
        self._t0 = time.monotonic()
        self._frames = 0
        self._bytes = 0
        self._skipped = 0
        self._last_flush = self._t0
        return path

    def append(self, frame: P.Frame) -> None:
        if self._fh is None:
            return
        try:
            rec = RecordedFrame(time.monotonic() - self._t0, frame.direction,
                                frame.cmd, frame.seq, frame.payload)
            line = json.dumps(rec.to_json(), ensure_ascii=False, separators=(",", ":"))
            self._fh.write(line + "\n")
            self._frames += 1
            self._bytes += len(frame.payload)
        except (OSError, ValueError):
            self._skipped += 1
            return

        now = time.monotonic()
        if now - self._last_flush >= 1.0:
            self._last_flush = now
            try:
                self._fh.flush()
            except OSError:
                pass

    def stop(self) -> Path | None:
        if self._fh is None:
            return None
        path = self.path
        try:
            self._fh.flush()
            self._fh.close()
        except OSError:
            pass
        finally:
            self._fh = None
        return path


# --------------------------------------------------------------------- 读取
def load_recording(path: str | Path) -> tuple[RecordingInfo, list[RecordedFrame]]:
    """读取录制文件；坏行计入 skipped 而不中断（现场文件可能被强制断电截断）。"""
    path = Path(path)
    info = RecordingInfo(path=path)
    frames: list[RecordedFrame] = []
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        first = fh.readline()
        try:
            header = json.loads(first)
        except ValueError as exc:
            raise ValueError("不是有效的录制文件：缺少头部") from exc
        if header.get("format") != FORMAT:
            raise ValueError(f"不是 DART HMI 录制文件：{header.get('format')!r}")
        info.version = int(header.get("version", 0))
        info.created = float(header.get("created", 0.0))
        info.note = str(header.get("note", ""))

        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                frames.append(RecordedFrame.from_json(json.loads(line)))
            except (ValueError, KeyError, TypeError):
                info.skipped += 1

    frames.sort(key=lambda f: f.t)
    info.frames = len(frames)
    info.duration = frames[-1].t if frames else 0.0
    return info, frames
