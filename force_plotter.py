import asyncio
import time
import webbrowser
from collections import defaultdict, deque
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from secrets import token_urlsafe
from statistics import mean, pstdev

import numpy as np
from aiohttp import WSMsgType, web
from plotly.offline import get_plotlyjs
from scipy.signal import butter, sosfilt, sosfilt_zi
from serial.tools import list_ports

from calibration_settings import CalibrationSettings, OpticalPoint, MAX_CUTOFF_HZ, MIN_CUTOFF_HZ, SAMPLE_RATE_HZ
from esp32_monitor import ESP32Monitor
from force_conversion import CalibrationPoint, finite_number
from measurement_store import MeasurementStore


OPTICAL_MAX_AGE = 0.25  # Five nominal 50 ms optical periods.


class ForcePlotter:
    def __init__(self, output_directory, config_path):
        self.output_directory = Path(output_directory)
        self.config_path = Path(config_path)
        self.settings, self.status = CalibrationSettings.load(self.config_path)
        self.converter = self.settings.converter
        self.optical_fit = self.settings.optical_fit
        self.distances = deque(maxlen=64)
        self.store = MeasurementStore()
        self.pending_rows = []
        self.flush_lock = asyncio.Lock()
        self.command_lock = asyncio.Lock()
        self.recent = deque(maxlen=6000)
        self.capture_samples = deque(maxlen=200)
        self.sequence = 0
        self.count = 0
        self.generation = 0
        self.origin = None
        self.latest = None
        self.port = None
        self.acquisition = None
        self.stop_acquisition = asyncio.Event()
        self.closed = asyncio.Event()
        self.socket = None
        self.tasks = set()
        self.edit_index = None
        self.edit_started = None
        self.runner = None
        self.prefix = "/" + token_urlsafe(18)
        self._configure_filter()

    def _configure_filter(self):
        self.filter_sos = butter(2, self.settings.cutoff_hz, fs=SAMPLE_RATE_HZ,
                                btype="lowpass", output="sos")
        self.filter_state = None
        self.capture_ready_at = time.monotonic() + max(1, 0.8 / self.settings.cutoff_hz)
        self.capture_samples.clear()

    def _live_capture(self):
        now = time.monotonic()
        lower_bound = max(now - 1, self.edit_started or 0)
        samples = [sample for sample in self.capture_samples if sample[0] >= lower_bound]
        if not samples:
            return {"adc": None, "std": None, "samples": 0, "ready": False, "reason": "Waiting for readings."}
        adc_values = [sample[1] for sample in samples]
        ready = (self.port is not None and now - samples[-1][0] < 0.4
                 and now >= self.capture_ready_at and len(samples) >= 20
                 and samples[-1][0] - samples[0][0] >= 0.5)
        saturated = any(sample[2] in (0, 4095) for sample in samples)
        deviation = pstdev(adc_values)
        midpoint = max(1, len(adc_values) // 2)
        first_half = adc_values[:midpoint]
        second_half = adc_values[midpoint:] or adc_values
        drift = abs(mean(first_half) - mean(second_half))
        within_half_noise = max(pstdev(first_half), pstdev(second_half))
        stable = drift <= max(1, 3 * within_half_noise)
        reason = "Ready to save."
        if not ready:
            reason = "Hold the force steady while readings settle."
        elif saturated:
            reason = "ADC reached its limit. Reduce the load or amplifier gain."
        elif not stable:
            reason = "The ADC is drifting. Hold the force steady."
        return {"adc": mean(adc_values), "std": deviation, "samples": len(samples),
                "ready": ready and not saturated and stable, "reason": reason}

    def _capture(self):
        capture = self._live_capture()
        if not capture["ready"]:
            raise ValueError(capture["reason"])
        return capture

    def _commit_settings(self, settings):
        converter = settings.converter
        settings.save(self.config_path)
        self.settings = settings
        self.converter = converter
        self.optical_fit = settings.optical_fit

    def _raw_distance(self, now):
        if self.distances and now - self.distances[-1][0] <= OPTICAL_MAX_AGE:
            return self.distances[-1][1]
        return None

    def _optical_height(self, raw):
        if raw is None or self.optical_fit is None:
            return None
        height = self.optical_fit["slope"] * raw + self.optical_fit["offset"]
        return height if 0.1 <= height <= 10000 else None

    def _optical_capture(self, now):
        start = max(now - 1, self.edit_started or 0)
        window = [(t, mm) for t, mm in self.distances if t >= start]
        if self._raw_distance(now) is None or not window:
            return {"mm": None, "ready": False, "reason": "Waiting for a valid optical reading."}
        values = [mm for _, mm in window]
        settled = (len(values) >= 5 and window[-1][0] - window[0][0] >= 0.5
                   and max(values) - min(values) <= 10)
        return {"mm": mean(values), "ready": settled,
                "reason": "Ready to save." if settled else "Hold the target still at the reference height."}

    def _record(self, reading):
        inputs = np.array([[reading.adc, reading.voltage]], dtype=float)
        if self.filter_state is None:
            self.filter_state = sosfilt_zi(self.filter_sos)[:, :, None] * inputs[0]
        values, self.filter_state = sosfilt(self.filter_sos, inputs, axis=0, zi=self.filter_state)
        adc, voltage = map(float, values[0])
        force = None
        now = reading.monotonic_time
        if reading.distance_mm is not None:
            if self._raw_distance(now) is None or not 1 <= reading.distance_mm <= 65534:
                self.distances.clear()
            if 1 <= reading.distance_mm <= 65534:
                self.distances.append((now, reading.distance_mm))
        mode = self.settings.height_mode
        if mode == "auto":
            height = self._optical_height(self._raw_distance(now))
        elif mode == "locked":
            height = self.settings.locked_height_cm
        else:
            height = self.settings.grip_height_cm
        if self.converter is not None and self.settings.zero_adc is not None and height is not None:
            force = self.converter.to_newtons(adc, self.settings.zero_adc, height)
        if self.origin is None:
            self.origin = reading.monotonic_time
        self.sequence += 1
        self.count += 1
        row = (self.sequence, reading.timestamp.isoformat(timespec="milliseconds"),
               reading.monotonic_time - self.origin, reading.adc, reading.voltage, force, voltage,
               self.settings.cutoff_hz, adc, height, self.settings.zero_adc,
               self.converter.sensitivity if self.converter else None, reading.distance_mm, mode)
        self.recent.append(row)
        self.pending_rows.append((self.generation, row))
        self.capture_samples.append((reading.monotonic_time, adc, reading.adc))
        self.latest = {"adc": reading.adc, "filtered_adc": adc, "force": force, "voltage": reading.voltage}

    async def _flush(self):
        async with self.flush_lock:
            if not self.pending_rows:
                return
            pending, self.pending_rows = self.pending_rows, []
            groups = defaultdict(list)
            for generation, row in pending:
                groups[generation].append(row)
            try:
                for generation, rows in groups.items():
                    await asyncio.to_thread(self.store.append, generation, rows)
            except BaseException:
                self.pending_rows = pending + self.pending_rows
                raise

    async def _acquire(self, monitor):
        try:
            while not self.stop_acquisition.is_set():
                reading = await asyncio.to_thread(monitor.read)
                if reading is not None and not self.stop_acquisition.is_set():
                    self._record(reading)
                    if len(self.pending_rows) >= 32:
                        await self._flush()
        except (OSError, ValueError, RuntimeError) as error:
            self.status = f"Acquisition stopped. {error}"
        except Exception as error:
            self.status = f"Could not record measurements. {error}"
        finally:
            try:
                await self._flush()
            finally:
                await asyncio.to_thread(monitor.close)
                self.port = None
                self.distances.clear()
                self.latest = None
                self.capture_samples.clear()
                self.edit_index = None
                self.edit_started = None

    async def _disconnect(self):
        if self.acquisition is not None:
            self.stop_acquisition.set()
            await self.acquisition
            self.acquisition = None

    async def _ports(self):
        ports = await asyncio.to_thread(list_ports.comports)
        return [{"device": port.device, "description": port.description} for port in sorted(ports)]

    async def _connect(self, port):
        if self.port is not None:
            raise ValueError("Disconnect the active serial port first.")
        if port not in [item["device"] for item in await self._ports()]:
            raise ValueError("Select an available serial port.")
        await self._disconnect()
        monitor = ESP32Monitor(port)
        try:
            await asyncio.to_thread(monitor.start)
        except BaseException:
            await asyncio.to_thread(monitor.close)
            raise
        self._configure_filter()
        self.latest = None
        self.port = port
        self.stop_acquisition.clear()
        self.acquisition = asyncio.create_task(self._acquire(monitor))
        self.status = f"Recording on {port}."

    def _read(self, command):
        cursor = int(command.get("cursor", 0))
        reset = command.get("generation") != self.generation
        if self.recent and cursor < self.recent[0][0] - 1:
            reset = True
        if reset:
            cursor = 0
        rows = [row for row in self.recent if row[0] > cursor][:2000]
        now = time.monotonic()
        raw = self._raw_distance(now)
        live = self.latest
        if live and self.settings.height_mode == "auto" and raw is None:
            live = {**live, "force": None}
        return {"raw_mm": raw, "optical_height_cm": self._optical_height(raw),
                "optical_capture": self._optical_capture(now), "rows": rows, "cursor": rows[-1][0] if rows else cursor,
                "generation": self.generation, "reset": reset, "count": self.count,
                "elapsed": self.recent[-1][2] if self.recent else 0,
                "port": self.port, "status": self.status, "live": live,
                "capture": self._live_capture(), "editing": self.edit_index}

    async def _execute(self, command):
        action = command.get("action")
        if action == "read":
            return self._read(command)
        if action == "history":
            start = finite_number(command.get("start", 0), "Start time", 0)
            end = finite_number(command.get("end", self.recent[-1][2] if self.recent else 0), "End time", start)
            maximum_id, generation = self.sequence, self.generation
            await self._flush()
            rows = await asyncio.to_thread(self.store.history, generation, maximum_id, start, end)
            return {"rows": rows, "generation": generation}
        async with self.command_lock:
            return await self._change(command)

    async def _change(self, command):
        action = command.get("action")
        if action == "state":
            return {"config": self.settings.to_dict(), "ports": await self._ports(), "status": self.status}
        if action == "ports":
            return {"ports": await self._ports(), "status": "Serial ports refreshed."}
        if action == "connect":
            await self._connect(command.get("port"))
            return {"status": self.status}
        if action == "disconnect":
            await self._disconnect()
            self.status = "Disconnected."
            return {"status": self.status}
        if action in ("begin_edit", "begin_optical"):
            optical = action == "begin_optical"
            if self.port is None:
                raise ValueError("Connect the ESP32 before editing a calibration point.")
            if not optical and self.settings.zero_adc is None:
                raise ValueError("Capture zero before adding known loads.")
            index = command.get("index")
            if type(index) is not int or index not in range(2 if optical else 3):
                raise ValueError("Choose a valid calibration point.")
            if self.edit_index is not None:
                raise ValueError("Save or cancel the current point first.")
            self.edit_index = f"optical-{index}" if optical else index
            self.edit_started = time.monotonic()
            if optical:
                return {"status": "Enter the measured grip height and hold the target still."}
            return {"status": "Apply the force, enter height and force, then click Save when stable."}
        if action == "cancel_edit":
            self.edit_index = self.edit_started = None
            return {"status": "Edits cancelled.", "config": self.settings.to_dict()}
        if action == "save_point":
            index = command.get("index")
            if type(index) is not int or index != self.edit_index:
                raise ValueError("Click Edit on the point before saving.")
            height = finite_number(command.get("height_cm"), "Height (cm)", 0.1, 10000)
            force = finite_number(command.get("force_n"), "Force (N)")
            capture = self._capture()
            point = CalibrationPoint(height, force, capture["adc"], self.settings.zero_adc,
                                     capture["std"], capture["samples"], datetime.now().astimezone().isoformat())
            if abs(point.delta_adc) < max(0.5, 2 * point.adc_std):
                raise ValueError("The ADC change is too small compared with the noise. Apply a larger known force.")
            points = list(self.settings.points)
            points[index] = point
            self._commit_settings(replace(self.settings, points=tuple(points)))
            self.edit_index = self.edit_started = None
            message = "Point saved to config.json."
            if self.converter:
                message += " Calibration applied to new measurements."
            return {"status": message, "config": self.settings.to_dict()}
        if action == "save_optical":
            index = command.get("index")
            if type(index) is not int or index not in range(2) or self.edit_index != f"optical-{index}":
                raise ValueError("Click Edit on the optical point before saving.")
            capture = self._optical_capture(time.monotonic())
            if not capture["ready"]:
                raise ValueError(capture["reason"])
            points = list(self.settings.optical_points)
            points[index] = OpticalPoint(command.get("height_cm"), capture["mm"])
            self._commit_settings(replace(self.settings, optical_points=tuple(points)))
            self.edit_index = self.edit_started = None
            return {"status": "Optical point saved.", "config": self.settings.to_dict()}
        if action == "capture_zero":
            if self.edit_index is not None:
                raise ValueError("Save or cancel the current point before capturing zero.")
            capture = self._capture()
            self._commit_settings(replace(self.settings, zero_adc=capture["adc"],
                                          zero_captured_at=datetime.now().astimezone().isoformat()))
            return {"status": "Zero captured and saved.", "config": self.settings.to_dict()}
        if action == "set_height":
            height = finite_number(command.get("height_cm"), "Grip height (cm)", 0.1, 10000)
            self._commit_settings(replace(self.settings, grip_height_cm=height, height_mode="manual"))
            return {"status": f"Grip height saved at {height:g} cm.", "config": self.settings.to_dict()}
        if action == "set_height_mode":
            mode = command.get("mode")
            settings = self.settings
            if mode == "locked":
                height = self._optical_height(self._raw_distance(time.monotonic()))
                if height is None:
                    raise ValueError("A calibrated, current optical reading is needed to lock the height.")
                settings = replace(settings, locked_height_cm=height)
            elif mode == "auto":
                if self.optical_fit is None:
                    raise ValueError("Save both optical calibration points first.")
            elif mode != "manual":
                raise ValueError("Unknown grip height mode.")
            self._commit_settings(replace(settings, height_mode=mode))
            return {"status": "Grip height mode saved.", "config": self.settings.to_dict()}
        if action == "set_cutoff":
            if self.edit_index is not None:
                raise ValueError("Save or cancel the calibration point before changing the filter.")
            cutoff = finite_number(command.get("cutoff_hz"), "Cutoff (Hz)", MIN_CUTOFF_HZ, MAX_CUTOFF_HZ)
            changed = cutoff != self.settings.cutoff_hz
            self._commit_settings(replace(self.settings, cutoff_hz=cutoff))
            if changed:
                self._configure_filter()
            return {"status": f"Filter cutoff saved at {cutoff:g} Hz.", "config": self.settings.to_dict()}
        if action == "check_load":
            if self.converter is None or self.settings.zero_adc is None:
                raise ValueError("Save all three calibration points first.")
            height = finite_number(command.get("height_cm"), "Height (cm)", 0.1, 10000)
            expected = finite_number(command.get("force_n"), "Force (N)")
            capture = self._capture()
            measured = self.converter.to_newtons(capture["adc"], self.settings.zero_adc, height)
            return {"status": f"Expected {expected:.3f} N · Measured {measured:.3f} N · "
                              f"Absolute error {abs(measured - expected):.3f} N"}
        if action == "reset":
            await self._flush()
            self.generation += 1
            self.count = 0
            self.origin = None
            self.recent.clear()
            return {"status": "Plot cleared. A new recording has started.", "generation": self.generation}
        if action == "export":
            maximum_id, generation = self.sequence, self.generation
            await self._flush()
            path = await asyncio.to_thread(self.store.export, self.output_directory, generation, maximum_id)
            return {"status": f"Excel file saved to {path}"}
        raise ValueError("Unknown action.")

    async def _reply(self, socket, command):
        request_id = command.get("id")
        try:
            response = await self._execute(command)
            payload = {"id": request_id, "ok": True, **response}
        except (ValueError, OSError, KeyError, TypeError) as error:
            payload = {"id": request_id, "ok": False, "error": str(error)}
        except Exception as error:
            payload = {"id": request_id, "ok": False, "error": f"Operation failed. {error}"}
        if not socket.closed:
            await socket.send_json(payload)

    async def _stream(self, request):
        if self.socket is not None or request.headers.get("Origin") != self.address:
            raise web.HTTPForbidden()
        socket = web.WebSocketResponse(heartbeat=25, max_msg_size=16384)
        await socket.prepare(request)
        self.socket = socket
        try:
            async for message in socket:
                if message.type != WSMsgType.TEXT:
                    break
                try:
                    command = message.json()
                    if not isinstance(command, dict):
                        raise ValueError("Invalid command.")
                except ValueError:
                    continue
                task = asyncio.create_task(self._reply(socket, command))
                self.tasks.add(task)
                task.add_done_callback(self.tasks.discard)
        finally:
            if self.tasks:
                await asyncio.gather(*tuple(self.tasks), return_exceptions=True)
            await self._disconnect()
            self.socket = None
            self.closed.set()
        return socket

    async def __aenter__(self):
        assets = Path(__file__).resolve().parent / "web"
        plotly_script = get_plotlyjs()

        async def page(request):
            return web.FileResponse(assets / "index.html")

        async def plotly(request):
            return web.Response(text=plotly_script, content_type="application/javascript")

        async def favicon(request):
            root = Path(__file__).resolve().parent
            for candidate in (root / "docs/images/logo.png", root / "docs/logo/logo.png", root / "favicon.png"):
                if candidate.is_file():
                    return web.FileResponse(candidate)
            return web.Response(status=204)

        app = web.Application()
        app.add_routes([web.get(self.prefix + "/", page), web.get(self.prefix + "/plotly.js", plotly),
                        web.get(self.prefix + "/stream", self._stream), web.get(self.prefix + "/favicon.png", favicon)])
        app.router.add_static(self.prefix + "/assets/", assets, show_index=False)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        await web.TCPSite(self.runner, "127.0.0.1", 0).start()
        self.address = f"http://127.0.0.1:{self.runner.addresses[0][1]}"
        url = self.address + self.prefix + "/"
        print(f"Open {url}. Close the tab to finish.", flush=True)
        await asyncio.to_thread(webbrowser.open_new_tab, url)
        return self

    async def __aexit__(self, *exception):
        await self._disconnect()
        if self.runner is not None:
            await self.runner.cleanup()
        await self._flush()
        self.store.close()
