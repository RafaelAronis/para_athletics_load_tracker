import re
import time
from dataclasses import dataclass
from datetime import datetime

from serial import Serial


@dataclass(frozen=True)
class VoltageReading:
    timestamp: datetime
    monotonic_time: float
    adc: int
    voltage: float
    distance_mm: int | None = None


class ESP32Monitor:
    line_format = re.compile(rb"(\d{1,4})\s*\|\s*(\d\.\d{3}) V(?:\s*\|\s*(\d{1,5}) mm)?")

    def __init__(self, port: str):
        self.port = port
        self.connection = None
        self.pending = bytearray()
        self.discard_line = False

    def start(self):
        self.connection = Serial(self.port, baudrate=115200, timeout=0.2)
        self.connection.reset_input_buffer()

    def read(self) -> VoltageReading | None:
        fragment = self.connection.read_until(b"\n", size=128)
        self.pending.extend(fragment)
        if len(self.pending) > 128:
            self.pending.clear()
            self.discard_line = True
        if not fragment.endswith(b"\n"):
            return None
        match = self.line_format.fullmatch(self.pending.strip())
        self.pending.clear()
        discard, self.discard_line = self.discard_line, False
        if discard or match is None:
            return None
        adc, voltage = int(match[1]), float(match[2])
        if adc > 4095 or voltage > 3.3:
            return None
        distance = int(match[3]) if match[3] is not None else None
        return VoltageReading(datetime.now().astimezone(), time.monotonic(), adc, voltage, distance)

    def close(self):
        if self.connection is not None:
            self.connection.close()
