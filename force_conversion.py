from dataclasses import asdict, dataclass
from math import isfinite, sqrt


def finite_number(value, label, minimum=None, maximum=None):
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError(f"{label} must be a finite number.")
    if minimum is not None and value < minimum:
        raise ValueError(f"{label} must be at least {minimum:g}.")
    if maximum is not None and value > maximum:
        raise ValueError(f"{label} must be at most {maximum:g}.")
    return float(value)


@dataclass(frozen=True)
class CalibrationPoint:
    height_cm: float
    force_n: float
    adc: float
    zero_adc: float
    adc_std: float
    samples: int
    captured_at: str

    def __post_init__(self):
        finite_number(self.height_cm, "Height (cm)", 0.1, 10000)
        finite_number(self.force_n, "Force (N)")
        if self.force_n == 0:
            raise ValueError("Use a nonzero known force for each load point.")
        finite_number(self.adc, "ADC", -4095, 8190)
        finite_number(self.zero_adc, "Zero ADC", -4095, 8190)
        finite_number(self.adc_std, "ADC standard deviation", 0)
        if type(self.samples) is not int or self.samples < 1:
            raise ValueError("Invalid capture sample count.")
        if not isinstance(self.captured_at, str):
            raise ValueError("Invalid capture date.")

    @property
    def moment_nm(self):
        return self.force_n * self.height_cm / 100

    @property
    def delta_adc(self):
        return self.adc - self.zero_adc

    def to_dict(self):
        return asdict(self)


@dataclass(frozen=True)
class ForceConverter:
    sensitivity: float
    rmse_n: float
    max_error_n: float

    @classmethod
    def fit(cls, points):
        if len(points) != 3 or any(point is None for point in points):
            return None
        moments = [point.moment_nm for point in points]
        if len(set(moments)) < 2:
            raise ValueError("Use at least two different force × height values across the three points.")
        scale = max(abs(moment) for moment in moments)
        normalized = [moment / scale for moment in moments]
        sensitivity = sum(x * point.delta_adc for x, point in zip(normalized, points))
        sensitivity /= scale * sum(x * x for x in normalized)
        if not isfinite(sensitivity) or abs(sensitivity) < 1e-12:
            raise ValueError("The points do not define a usable calibration. Check force signs and ADC readings.")
        errors = [point.delta_adc / sensitivity / (point.height_cm / 100) - point.force_n
                  for point in points]
        return cls(sensitivity, sqrt(sum(error * error for error in errors) / 3),
                   max(abs(error) for error in errors))

    def to_newtons(self, adc, zero_adc, height_cm):
        height_cm = finite_number(height_cm, "Grip height (cm)", 0.1, 10000)
        return (adc - zero_adc) / (self.sensitivity * height_cm / 100)
