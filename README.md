<p align="center">
  <img src="docs/images/logo.png" alt="Para Athletics Load Tracker logo" width="96">
</p>

# Para Athletics Load Tracker

Real-time force and bar deflection telemetry system using ESP32 and strain gauges for Paralympic shot put biomechanics analysis.

> Developed by Rafael Aronis.

## Download for Windows

[**Download Para Athletics Load Tracker v0.2.0 for Windows (x64)**](https://github.com/RafaelAronis/para_athletics_load_tracker/releases/download/v0.2.0/ParaAthleticsLoadTracker-v0.2.0-windows-x64.exe)

This [preview release](https://github.com/RafaelAronis/para_athletics_load_tracker/releases/tag/v0.1.0) runs without a Python installation.

## Quick Start

1. If you are setting up your own ESP32, upload the [Arduino firmware](strain_gauge_esp32/strain_gauge_esp32.ino) and follow the [hardware setup](#hardware-setup).
2. Connect the ESP32 over USB and open the downloaded executable. The graph opens in your browser.
3. Select the ESP32 under **Serial port** and click **Connect**. If the port is missing, click **Refresh ports**.
4. Click **Save to Excel** to export the plotted measurements. The app saves them in the `measurements/` folder and shows the path.

Click **Disconnect** to release the port. You can still save the plotted measurements to Excel. Use **Clear Plot** before starting a separate recording. Close the browser tab to end the session.

### Example Measurement

After you click **Connect**, the graph updates as the ESP32 sends new readings. The horizontal axis shows elapsed time in seconds, and the vertical axis shows the measured force in newtons.

![Force vs. Time graph in Para Athletics Load Tracker](docs/images/force-vs-time.png)

*Example recording showing how the measured force changes over time.*

## Hardware Setup

![Breadboard wiring diagram showing the sensors, INA333, LM358, power supplies, and VOUT](docs/images/circuit-wiring.png)

### Components

| Qty. | Component | Specification |
| ---: | --- | --- |
| 1 | ESP32 development board | GPIO34 available for analog input |
| 2 | Strain gauges | 120 Ω nominal each |
| 1 | Trimmer potentiometer | 200 Ω or higher |
| 1 | Precision resistor | 120 Ω |
| 1 | Instrumentation amplifier module | WCMCU-333 with INA333 |
| 1 | Dual operational amplifier | LM358 |
| 1 | Filter resistor | Choose the resistance for the desired cutoff frequency |
| 1 | Ceramic filter capacitor | Choose the capacitance for the desired cutoff frequency |
| 1 | Breadboard | With upper and lower power rails |
| — | Jumper wires and power supplies | Regulated 5 V and 3.3 V supplies, plus a USB cable for the ESP32 |

### Wiring

1. Connect the **5 V supply** to the upper positive rail and the **3.3 V supply** to the lower positive rail, as shown in the diagram.
2. Connect both supply negatives, both breadboard ground rails, and an ESP32 **GND** pin together.
3. Power the ESP32 over USB. With **VOUT** still disconnected from the ESP32, check its voltage relative to the common ground across the expected load range. 
4. Connect the circuit’s **VOUT** to **D34 (GPIO34)** on the ESP32.

### RC Low-Pass Filter

The filter’s cutoff frequency is:

$$
f_c = \frac{1}{2\pi RC}
$$

Use resistance $R$ in ohms and capacitance $C$ in farads to get $f_c$ in hertz. To choose a resistor for a given capacitor and cutoff, use $R = 1/(2\pi f_c C)$.

For example, a **10 kΩ resistor** with a **100 nF ceramic capacitor** gives a cutoff of approximately **159 Hz**. Connect the resistor in series with the signal and the capacitor from **VOUT** to the common ground.

### Bonding the Strain Gauges for a Half Bridge

1. Mark the same position along the bar on two opposite faces in the plane of bending. Under the intended load, one face should be in tension and the other in compression.
2. Prepare and clean both bonding areas according to the strain gauge and adhesive manufacturer's instructions.
3. Bond one 120 Ω strain gauge to each face, with both sensing grids aligned with the length of the bar. Follow the adhesive instructions for application pressure and cure time.
4. Wire the two gauges into adjacent arms of the Wheatstone half bridge. The 120 Ω precision resistor and the trimmer complete the other branch. Connect the two bridge midpoints to the INA333 differential inputs.

[ Watch the Tutorial: Strain Gage Installation Procedure](https://www.youtube.com/watch?v=tTax9pEO8CQ).

## Run from Source

From the repository root, install the Python dependencies and launch the tracker.

```bash
python -m pip install -r requirements.txt
python main.py
```

Then follow the serial connection and export steps in [Quick Start](#quick-start).


## Terms of Use

Copyright © 2026 Rafael Aronis.

Available for non-commercial testing and evaluation only. See the [full terms](LICENSE).
