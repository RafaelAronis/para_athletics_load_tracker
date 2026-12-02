const element = id => document.getElementById(id);
const chart = element('chart');
const dialog = element('calibration-dialog');
const statusLine = element('status');
const messageLine = element('calibration-message');
const signalInputs = [...document.querySelectorAll('.plots input')];
const signals = [
  {key: 'force', column: 5, title: 'Force (N)', color: '#17647b'},
  {key: 'adc', column: 3, title: 'ADC count', color: '#2466a2'},
  {key: 'voltage', column: 4, title: 'Voltage (V)', color: '#a14b26'},
  {key: 'filtered_voltage', column: 6, title: 'Filtered voltage (V)', color: '#20765e'},
];
const tableRows = [];
const requests = new Map();
let requestId = 0;
let connected = false;
let port = null;
let config = null;
let editing = null;
let busy = false;
let exportBusy = false;
let capture = {ready: false, adc: null};
let liveRows = [];
let historyRows = [];
let cursor = 0;
let generation = -1;
let elapsed = 0;
let sampleCount = 0;
let mode = 'live';
let chartReady = false;
let drawing = false;
let historyRequest = 0;
let viewRange = null;
let renderQueue = Promise.resolve();
let pollTimer;

const format = (value, digits = 3) => Number.isFinite(value) ? value.toFixed(digits) : '—';
const socket = new WebSocket(new URL('./stream', location.href).href.replace(/^http/, 'ws'));

function request(action, details = {}) {
  if (socket.readyState !== WebSocket.OPEN) return Promise.reject(new Error('The measurement stream is disconnected.'));
  const id = ++requestId;
  return new Promise((resolve, reject) => {
    requests.set(id, {resolve, reject});
    socket.send(JSON.stringify({id, action, ...details}));
  });
}

function report(text, error = false) {
  statusLine.textContent = text;
  statusLine.classList.toggle('error', error);
  if (dialog.open) {
    messageLine.textContent = text;
    messageLine.classList.toggle('error', error);
  }
}

function controls() {
  const unavailable = !connected || busy;
  element('serial-port').disabled = unavailable || Boolean(port);
  element('refresh-ports').disabled = unavailable;
  element('connect-port').disabled = unavailable || (!port && !element('serial-port').value);
  element('connect-port').textContent = port ? 'Disconnect' : 'Connect';
  element('grip-height').disabled = unavailable;
  element('save-height').disabled = unavailable;
  element('cutoff-hz').disabled = unavailable || editing !== null;
  element('save-cutoff').disabled = unavailable || editing !== null;
  element('open-calibration').disabled = unavailable;
  element('capture-zero').disabled = unavailable || !port || !capture.ready || editing !== null;
  element('check-load').disabled = unavailable || !port || !capture.ready || !config?.calibration || editing !== null;
  element('export').disabled = unavailable || exportBusy || sampleCount === 0;
  element('clear').disabled = unavailable || exportBusy;
  element('live-view').disabled = unavailable || mode === 'live';
  element('history-view').disabled = unavailable || sampleCount === 0;
  element('close-calibration').disabled = busy;
  for (const row of tableRows) {
    const active = row.index === editing;
    row.height.disabled = !active || unavailable;
    row.force.disabled = !active || unavailable;
    row.button.textContent = active ? 'Save' : 'Edit';
    row.button.disabled = unavailable || !port || config?.zero_adc == null
      || (editing !== null && !active) || (active && !capture.ready);
    row.cancel.hidden = !active;
    row.cancel.disabled = unavailable;
  }
  const selected = signalInputs.filter(input => input.checked);
  for (const input of signalInputs) input.disabled = selected.length === 1 && input.checked;
}

function showPorts(ports) {
  const select = element('serial-port');
  const selected = port || select.value;
  select.replaceChildren(new Option(ports.length ? 'Select a serial port' : 'No serial ports found', ''));
  for (const item of ports) select.add(new Option(`${item.device} — ${item.description || ''}`, item.device));
  if (ports.some(item => item.device === selected)) select.value = selected;
  else if (ports.length === 1) select.value = ports[0].device;
  controls();
}

function applyConfig(value) {
  config = value;
  element('grip-height').value = config.grip_height_cm ?? '';
  element('cutoff-hz').value = config.cutoff_hz;
  for (const row of tableRows) {
    if (editing === row.index) continue;
    const point = config.points[row.index];
    row.height.value = point?.height_cm ?? '';
    row.force.value = point?.force_n ?? '';
    row.adc.value = point ? format(point.adc) : '';
  }
  const calibration = config.calibration;
  element('zero-value').textContent = 'Zero ADC ' + format(config.zero_adc);
  element('parameter-zero').textContent = format(config.zero_adc);
  element('parameter-k').textContent = format(calibration?.sensitivity_adc_per_nm, 6);
  element('parameter-rmse').textContent = format(calibration?.rmse_n);
  element('parameter-error').textContent = format(calibration?.max_error_n);
  element('formula-status').textContent = calibration
    ? `F(ADC, h) = (ADC − ${format(config.zero_adc)}) / (${format(calibration.sensitivity_adc_per_nm, 6)} × h / 100)`
    : `Saved points ${config.points.filter(Boolean).length}/3. Save all three points to calculate the relation.`;
  element('calibration-status').textContent = !calibration
    ? `Calibration points ${config.points.filter(Boolean).length}/3`
    : config.grip_height_cm == null ? 'Calibration ready · enter grip height'
    : `Calibration active · grip height ${config.grip_height_cm} cm`;
  controls();
}

