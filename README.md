<p align="center">
  <img src="docs/images/logo.png" alt="Para Athletics Load Tracker logo" width="96">
</p>

# Para Athletics Load Tracker

Real-time force measurement for seated shot put biomechanics using an ESP32, strain gauges, and optional grip-height sensing.

> Developed by Rafael Aronis.

## Download for Windows

[**Download Para Athletics Load Tracker v0.2.0 for Windows (x64)**](https://github.com/RafaelAronis/para_athletics_load_tracker/releases/download/v0.2.0/ParaAthleticsLoadTracker-v0.2.0-windows-x64.exe)

This preview release runs without a Python installation.

### What's new in v0.2.0

- **Three-point force calibration.** Enter the grip height and reference force for each point. The app captures the ESP32 ADC reading when you save the point and displays the resulting calibration equation.
- **Manual or live grip height.** Enter a fixed height for the trial or use a VL53L1X V2 distance sensor to measure it live.
- **Persistent settings.** Calibration points and the software filter cutoff are saved in `config.json` alongside the Windows executable.

[View the v0.2.0 release notes](https://github.com/RafaelAronis/para_athletics_load_tracker/releases/tag/v0.2.0)

## Quick Start

1. If you are setting up your own ESP32, upload the [Arduino firmware](strain_gauge_esp32/strain_gauge_esp32.ino) and follow the [hardware setup](#hardware-setup).
2. Connect the ESP32 over USB and launch the Windows executable. The app opens in your browser.
3. Select your ESP32 under **Serial port** and click **Connect**. If the port is missing, click **Refresh ports**.
4. Open the calibration menu. With the bar unloaded, click **Capture Zero**. For each of the three calibration points, apply a load at a measured grip height. Enter the height in centimeters and the force measured by your force gauge in newtons. Keep the load steady while you click **Save** to capture the ADC reading.
5. On the main page, enter a fixed grip height in centimeters or select live measurement. Before the first live trial, check the grip-height reading with the LiDAR in its final mounted position. Place a target where the athlete's hand will be and measure the reference grip height using the same zero point used for the manual height entry. Compare that measurement with the displayed height, then repeat at a second height. Use manual entry if the live reading needs correction before the trial.
6. Click **Clear Plot** before starting the trial. When the trial is complete, click **Disconnect** to stop collecting data. Click **Save to Excel** to export the recording to the `measurements/` folder. The app shows the saved file path.

### Example Measurement

After you click **Connect**, the graph updates as the ESP32 sends new readings. The horizontal axis shows elapsed time in seconds, and the vertical axis shows the measured force in newtons.

![Force vs. Time graph in Para Athletics Load Tracker](docs/images/force-vs-time.png)

### Force Calibration Example

![Force calibration screen in Para Athletics Load Tracker](docs/images/calibration.png)

## Hardware Setup


### Wiring Diagram

![Breadboard wiring diagram showing the INA333, LM358, power supplies, and VOUT](docs/images/circuit-wiring.png)

### Components

| Qty. | Component | Specification |
| ---: | --- | --- |
| 1 | ESP32 development board | GPIO34 for analog force input, GPIO21 (SDA) and GPIO22 (SCL) for I²C |
| 2 | Strain gauges | 120 Ω nominal each |
| 1 | Trimmer potentiometer | 200 Ω or higher |
| 1 | Precision resistor | 120 Ω |
| 1 | Instrumentation amplifier module | WCMCU-333 with INA333 |
| 1 | Dual operational amplifier | LM358 |
| 1 | Filter resistor | Choose the resistance for the desired cutoff frequency |
| 1 | Ceramic filter capacitor | Choose the capacitance for the desired cutoff frequency |
| 1 | Breadboard | With upper and lower power rails |
| — | Jumper wires and power supplies | Regulated 5 V and 3.3 V supplies, plus a USB cable for the ESP32 |
| 1 (optional) | VL53L1X V2 time-of-flight (ToF) LiDAR module | Measures grip height in live mode over I²C |

### Wiring

1. Connect the **5 V supply** to the upper positive rail and the **3.3 V supply** to the lower positive rail, as shown in the diagram.
2. Connect both supply negatives, both breadboard ground rails, and an ESP32 **GND** pin together.
3. Power the ESP32 over USB. With **VOUT** still disconnected from the ESP32, check its voltage relative to the common ground across the expected load range.
4. Connect the circuit's **VOUT** to **D34 (GPIO34)** on the ESP32.
5. For live grip-height measurement, connect the **VL53L1X V2 LiDAR module** over I²C. Connect **SDA** to **D21 (GPIO21)**, **SCL** to **D22 (GPIO22)**, and **GND** to the common ground. Connect **VIN** to the 3.3 V rail if your module supports 3.3 V at VIN. Leave **GPIO1** and **XSHUT** unconnected for this setup. Mount the sensor so it points toward the athlete's gripping hand, then check the height reading as described in [Quick Start](#quick-start).

### Analog RC Low-Pass Filter

The analog filter's cutoff frequency is given by

$$
f_c = \frac{1}{2\pi RC}
$$

Use resistance $R$ in ohms and capacitance $C$ in farads to get $f_c$ in hertz. To choose a resistor for a given capacitor and cutoff, use $R = 1/(2\pi f_c C)$.

A **10 kΩ resistor** with a **100 nF ceramic capacitor** gives a cutoff of approximately **159 Hz**. Connect the resistor in series with the signal and the capacitor from **VOUT** to the common ground. The software filter cutoff is configured in the app.

### Bonding the Strain Gauges for a Half Bridge

1. Mark the same position along the bar on two opposite faces in the plane of bending. Under the intended load, one face should be in tension and the other in compression.
2. Prepare and clean both bonding areas according to the strain gauge and adhesive manufacturers' instructions.
3. Bond one 120 Ω strain gauge to each face, with both sensing grids aligned with the length of the bar. Follow the adhesive instructions for application pressure and cure time.
4. Wire the two gauges into adjacent arms of the Wheatstone half bridge. The 120 Ω precision resistor and the trimmer complete the other branch. Connect the two bridge midpoints to the INA333 differential inputs.

[Watch the strain gauge installation tutorial](https://www.youtube.com/watch?v=tTax9pEO8CQ)

## Run from Source

From the repository root, install the Python dependencies and launch the tracker.

```bash
python -m pip install -r requirements.txt
python main.py
```

Then follow the serial connection, calibration, and export steps in [Quick Start](#quick-start).

## Terms of Use

Copyright © 2026 Rafael Aronis.

Available for non-commercial testing and evaluation only. See the [full terms](LICENSE).