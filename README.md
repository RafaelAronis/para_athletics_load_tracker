# Para Athletics Load Tracker

Real-time force and bar deflection telemetry system using ESP32 and strain gauges for Paralympic shot put biomechanics analysis.

Developed by Rafael Aronis.

## Run the tracker

```bash
python main.py
```

Connect the ESP32 by USB. In the browser, select its **Serial port** and click **Connect** to start recording. If you plug in the ESP32 after opening the page, click **Refresh ports** to update the list.

Click **Disconnect** to release the port. You can still save the plotted measurements to Excel. Use **Clear Plot** before starting a separate recording. Close the browser tab to end the session.
