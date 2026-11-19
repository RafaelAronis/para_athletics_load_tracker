from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class ForceConverter:
    zero_voltage: float
    reference_voltage: float
    reference_force: float

    def __post_init__(self):
        values = (self.zero_voltage, self.reference_voltage, self.reference_force)
        if not all(isfinite(value) for value in values):
            raise ValueError("Calibration values must be finite.")
        if self.reference_voltage == self.zero_voltage or self.reference_force == 0:
            raise ValueError("The reference load must produce a different voltage and a nonzero force.")

    def to_newtons(self, voltage: float) -> float:
        fraction = (voltage - self.zero_voltage) / (self.reference_voltage - self.zero_voltage)
        return fraction * self.reference_force
