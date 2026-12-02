import asyncio
import time
import webbrowser
from pathlib import Path
from secrets import token_urlsafe

from aiohttp import WSMsgType, web
from openpyxl import Workbook
from plotly.offline import get_plotlyjs
from scipy.signal import butter, sosfilt, sosfilt_zi

from serial.tools import list_ports

from esp32_monitor import ESP32Monitor, VoltageReading
from force_conversion import ForceConverter


SAMPLE_RATE_HZ = 100.0
DEFAULT_CUTOFF_HZ = 5.0
MIN_CUTOFF_HZ = 0.1
MAX_CUTOFF_HZ = SAMPLE_RATE_HZ / 2 - 0.1


PAGE = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Para Athletics Load Tracker</title>
<link rel="icon" type="image/png" href="./favicon.png">
<style>
*{box-sizing:border-box}body{margin:0;background:#f4f5f6;color:#505761;font:15px system-ui,sans-serif}
main{max-width:1280px;margin:5vh auto;padding:0 3vw}
section{background:white;border:1px solid #d9dde1;border-radius:14px;overflow:hidden}
#chart{height:72vh;min-height:420px}footer{border-top:1px solid #e0e3e5;padding:16px 22px}
.serial-controls{display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding:16px 22px;
  border-bottom:1px solid #e0e3e5;background:#fafbfc}
.serial-controls label{font-weight:600}
.plot-controls{display:flex;flex-wrap:wrap;align-items:center;gap:8px 18px;padding:12px 22px}
.plot-controls label{display:inline-flex;align-items:center;gap:5px;cursor:pointer}
.filter-controls{display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding:0 22px 10px}
.filter-controls label{font-weight:600}
.filter-controls input{width:90px}
.filter-controls input,.filter-controls button,.serial-controls select,.serial-controls button{font:inherit;color:inherit;background:white;
  border:1px solid #cbd0d5;border-radius:6px;padding:7px 10px}
.serial-controls select{min-width:min(240px,100%);max-width:100%}
.filter-controls button,.serial-controls button{cursor:pointer}
.filter-controls button:disabled,.serial-controls button:disabled,.serial-controls select:disabled{opacity:.6;cursor:default}
#connect-port:not(:disabled){background:#485765;color:white;border-color:#485765}
</style>
<main><section>
<div class="serial-controls" role="group" aria-label="ESP32 connection">
  <label for="serial-port">Serial port</label>
  <select id="serial-port" disabled><option value="">Looking for ports…</option></select>
  <button id="refresh-ports" type="button" disabled>Refresh ports</button>
  <button id="connect-port" type="button" disabled>Connect</button>
</div>
<div class="plot-controls" role="group" aria-label="Signals to plot">
  <strong>Plot</strong>
  <label><input type="checkbox" value="force" checked> Force (N)</label>
  <label><input type="checkbox" value="adc"> ADC count</label>
  <label><input type="checkbox" value="voltage"> Voltage (V)</label>
  <label><input type="checkbox" value="filtered_voltage"> Filtered voltage (V)</label>
</div>
<form id="filter-controls" class="filter-controls">
  <label for="cutoff-hz">Digital filter cutoff (Hz)</label>
  <input id="cutoff-hz" type="number" min="__MIN_CUTOFF__" max="__MAX_CUTOFF__"
    step="any" value="__DEFAULT_CUTOFF__" required disabled>
  <button id="apply-cutoff" type="submit" disabled>Apply</button>
  <output id="active-cutoff" for="cutoff-hz" aria-live="polite">Active: __DEFAULT_CUTOFF__ Hz</output>
</form>
<div id="chart"></div><footer role="status">Connecting to the measurement stream…</footer></section></main>
<script src="./plotly.js"></script><script>
const chart = document.querySelector("#chart");
const statusLine = document.querySelector("footer");
const portSelect = document.querySelector("#serial-port");
const refreshPorts = document.querySelector("#refresh-ports");
const connectPort = document.querySelector("#connect-port");
const filterForm = document.querySelector("#filter-controls");
const cutoffInput = document.querySelector("#cutoff-hz");
const cutoffButton = document.querySelector("#apply-cutoff");
const activeCutoff = document.querySelector("#active-cutoff");
const axis = {gridcolor:"#e4e7ea", zerolinecolor:"#bec4ca", automargin:true};
const signals = [
  {key:"force", title:"Force (N)", unit:"N", digits:3, color:"#485765"},
  {key:"adc", title:"ADC count", unit:"", digits:0, color:"#2466a2"},
  {key:"voltage", title:"Voltage (V)", unit:"V", digits:3, color:"#a14b26"},
  {key:"filtered_voltage", title:"Filtered voltage (V)", unit:"V", digits:3, color:"#20765e"}
];
const signalInputs = [...document.querySelectorAll(".plot-controls input")];
const layout = {
  title:{text:"Measurements vs. Time", x:0.065, xanchor:"left"},
  paper_bgcolor:"white", plot_bgcolor:"white", font:{family:"Arial, sans-serif",color:"#505761"},
  margin:{l:75,r:28,t:130,b:65}, showlegend:false,
  xaxis:{...axis,title:{text:"Time (s)"},rangemode:"tozero"},
  updatemenus:[{type:"buttons",direction:"right",x:0,y:1.04,xanchor:"left",yanchor:"bottom",
    showactive:false,bgcolor:"white",bordercolor:"#cbd0d5",buttons:[
      {label:"Save to Excel",name:"save",method:"skip"},{label:"Clear Plot",name:"reset",method:"skip"},
      {label:"Zero Force",name:"tare",method:"skip"},
      {label:"Restore Original Zero",name:"cancel_tare",method:"skip"}]}]
};
async function connect() {
  const samples = {time:[], ...Object.fromEntries(signals.map(({key}) => [key, []]))};
  const config = {responsive:true,displaylogo:false};
  let count = 0;
  let generation = 0;
  let revision = 0;

  function figure() {
    const selected = signals.filter((_, index) => signalInputs[index].checked);
    const gap = 0.04;
    const height = (1 - gap * (selected.length - 1)) / selected.length;
    const axes = {};
    const traces = selected.map(({key, title, unit, digits, color}, index) => {
      const suffix = index === 0 ? "" : String(index + 1);
      const bottom = index * (height + gap);
      axes["yaxis" + suffix] = {...axis, title:{text:title},
        domain:[bottom, Math.min(1, bottom + height)], uirevision:key + ":" + generation};
      return {x:samples.time, y:samples[key], type:"scatter", mode:"lines+markers",
        name:title, yaxis:"y" + suffix, line:{color,width:2}, marker:{size:3},
        hovertemplate:"%{x:.3f} s · %{y:." + digits + "f}" + (unit ? " " + unit : "") + "<extra></extra>"};
    });
    return {traces, layout:{...layout, ...axes, xaxis:{...layout.xaxis},
      height:Math.max(420, Math.round(window.innerHeight * 0.72), 140 + 130 * selected.length),
      datarevision:++revision, uirevision:generation}};
  }
  function updateSignalControls() {
    const onlyOne = signalInputs.filter(input => input.checked).length === 1;
    for (const input of signalInputs) input.disabled = onlyOne && input.checked;
  }
  function render() {
    const next = figure();
    return Plotly.react(chart, next.traces, next.layout, config);
  }
  updateSignalControls();
  const initial = figure();
  await Plotly.newPlot(chart, initial.traces, initial.layout, config);
  const socket = new WebSocket(new URL("./stream",location.href).href.replace(/^http/,"ws"));
  let notice = "";
  let polling;
  let activePort = null;
  let pending = false;
  let online = false;
  let cutoffPending = false;
  function updateControls() {
    cutoffInput.disabled = !online || cutoffPending;
    cutoffButton.disabled = cutoffInput.disabled;
    refreshPorts.disabled = !online || pending;
    portSelect.disabled = !online || pending || Boolean(activePort) || portSelect.options.length < 2;
    connectPort.disabled = !online || pending || (!activePort && !portSelect.value);
    connectPort.textContent = activePort ? "Disconnect" : "Connect";
  }
  function send(action, details = {}) {
    if (socket.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({action,count,generation,...details}));
    }
  }
  function serialAction(action, details) {
    pending = true;
    notice = "";
    updateControls();
    send(action, details);
  }
  function showPorts(ports) {
    const selected = activePort || portSelect.value;
    portSelect.replaceChildren(new Option(ports.length ? "Select a serial port" : "No serial ports found", ""));
    for (const {device, description} of ports) {
      portSelect.add(new Option(description ? device + " — " + description : device, device));
    }
    if (ports.some(port => port.device === selected)) portSelect.value = selected;
    else if (ports.length === 1) portSelect.value = ports[0].device;
  }
  refreshPorts.onclick = () => serialAction("ports");
  portSelect.onchange = updateControls;
  connectPort.onclick = () => activePort ? serialAction("disconnect_port")
    : serialAction("connect_port", {port:portSelect.value});
  filterForm.onsubmit = event => {
    event.preventDefault();
    if (!online || cutoffPending || !filterForm.reportValidity()) return;
    const cutoff = cutoffInput.valueAsNumber;
    cutoffPending = true;
    updateControls();
    send("set_cutoff", {cutoff_hz:cutoff});
  };
  chart.on("plotly_buttonclicked", event => send(event.button.name || event.button.label.toLowerCase()));
  socket.onopen = () => {
    online = true;
    serialAction("ports");
    send("read");
  };
  let rendering = Promise.resolve();
  function enqueue(work) {
    rendering = rendering.then(work).catch(error => {
      console.error("Measurement display error", error);
      statusLine.textContent = "Could not update the chart. " + error.message;
    });
  }
  for (const input of signalInputs) {
    input.onchange = () => {
      updateSignalControls();
      enqueue(render);
    };
  }
  window.addEventListener("resize", () => enqueue(render));
  async function update(message) {
    if (message.action === "read") {
      activePort = message.port;
      updateControls();
      try {
        if (message.x.length) {
          samples.time.push(...message.x);
          for (const {key} of signals) samples[key].push(...message.signals[key]);
          count += message.x.length;
          await render();
        }
        statusLine.textContent = [message.status, count + " samples", notice].filter(Boolean).join(" · ");
      } finally {
        if (online) polling = setTimeout(() => send("read"),100);
      }
    } else if (["ports","connect_port","disconnect_port"].includes(message.action)) {
      activePort = message.port;
      if (message.ports) showPorts(message.ports);
      pending = false;
      updateControls();
      statusLine.textContent = message.status;
    } else if (message.action === "set_cutoff") {
      cutoffPending = false;
      updateControls();
      activeCutoff.textContent = "Active: " + message.cutoff_hz + " Hz";
      notice = message.status;
      statusLine.textContent = notice;
    } else if (message.action === "reset") {
      generation = message.generation;
      count = 0;
      for (const series of Object.values(samples)) series.length = 0;
      notice = "Plot cleared.";
      await render();
    } else {
      notice = message.status;
      statusLine.textContent = notice;
    }
  }
  socket.onmessage = event => enqueue(() => update(JSON.parse(event.data)));
  socket.onclose = () => {clearTimeout(polling);online = false;updateControls();statusLine.textContent = "Measurement stream disconnected.";};
  window.addEventListener("pagehide",() => socket.close());
}
connect().catch(error => {
  console.error("Could not start the measurement display", error);
  statusLine.textContent = "Could not start the chart. " + error.message;
});
</script></html>"""


class ForcePlotter:
    def __init__(self, output_directory: Path, converter: ForceConverter):
        self.output_directory = output_directory.resolve()
        self.converter = converter
        self.cutoff_hz = DEFAULT_CUTOFF_HZ
        self.filter_sos = butter(2, self.cutoff_hz, fs=SAMPLE_RATE_HZ, btype="lowpass", output="sos")
        self.port = None
        self.acquisition = None
        self.stop_acquisition = asyncio.Event()
        self.generation = 0
        self.rows = []
        self.origin = None
        self.reset_time = 0.0
        self.last_force = None
        self.force_offset = 0.0
        self.ready = asyncio.Event()
        self.closed = asyncio.Event()
        self.status = "Select a serial port and click Connect."
        self.prefix = "/" + token_urlsafe(18)

    def plot(self, reading: VoltageReading, force: float, filtered_voltage: float):
        if reading.monotonic_time < self.reset_time:
            return
        if self.origin is None:
            self.origin = reading.monotonic_time
        self.last_force = force
        self.rows.append((reading.timestamp, reading.monotonic_time - self.origin,
                          reading.adc, reading.voltage, force - self.force_offset, filtered_voltage,
                          self.cutoff_hz))
        self.status = f"Recording measurements on {self.port}."

    def reset(self):
        self.generation += 1
        self.rows.clear()
        self.origin = None
        self.reset_time = time.monotonic()

    def save(self, rows):
        if not rows:
            return "There are no recorded samples to save."
        self.output_directory.mkdir(parents=True, exist_ok=True)
        start, end = (row[0].strftime("%m-%d-%Y_%H%M%S") for row in (rows[0], rows[-1]))
        stem = f"test_{start}_{end}"
        book = Workbook(write_only=True)
        sheet = book.create_sheet("Measurements")
        sheet.freeze_panes = "B2"
        for column, width in zip("ABCDEFG", (36, 20, 14, 16, 16, 24, 24)):
            sheet.column_dimensions[column].width = width
        sheet.append(("Local timestamp", "Elapsed time (s)", "ADC count", "Voltage (V)",
                      "Force (N)", "Filtered voltage (V)", "Digital cutoff (Hz)"))
        for timestamp, *measurements in rows:
            sheet.append((timestamp.isoformat(timespec="milliseconds"), *measurements))
        index = 1
        while True:
            suffix = "" if index == 1 else f"_{index}"
            path = self.output_directory / f"{stem}{suffix}.xlsx"
            try:
                stream = path.open("xb")
                break
            except FileExistsError:
                index += 1
        try:
            with stream:
                book.save(stream)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return f"Excel file saved to {path}"

    def _set_cutoff(self, cutoff):
        if type(cutoff) not in (int, float) or not MIN_CUTOFF_HZ <= cutoff <= MAX_CUTOFF_HZ:
            return f"Enter a cutoff between {MIN_CUTOFF_HZ:g} and {MAX_CUTOFF_HZ:g} Hz."
        if cutoff != self.cutoff_hz:
            self.filter_sos = butter(2, cutoff, fs=SAMPLE_RATE_HZ, btype="lowpass", output="sos")
            self.cutoff_hz = cutoff
        return f"Digital filter cutoff set to {cutoff:g} Hz."

    async def _acquire(self, monitor):
        sos = None
        voltage = None
        filter_state = None

        try:
            while not self.stop_acquisition.is_set():
                reading = await asyncio.to_thread(monitor.read)
                if reading is not None and not self.stop_acquisition.is_set():
                    if sos is not self.filter_sos:
                        sos = self.filter_sos
                        baseline = reading.voltage if voltage is None else voltage
                        filter_state = sosfilt_zi(sos) * baseline

                    filtered_voltage, filter_state = sosfilt(
                        sos, [reading.voltage], zi=filter_state
                    )
                    voltage = float(filtered_voltage[0])
                    force = self.converter.to_newtons(voltage)
                    self.plot(reading, force, voltage)
        except OSError as error:
            self.status = f"Connection to {monitor.port} lost. Check the USB cable and refresh ports. {error}"
        finally:
            try:
                await asyncio.to_thread(monitor.close)
            except OSError as error:
                self.status = f"Could not close {monitor.port}: {error}"
            finally:
                self.port = None

    async def _disconnect(self):
        if self.acquisition is not None:
            self.stop_acquisition.set()
            await self.acquisition
            self.acquisition = None

    async def _serial_command(self, action, selected):
        if action == "disconnect_port":
            port = self.port
            await self._disconnect()
            if port and not self.status.startswith("Could not close"):
                self.status = f"Disconnected from {port}."
            return {"port": self.port, "status": self.status}

        try:
            ports = [
                {"device": info.device, "description": info.description if info.description != "n/a" else ""}
                for info in sorted(await asyncio.to_thread(list_ports.comports))
            ]
        except OSError as error:
            self.status = f"Could not list serial ports. Try Refresh ports. {error}"
            return {"port": self.port, "status": self.status}

        if action == "ports":
            if self.port is None:
                self.status = ("Select a serial port and click Connect." if ports else
                               "No serial ports found. Plug in the ESP32 and click Refresh ports.")
            return {"ports": ports, "port": self.port, "status": self.status}

        if self.port is not None:
            return {"port": self.port, "status": self.status}
        if not any(selected == info["device"] for info in ports):
            self.status = "That port is no longer available. Select a port or click Refresh ports."
            return {"ports": ports, "port": None, "status": self.status}

        await self._disconnect()
        monitor = ESP32Monitor(selected)
        try:
            await asyncio.to_thread(monitor.start)
        except OSError as error:
            try:
                await asyncio.to_thread(monitor.close)
            except OSError:
                pass
            self.status = f"Could not open {selected}. Check the USB cable and close other apps using the port. {error}"
        else:
            self.last_force = None
            self.port = selected
            self.status = f"Connected to {selected}. Waiting for measurements…"
            self.stop_acquisition.clear()
            self.acquisition = asyncio.create_task(self._acquire(monitor))
        return {"port": self.port, "status": self.status}

    async def _stream(self, request):
        if self.ready.is_set() or request.headers.get("Origin") != self.address:
            raise web.HTTPForbidden()
        socket = web.WebSocketResponse(heartbeat=25)
        await socket.prepare(request)
        self.ready.set()
        try:
            async for message in socket:
                if message.type != WSMsgType.TEXT:
                    break
                command = message.json()
                action = command["action"]
                count = max(0, min(int(command["count"]), len(self.rows)))
                reply = {"action": action}
                current = command["generation"] == self.generation
                if action == "read":
                    if not current:
                        count = 0
                    batch = self.rows[count:count + 2000]
                    reply.update(
                        x=[row[1] for row in batch],
                        signals={
                            "adc": [row[2] for row in batch],
                            "voltage": [row[3] for row in batch],
                            "force": [row[4] for row in batch],
                            "filtered_voltage": [row[5] for row in batch],
                        },
                        status=self.status,
                        port=self.port,
                    )
                elif action in {"ports", "connect_port", "disconnect_port"}:
                    reply.update(await self._serial_command(action, command.get("port")))
                elif action == "reset":
                    self.reset()
                    reply["generation"] = self.generation
                elif action == "set_cutoff":
                    status = self._set_cutoff(command.get("cutoff_hz"))
                    reply.update(status=status, cutoff_hz=self.cutoff_hz)
                elif action == "tare":
                    if self.last_force is None:
                        reply["status"] = "Wait for the first reading before zeroing the force."
                    else:
                        self.force_offset = self.last_force
                        reply["status"] = "Current force reading set as zero."
                elif action == "cancel_tare":
                    self.force_offset = 0.0
                    reply["status"] = "Original force zero restored."
                elif action == "save":
                    try:
                        reply["status"] = await asyncio.to_thread(self.save, self.rows.copy())
                    except OSError as error:
                        reply["status"] = f"Could not save the Excel file: {error}"
                await socket.send_json(reply)
        finally:
            try:
                await self._disconnect()
            finally:
                self.closed.set()
        return socket

    async def __aenter__(self):
        
        script = get_plotlyjs()

        async def page(request):
            html = (PAGE.replace("__MIN_CUTOFF__", f"{MIN_CUTOFF_HZ:g}")
                    .replace("__MAX_CUTOFF__", f"{MAX_CUTOFF_HZ:g}")
                    .replace("__DEFAULT_CUTOFF__", f"{self.cutoff_hz:g}"))
            return web.Response(text=html, content_type="text/html")

        async def javascript(request):
            return web.Response(text=script, content_type="application/javascript")

        app = web.Application()
        app.add_routes([web.get(self.prefix + "/", page), web.get(self.prefix + "/plotly.js", javascript),
                        web.get(self.prefix + "/stream", self._stream)])
        logo_path = Path(__file__).resolve().parent / "docs" / "images" / "logo.png"
        async def favicon(request):
            return web.FileResponse(logo_path)

        app.router.add_get(self.prefix + "/favicon.png", favicon)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        await web.TCPSite(self.runner, "127.0.0.1", 0).start()
        self.address = f"http://127.0.0.1:{self.runner.addresses[0][1]}"
        url = self.address + self.prefix + "/"
        print(f"Open {url} to start the test. Close the tab to finish.", flush=True)
        await asyncio.to_thread(webbrowser.open_new_tab, url)
        return self

    async def __aexit__(self, *exception):
        await self.runner.cleanup()
