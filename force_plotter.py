import asyncio
import time
import webbrowser
from pathlib import Path
from secrets import token_urlsafe

from aiohttp import WSMsgType, web
from openpyxl import Workbook
from plotly.offline import get_plotlyjs

from esp32_monitor import VoltageReading


PAGE = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Force vs. Time</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f4f5f6;color:#505761;font:15px system-ui,sans-serif}
main{max-width:1280px;margin:5vh auto;padding:0 3vw}
section{background:white;border:1px solid #d9dde1;border-radius:14px;overflow:hidden}
#chart{height:72vh;min-height:420px}footer{border-top:1px solid #e0e3e5;padding:16px 22px}
</style>
<main><section><div id="chart"></div><footer role="status">Connecting to the measurement stream…</footer></section></main>
<script src="./plotly.js"></script><script>
const chart = document.querySelector("#chart");
const statusLine = document.querySelector("footer");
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
  function send(action) {
    if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({action,count,generation}));
  }
  chart.on("plotly_buttonclicked", event => send(event.button.name || event.button.label.toLowerCase()));
  socket.onopen = () => send("read");
  let rendering = Promise.resolve();
  async function update(message) {
    if (message.action === "read") {
      if (message.x.length) {
        await Plotly.extendTraces(chart,{x:[message.x],y:[message.y]},[0]);
        count += message.x.length;
      }
      statusLine.textContent = [message.status, count + " samples", notice].filter(Boolean).join(" · ");
      polling = setTimeout(() => send("read"),100);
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
  socket.onclose = () => {clearTimeout(polling);statusLine.textContent = "Measurement stream disconnected.";};
  window.addEventListener("pagehide",() => socket.close());
}
connect();
</script></html>"""


class ForcePlotter:
    def __init__(self, output_directory: Path):
        self.output_directory = output_directory.resolve()
        self.generation = 0
        self.rows = []
        self.origin = None
        self.reset_time = 0.0
        self.last_force = None
        self.force_offset = 0.0
        self.ready = asyncio.Event()
        self.closed = asyncio.Event()
        self.status = "Waiting for measurements…"
        self.prefix = "/" + token_urlsafe(18)

    def plot(self, reading: VoltageReading, force: float):
        if reading.monotonic_time < self.reset_time:
            return
        if self.origin is None:
            self.origin = reading.monotonic_time
        self.last_force = force
        self.rows.append((reading.timestamp, reading.monotonic_time - self.origin,
                          reading.adc, reading.voltage, force - self.force_offset))
        self.status = "Recording measurements"

    def reset(self):
        self.generation += 1
        self.rows.clear()
        self.origin = None
        self.reset_time = time.monotonic()

    def save(self, rows):
        if not rows:
            return "There are no plotted samples to save."
        self.output_directory.mkdir(parents=True, exist_ok=True)
        start, end = (row[0].strftime("%d_%H%M%S_%y") for row in (rows[0], rows[-1]))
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
                    reply.update(x=[row[1] for row in batch], y=[row[4] for row in batch], status=self.status)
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
