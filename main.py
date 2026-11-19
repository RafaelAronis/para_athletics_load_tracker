import argparse
import asyncio
from pathlib import Path

from serial import SerialException

from esp32_monitor import ESP32Monitor
from force_conversion import ForceConverter
from force_plotter import ForcePlotter


async def run_test(options):
    converter = ForceConverter(options.zero_voltage, options.reference_voltage, options.reference_force)
    monitor = ESP32Monitor(options.port)
    plotter = ForcePlotter(options.output)

    async with plotter:
        await plotter.ready.wait()
        try:
            monitor.start()
            while not plotter.closed.is_set():
                reading = await asyncio.to_thread(monitor.read)
                if reading is not None:
                    force = converter.to_newtons(reading.voltage)
                    plotter.plot(reading, force)
        except SerialException as error:
            plotter.status = f"Serial error. Check the port and cable. {error}"
            await plotter.closed.wait()
        finally:
            monitor.close()


def main():
    parser = argparse.ArgumentParser(description="Live ESP32 strain gauge acquisition")
    parser.add_argument("--port", required=True, help="Serial port, for example COM5")
    parser.add_argument("--zero-voltage", type=float, required=True, help="Unloaded voltage in V")
    parser.add_argument("--reference-voltage", type=float, required=True, help="Voltage under the reference load in V")
    parser.add_argument("--reference-force", type=float, required=True, help="Signed reference load in N")
    parser.add_argument("--output", type=Path, default=Path("measurements"), help="Excel output directory")
    try:
        asyncio.run(run_test(parser.parse_args()))
    except (SerialException, ValueError, OSError) as error:
        parser.exit(1, f"{error}\n")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
