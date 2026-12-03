import json
import os
import sys
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from tempfile import NamedTemporaryFile

from force_conversion import CalibrationPoint, ForceConverter, finite_number


SAMPLE_RATE_HZ = 100.0
MIN_CUTOFF_HZ = 0.1
MAX_CUTOFF_HZ = SAMPLE_RATE_HZ / 2 - 0.1


def application_directory():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


@dataclass(frozen=True)
class OpticalPoint:
    height_cm: float
    distance_mm: float

    def __post_init__(self):
        finite_number(self.height_cm, "Reference height (cm)", 0.1, 10000)
        finite_number(self.distance_mm, "Sensor distance (mm)", 1, 65534)


@dataclass(frozen=True)
class CalibrationSettings:
    cutoff_hz: float = 5.0
    grip_height_cm: float | None = None
    zero_adc: float | None = None
    zero_captured_at: str | None = None
    points: tuple = field(default_factory=lambda: (None, None, None))

    optical_points: tuple = (None, None)
    height_mode: str = "manual"
    locked_height_cm: float | None = None

    @property
    def optical_fit(self):
        first, second = self.optical_points
        if first is None or second is None:
            return None
        span = second.distance_mm - first.distance_mm
        if abs(span) < 1 or first.height_cm == second.height_cm:
            raise ValueError("Use two different reference heights with separate sensor readings.")
        slope = (second.height_cm - first.height_cm) / span
        return {"slope": slope, "offset": first.height_cm - slope * first.distance_mm}

    @property
    def converter(self):
        return ForceConverter.fit(self.points)

    def to_dict(self):
        model = self.converter
        return {
            "version": 2,
            "model": "adc_bending_moment",
            "sample_rate_hz": SAMPLE_RATE_HZ,
            "cutoff_hz": self.cutoff_hz,
            "grip_height_cm": self.grip_height_cm,
            "height_mode": self.height_mode,
            "locked_height_cm": self.locked_height_cm,
            "optical_points": [asdict(p) if p else None for p in self.optical_points],
            "optical_fit": self.optical_fit,
            "zero_adc": self.zero_adc,
            "zero_captured_at": self.zero_captured_at,
            "points": [point.to_dict() if point is not None else None for point in self.points],
            "calibration": {
                "sensitivity_adc_per_nm": model.sensitivity,
                "rmse_n": model.rmse_n,
                "max_error_n": model.max_error_n,
            } if model else None,
        }

    @classmethod
    def load(cls, path):
        if not path.exists():
            return cls(), "Capture zero and save all three calibration points."
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("version") != 2 or data.get("model") != "adc_bending_moment":
                cutoff = finite_number(data.get("cutoff_hz", 5), "Cutoff", MIN_CUTOFF_HZ, MAX_CUTOFF_HZ)
                return cls(cutoff_hz=cutoff), "Previous calibration uses a different model. Capture zero and save three ADC points."
            cutoff = finite_number(data["cutoff_hz"], "Cutoff", MIN_CUTOFF_HZ, MAX_CUTOFF_HZ)
            height = data["grip_height_cm"]
            if height is not None:
                height = finite_number(height, "Grip height", 0.1, 10000)
            zero = data["zero_adc"]
            if zero is not None:
                zero = finite_number(zero, "Zero ADC", -4095, 8190)
            points = tuple(CalibrationPoint(**point) if point is not None else None for point in data["points"])
            if len(points) != 3 or (any(points) and zero is None):
                raise ValueError("Invalid calibration points.")
            settings = cls(cutoff, height, zero, data.get("zero_captured_at"), points)
            settings.converter
            try:
                points = tuple(OpticalPoint(**p) if p is not None else None
                               for p in data.get("optical_points", (None, None)))
                mode = data.get("height_mode", "manual")
                locked = data.get("locked_height_cm")
                if locked is not None:
                    locked = finite_number(locked, "Locked height", 0.1, 10000)
                optical = replace(settings, optical_points=points, height_mode=mode, locked_height_cm=locked)
                fit = optical.optical_fit
                if mode not in ("manual", "auto", "locked") or (mode == "locked" and locked is None) or (mode == "auto" and not fit):
                    raise ValueError("Invalid grip height mode.")
            except (ValueError, TypeError, KeyError) as error:
                return settings, f"Force settings loaded. Optical settings need setup. {error}"
            return optical, "Configuration loaded."
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
            return cls(), f"Could not load config.json. {error}"

    def save(self, path):
        payload = self.to_dict()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                    prefix="config-", suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(payload, stream, indent=2, allow_nan=False)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
