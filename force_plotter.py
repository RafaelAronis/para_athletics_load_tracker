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
.serial-controls select,.serial-controls button{font:inherit;color:inherit;background:white;
  border:1px solid #cbd0d5;border-radius:6px;padding:7px 10px}
.serial-controls select{min-width:min(240px,100%);max-width:100%}
.serial-controls button{cursor:pointer}
.serial-controls button:disabled,.serial-controls select:disabled{opacity:.6;cursor:default}
#connect-port:not(:disabled){background:#485765;color:white;border-color:#485765}
</style>
<main><section>
<div class="serial-controls" role="group" aria-label="ESP32 connection">
  <label for="serial-port">Serial port</label>
  <select id="serial-port" disabled><option value="">Looking for ports…</option></select>
  <button id="refresh-ports" type="button" disabled>Refresh ports</button>
  <button id="connect-port" type="button" disabled>Connect</button>
</div>
<div id="chart"></div><footer role="status">Connecting to the measurement stream…</footer></section></main>
<script src="./plotly.js"></script><script>
const chart = document.querySelector("#chart");
const statusLine = document.querySelector("footer");
const portSelect = document.querySelector("#serial-port");
const refreshPorts = document.querySelector("#refresh-ports");
const connectPort = document.querySelector("#connect-port");
const axis = {gridcolor:"#e4e7ea", zerolinecolor:"#bec4ca", automargin:true};
const layout = {
  title:{text:"Force vs. Time", x:0.065, xanchor:"left"},
  paper_bgcolor:"white", plot_bgcolor:"white", font:{family:"Arial, sans-serif",color:"#505761"},
  margin:{l:75,r:28,t:130,b:65}, showlegend:false,
  xaxis:{...axis,title:{text:"Time (s)"},rangemode:"tozero"},
  yaxis:{...axis,title:{text:"Force (N)"}},
  updatemenus:[{type:"buttons",direction:"right",x:0,y:1.04,xanchor:"left",yanchor:"bottom",
    showactive:false,bgcolor:"white",bordercolor:"#cbd0d5",buttons:[
      {label:"Save to Excel",name:"save",method:"skip"},{label:"Clear Plot",name:"reset",method:"skip"},
      {label:"Zero Force",name:"tare",method:"skip"},
      {label:"Restore Original Zero",name:"cancel_tare",method:"skip"}]}]
};
function trace() {
  return {x:[],y:[],type:"scatter",mode:"lines+markers",line:{color:"#485765",width:2},
    marker:{size:3},hovertemplate:"%{x:.3f} s · %{y:.3f} N<extra></extra>"};
}
async function connect() {
  await Plotly.newPlot(chart,[trace()],layout,{responsive:true,displaylogo:false});
  const socket = new WebSocket(new URL("./stream",location.href).href.replace(/^http/,"ws"));
  let count = 0;
  let generation = 0;
  let notice = "";
  let polling;
  let activePort = null;
  let pending = false;
  let online = false;
  function updateControls() {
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
  chart.on("plotly_buttonclicked", event => send(event.button.name || event.button.label.toLowerCase()));
  socket.onopen = () => {
    online = true;
    serialAction("ports");
    send("read");
  };
  let rendering = Promise.resolve();
  async function update(message) {
    if (message.action === "read") {
      activePort = message.port;
      updateControls();
      if (message.x.length) {
        await Plotly.extendTraces(chart,{x:[message.x],y:[message.y]},[0]);
        count += message.x.length;
      }
      statusLine.textContent = [message.status, count + " samples", notice].filter(Boolean).join(" · ");
      polling = setTimeout(() => send("read"),100);
    } else if (["ports","connect_port","disconnect_port"].includes(message.action)) {
      activePort = message.port;
      if (message.ports) showPorts(message.ports);
      pending = false;
      updateControls();
      statusLine.textContent = message.status;
    } else if (message.action === "reset") {
      await Plotly.react(chart,[trace()],{...layout,xaxis:{...layout.xaxis,autorange:true},
        yaxis:{...layout.yaxis,autorange:true}});
      generation = message.generation;
      count = 0;
      notice = "Plot cleared.";
    } else {
      notice = message.status;
      statusLine.textContent = notice;
    }
  }
  socket.onmessage = event => {rendering = rendering.then(() => update(JSON.parse(event.data)));};
  socket.onclose = () => {clearTimeout(polling);online = false;updateControls();statusLine.textContent = "Measurement stream disconnected.";};
  window.addEventListener("pagehide",() => socket.close());
}
connect();
</script></html>"""


class ForcePlotter:
    def __init__(self, output_directory: Path, converter: ForceConverter):
        self.output_directory = output_directory.resolve()
        self.converter = converter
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

    def plot(self, reading: VoltageReading, force: float):
        if reading.monotonic_time < self.reset_time:
            return
        if self.origin is None:
            self.origin = reading.monotonic_time
        self.last_force = force
        self.rows.append((reading.timestamp, reading.monotonic_time - self.origin,
                          reading.adc, reading.voltage, force - self.force_offset))
        self.status = f"Recording measurements on {self.port}."

    def reset(self):
        self.generation += 1
        self.rows.clear()
        self.origin = None
        self.reset_time = time.monotonic()

    def save(self, rows):
        if not rows:
            return "There are no plotted samples to save."
        self.output_directory.mkdir(parents=True, exist_ok=True)
        start, end = (row[0].strftime("%m-%d-%Y_%H%M%S") for row in (rows[0], rows[-1]))
        stem = f"test_{start}_{end}"
        book = Workbook(write_only=True)
        sheet = book.create_sheet("Measurements")
        sheet.freeze_panes = "B2"
        for column, width in zip("ABCDE", (36, 20, 14, 16, 16)):
            sheet.column_dimensions[column].width = width
        sheet.append(("Local timestamp", "Elapsed time (s)", "ADC count", "Voltage (V)", "Force (N)"))
        for timestamp, elapsed, adc, voltage, force in rows:
            sheet.append((timestamp.isoformat(timespec="milliseconds"), elapsed, adc, voltage, force))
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

    async def _acquire(self, monitor):
        sos = butter(2, 5.0, fs=100.0, btype="lowpass", output="sos")
        filter_state = None

        try:
            while not self.stop_acquisition.is_set():
                reading = await asyncio.to_thread(monitor.read)
                if reading is not None and not self.stop_acquisition.is_set():
                    if filter_state is None:
                        filter_state = sosfilt_zi(sos) * reading.voltage

                    filtered_voltage, filter_state = sosfilt(
                        sos, [reading.voltage], zi=filter_state
                    )
                    force = self.converter.to_newtons(float(filtered_voltage[0]))
                    self.plot(reading, force)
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
                    reply.update(x=[row[1] for row in batch], y=[row[4] for row in batch], status=self.status, port=self.port)
                elif action in {"ports", "connect_port", "disconnect_port"}:
                    reply.update(await self._serial_command(action, command.get("port")))
                elif action == "reset":
                    self.reset()
                    reply["generation"] = self.generation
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
                        reply["status"] = await asyncio.to_thread(self.save, self.rows[:count] if current else [])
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
            return web.Response(text=PAGE, content_type="text/html")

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
