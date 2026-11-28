import asyncio
from pathlib import Path

from force_conversion import ForceConverter
from force_plotter import ForcePlotter


CALIBRATION_ZERO_VOLTAGE = 0.560
REFERENCE_VOLTAGE = 10.0
REFERENCE_FORCE = 10.0


async def run_test():
    converter = ForceConverter(CALIBRATION_ZERO_VOLTAGE, REFERENCE_VOLTAGE, REFERENCE_FORCE)
    async with ForcePlotter(Path("measurements"), converter) as plotter:
        await plotter.closed.wait()


def main():
    try:
        asyncio.run(run_test())
    except (ValueError, OSError) as error:
        raise SystemExit(str(error)) from error
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
