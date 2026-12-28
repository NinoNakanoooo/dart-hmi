"""链路层：后台线程收发 + 帧分发，UI 线程只处理信号。"""
from __future__ import annotations

import time

from PySide6.QtCore import QObject, QThread, Signal

from . import protocol as P
from .transport import BaseTransport, SerialTransport, SimulatedTransport


class _Worker(QThread):
    frames = Signal(list)
    failed = Signal(str)
    opened = Signal(str)
    closed = Signal(str)
    stats = Signal(int, int)          # rx_bytes, tx_bytes 累计

    def __init__(self, transport: BaseTransport) -> None:
        super().__init__()
        self.transport = transport
        self._running = False
        self._parser = P.FrameParser()
        self.rx = 0
        self.tx = 0

    def send(self, data: bytes) -> None:
        self.transport.write(data)
        self.tx += len(data)

    def stop(self) -> None:
        self._running = False
        self.wait(800)

    def run(self) -> None:
        try:
            self.transport.open()
        except Exception as exc:                      # noqa: BLE001
            self.failed.emit(f"打开失败：{exc}")
            return
        self.opened.emit(self.transport.name)
        self._running = True
        last_stats = 0.0
        while self._running:
            try:
                data = self.transport.read()
            except Exception as exc:                  # noqa: BLE001
                self.failed.emit(f"读取异常：{exc}")
                break
            if data:
                self.rx += len(data)
                frames = self._parser.feed(data)
                now = time.monotonic()
                for f in frames:
                    f.ts = now
                if frames:
                    self.frames.emit(frames)
            now = time.monotonic()
            if now - last_stats > 0.5:
                last_stats = now
                self.stats.emit(self.rx, self.tx)
        self.transport.close()
        self.closed.emit(self.transport.name)

    @property
    def parser(self) -> P.FrameParser:
        return self._parser


class Link(QObject):
    """上位机对下位机的唯一出入口。"""

    frames_received = Signal(list)
    frame_sent = Signal(object)
    error = Signal(str)
    connected = Signal(str)
    disconnected = Signal(str)
    stats_changed = Signal(int, int)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._worker: _Worker | None = None
        self._seq = 0
        self.rx_bytes = 0
        self.tx_bytes = 0

    # ------------------------------------------------------------------ 连接
    def open(self, simulated: bool, port: str = "", baud: int = 921600) -> bool:
        self.close()
        tr = SimulatedTransport() if simulated else SerialTransport(port, baud)
        w = _Worker(tr)
        w.frames.connect(self.frames_received)
        w.failed.connect(self._on_failed)
        w.opened.connect(self.connected)
        w.closed.connect(self.disconnected)
        w.stats.connect(self._on_stats)
        self._worker = w
        w.start()
        return True

    def close(self) -> None:
        if self._worker:
            self._worker.stop()
            self._worker = None

    @property
    def is_open(self) -> bool:
        return bool(self._worker and self._worker.isRunning())

    def _on_failed(self, msg: str) -> None:
        self.error.emit(msg)

    def _on_stats(self, rx: int, tx: int) -> None:
        self.rx_bytes, self.tx_bytes = rx, tx
        self.stats_changed.emit(rx, tx)

    @property
    def parser_errors(self) -> tuple[int, int, int]:
        w = self._worker
        if not w:
            return 0, 0, 0
        p = w.parser
        return p.crc_errors, p.overflow_errors, p.dropped_bytes

    # ------------------------------------------------------------------ 发送
    def send(self, cmd: int, payload: bytes = b"") -> int:
        self._seq = (self._seq + 1) & 0xFF
        frame = P.Frame(cmd=cmd, seq=self._seq, payload=payload, direction="tx")
        if self._worker and self._worker.isRunning():
            self._worker.send(frame.to_bytes())
            self.frame_sent.emit(frame)
        return self._seq

    def ping(self) -> int:
        return self.send(P.Cmd.PING, P.struct.pack("<I", int(time.monotonic() * 1000) & 0xFFFFFFFF))