async function action(work) {
  busy = true;
  controls();
  try {
    const response = await work();
    if (response.config) applyConfig(response.config);
    if (response.ports) showPorts(response.ports);
    if (response.status) report(response.status);
    return response;
  } catch (error) {
    report(error.message, true);
    return null;
  } finally {
    busy = false;
    controls();
  }
}

for (let index = 0; index < 3; index++) {
  const row = document.createElement('tr');
  const number = row.insertCell();
  number.textContent = index + 1;
  const height = document.createElement('input');
  height.type = 'number'; height.min = '0.1'; height.max = '10000'; height.step = 'any';
  height.setAttribute('aria-label', `Point ${index + 1} height in cm`);
  const force = document.createElement('input');
  force.type = 'number'; force.step = 'any';
  force.setAttribute('aria-label', `Point ${index + 1} force in N`);
  const adc = document.createElement('input');
  adc.type = 'text'; adc.readOnly = true; adc.tabIndex = -1;
  adc.setAttribute('aria-label', `Point ${index + 1} ADC`);
  for (const input of [height, force, adc]) { input.placeholder = '—'; row.insertCell().append(input); }
  const cell = row.insertCell();
  const button = document.createElement('button');
  button.className = 'point-button'; button.textContent = 'Edit';
  const cancel = document.createElement('button');
  cancel.className = 'cancel-point'; cancel.textContent = 'Cancel'; cancel.hidden = true;
  cell.append(button, cancel);
  element('calibration-table').tBodies[0].append(row);
  tableRows.push({index, height, force, adc, button, cancel});
  button.onclick = () => action(async () => {
    if (editing !== index) {
      const result = await request('begin_edit', {index});
      editing = index;
      capture.ready = false;
      adc.value = '';
      height.focus();
      return result;
    }
    if (!height.value || !height.reportValidity() || !force.value || !force.reportValidity()) {
      throw new Error('Enter height in cm and a nonzero force in N.');
    }
    button.textContent = 'Saving…';
    const result = await request('save_point', {index, height_cm: height.valueAsNumber, force_n: force.valueAsNumber});
    editing = null;
    return result;
  });
  cancel.onclick = () => action(async () => {
    const result = await request('cancel_edit');
    editing = null;
    return result;
  });
}

function selectedSignals() {
  return signals.filter((_, index) => signalInputs[index].checked);
}

async function draw() {
  const rows = mode === 'live' ? liveRows : historyRows;
  const selected = selectedSignals();
  const layout = {
    paper_bgcolor: 'white', plot_bgcolor: 'white', showlegend: false,
    margin: {l: 75, r: 25, t: 25, b: 55},
    height: Math.max(430, window.innerHeight * 0.65, 150 + selected.length * 150),
    xaxis: {title: {text: 'Time (s)'}, gridcolor: '#e6ecef', automargin: true},
    uirevision: generation + ':' + mode,
  };
  if (mode === 'history' && viewRange) layout.xaxis.range = viewRange;
  else layout.xaxis.autorange = true;
  const gap = 0.055;
  const height = (1 - (selected.length - 1) * gap) / selected.length;
  const traces = selected.map((signal, index) => {
    const suffix = index === 0 ? '' : String(index + 1);
    const bottom = (selected.length - 1 - index) * (height + gap);
    layout['yaxis' + suffix] = {title: {text: signal.title}, domain: [bottom, bottom + height],
      gridcolor: '#e6ecef', zerolinecolor: '#b9c6cd', automargin: true, autorange: true};
    return {x: rows.map(row => row[2]), y: rows.map(row => row[signal.column]),
      type: 'scattergl', mode: 'lines', name: signal.title, yaxis: 'y' + suffix,
      line: {color: signal.color, width: 2}, connectgaps: false,
      hovertemplate: '%{x:.3f} s · %{y:.3f}<extra>' + signal.title + '</extra>'};
  });
  drawing = true;
  try {
    if (chartReady) await Plotly.react(chart, traces, layout, {responsive: true, displaylogo: false});
    else {
      await Plotly.newPlot(chart, traces, layout, {responsive: true, displaylogo: false});
      chartReady = true;
      chart.on('plotly_relayout', event => {
        if (drawing) return;
        if ('xaxis.range[0]' in event && 'xaxis.range[1]' in event) {
          loadHistory(Math.max(0, event['xaxis.range[0]']), Math.max(0, event['xaxis.range[1]']));
        } else if (event['xaxis.autorange'] && mode === 'history') loadHistory(0, elapsed);
      });
    }
  } finally {
    drawing = false;
  }
}

function render() {
  renderQueue = renderQueue.then(draw).catch(error => report('Could not draw the chart. ' + error.message, true));
  return renderQueue;
}

