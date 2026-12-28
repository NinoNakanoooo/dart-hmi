"""传输层：真实串口 / 内置模拟下位机，接口一致，便于无硬件调试。"""
from __future__ import annotations

import threading
import time
from typing import Callable

import serial
from serial.tools import list_ports


class BaseTransport:
    name = "base"

    def open(self) -> None:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    def read(self) -> bytes:
        raise NotImplementedError

    def write(self, data: bytes) -> None:
        raise NotImplementedError

    @property
    def is_open(self) -> bool:
        raise NotImplementedError


def available_ports() -> list[tuple[str, str]]:
    """返回 [(设备名, 描述)]，用于下拉框。"""
    out = []
    for p in sorted(list_ports.comports(), key=lambda x: x.device):
        desc = p.description or ""
        if p.manufacturer:
            desc = f"{desc} ({p.manufacturer})"
        out.append((p.device, desc))
    return out


class SerialTransport(BaseTransport):
    def __init__(self, port: str, baud: int = 921600) -> None:
        self.port = port
        self.baud = baud
        self._ser: serial.Serial | None = None
        self._lock = threading.Lock()
        self.name = f"{port}@{baud}"

    def open(self) -> None:
        self._ser = serial.Serial(
            port=self.port,
            baudrate=self.baud,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=0.002,
            write_timeout=0.2,
        )
        self._ser.reset_input_buffer()
        self._ser.reset_output_buffer()

    def close(self) -> None:
        with self._lock:
            if self._ser:
                try:
                    self._ser.close()
                finally:
                    self._ser = None

    def read(self) -> bytes:
        ser = self._ser
        if not ser:
            return b""
        try:
            n = ser.in_waiting
            return ser.read(n if n else 1)
        except (serial.SerialException, OSError):
            return b""

    def write(self, data: bytes) -> None:
        ser = self._ser
        if not ser:
            return
        with self._lock:
            try:
                ser.write(data)
            except (serial.SerialException, OSError):
                pass

    @property
    def is_open(self) -> bool:
        return bool(self._ser and self._ser.is_open)


class SimulatedTransport(BaseTransport):
    """把 SimulatedDevice 包装成传输层：write 喂给设备，read 取设备输出。"""

    name = "模拟下位机"

    def __init__(self) -> None:
        from .simulator import SimulatedDevice

        self.device = SimulatedDevice()
        self._out = bytearray()
        self._lock = threading.Lock()
        self._dev_lock = threading.Lock()
        self._open = False

    def open(self) -> None:
        self._open = True
        with self._dev_lock:
            self.device.reset()

    def close(self) -> None:
        self._open = False

    def read(self) -> bytes:
        if not self._open:
            return b""
        with self._lock:
            data = bytes(self._out)
            self._out.clear()
        # 按真实链路的节奏产生数据
        with self._dev_lock:
            produced = self.device.tick()
        if produced:
            with self._lock:
                self._out.extend(produced)
        if not data:
            time.sleep(0.002)
        return data

    def write(self, data: bytes) -> None:
        with self._dev_lock:
            self.device.on_bytes(data)

    @property
    def is_open(self) -> bool:
        return self._open


def make_transport(simulated: bool, port: str = "", baud: int = 921600) -> BaseTransport:
    return SimulatedTransport() if simulated else SerialTransport(port, baud)
