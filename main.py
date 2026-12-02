import asyncio

from calibration_settings import application_directory
from force_plotter import ForcePlotter


async def run():
    directory = application_directory()
    async with ForcePlotter(directory / "measurements", directory / "config.json") as plotter:
        await plotter.closed.wait()


def main():
    try:
        asyncio.run(run())
    except (ValueError, OSError) as error:
        raise SystemExit(str(error)) from error
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