async function loadHistory(start, end) {
  const token = ++historyRequest;
  mode = 'history';
  viewRange = [start, end];
  element('view-label').textContent = 'Loading recording…';
  controls();
  try {
    const result = await request('history', {start, end});
    if (token !== historyRequest || result.generation !== generation) return;
    historyRows = result.rows;
    element('view-label').textContent = 'Recording snapshot · zoom to inspect · all samples exported';
    await render();
  } catch (error) {
    report(error.message, true);
  }
}

async function poll() {
  if (!connected) return;
  try {
    const result = await request('read', {cursor, generation});
    port = result.port;
    if (result.reset) liveRows = [];
    if (result.generation !== generation && generation !== -1) {
      historyRequest++;
      historyRows = [];
      mode = 'live';
      viewRange = null;
    }
    generation = result.generation;
    cursor = result.cursor;
    sampleCount = result.count;
    elapsed = result.elapsed;
    capture = result.capture;
    if (editing !== null && result.editing === null && !busy) {
      editing = null;
      if (config) applyConfig(config);
    }
    if (editing !== null) tableRows[editing].adc.value = format(capture.adc);
    element('capture-status').textContent = editing !== null ? capture.reason : '';
    element('sample-count').textContent = sampleCount.toLocaleString() + ' samples';
    element('force-reading').textContent = format(result.live?.force) + ' N';
    element('adc-reading').textContent = 'ADC ' + format(result.live?.adc, 0);
    if (!port && result.status.startsWith('Acquisition')) report(result.status, true);
    if (result.rows.length || result.reset) {
      liveRows.push(...result.rows);
      if (liveRows.length > 6000) liveRows.splice(0, liveRows.length - 6000);
      if (mode === 'live') await render();
    }
    controls();
  } catch (error) {
    report(error.message, true);
  } finally {
    if (connected) pollTimer = setTimeout(poll, 200);
  }
}

element('serial-port').onchange = controls;
element('refresh-ports').onclick = () => action(() => request('ports'));
element('connect-port').onclick = () => action(() => request(port ? 'disconnect' : 'connect', {port: element('serial-port').value}));
element('height-form').onsubmit = event => {
  event.preventDefault();
  action(() => request('set_height', {height_cm: element('grip-height').valueAsNumber}));
};
element('cutoff-form').onsubmit = event => {
  event.preventDefault();
  action(() => request('set_cutoff', {cutoff_hz: element('cutoff-hz').valueAsNumber}));
};
element('open-calibration').onclick = () => { messageLine.textContent = ''; dialog.showModal(); controls(); };
async function closeCalibration() {
  if (editing !== null) {
    const result = await action(async () => {
      const response = await request('cancel_edit');
      editing = null;
      return response;
    });
    if (!result) return;
  }
  dialog.close();
}
element('close-calibration').onclick = closeCalibration;
dialog.addEventListener('cancel', event => { event.preventDefault(); if (!busy) closeCalibration(); });
element('capture-zero').onclick = () => action(() => request('capture_zero'));
element('check-form').onsubmit = event => {
  event.preventDefault();
  action(async () => {
    const result = await request('check_load', {height_cm: element('check-height').valueAsNumber,
      force_n: element('check-force').valueAsNumber});
    element('check-result').textContent = result.status;
    return result;
  });
};
element('clear').onclick = () => action(async () => {
  const result = await request('reset');
  cursor = 0;
  generation = result.generation;
  sampleCount = 0;
  liveRows = [];
  historyRows = [];
  mode = 'live';
  historyRequest++;
  element('view-label').textContent = 'Live · latest 6,000 samples';
  await render();
  return result;
});
element('export').onclick = async () => {
  exportBusy = true;
  element('export').textContent = 'Saving…';
  controls();
  try {
    const result = await request('export');
    report(result.status);
  } catch (error) {
    report(error.message, true);
  } finally {
    exportBusy = false;
    element('export').textContent = 'Save to Excel';
    controls();
  }
};
element('history-view').onclick = () => loadHistory(0, elapsed);
element('live-view').onclick = () => {
  historyRequest++;
  mode = 'live'; viewRange = null;
  element('view-label').textContent = 'Live · latest 6,000 samples';
  controls(); render();
};
for (const input of signalInputs) input.onchange = () => { controls(); render(); };
window.addEventListener('resize', () => render());
window.addEventListener('pagehide', () => socket.close());
socket.onmessage = event => {
  const response = JSON.parse(event.data);
  const pending = requests.get(response.id);
  if (!pending) return;
  requests.delete(response.id);
  if (response.ok) pending.resolve(response);
  else pending.reject(new Error(response.error));
};
socket.onopen = async () => {
  connected = true;
  controls();
  await action(() => request('state'));
  await render();
  poll();
};
socket.onclose = () => {
  connected = false;
  clearTimeout(pollTimer);
  for (const pending of requests.values()) pending.reject(new Error('The measurement stream is disconnected.'));
  requests.clear();
  controls();
  report('Measurement stream disconnected. Restart the app to reconnect.', true);
};
controls();
