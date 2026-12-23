# Klipper AutoBeanZ (`[beanz]`)

A minimal **Klipper / Kalico** plugin for automatic Z-offset calibration on printers with a calibrated **primary bed probe** (`[probe]` / `[bltouch]`) and an off-bed **load cell** (`[load_cell_probe]` with `register_as_probe: False`, or `[load_cell]`).

---

## Prerequisites

1. **Calibrated probe X/Y offsets** — follow [Klipper Probe Calibrate Docs](https://www.klipper3d.org/Probe_Calibrate.html#calibrating-probe-x-and-y-offsets).
2. **Calibrated load cell** — wired, checked with `LOAD_CELL_DIAGNOSTIC`, and calibrated via `LOAD_CELL_CALIBRATE` ([Klipper Load Cell Docs](https://www.klipper3d.org/Load_Cell.html) / [Kalico Load Cell Docs](https://docs.kalico.gg/Load_Cell.html)).
3. **Off-bed travel clearance** — both the nozzle at `(sensor_x, sensor_y)` and the primary probe at `(sensor_x - x_offset, sensor_y - y_offset)` must stay inside `[stepper_x]` / `[stepper_y]` limits. See [docs/HARDWARE_MOUNTING.md](docs/HARDWARE_MOUNTING.md).

---

## Quick Install

SSH into your Klipper/Kalico host (Raspberry Pi, CB1/BTT Pi, Nebula Pad / SimpleAF) and run:

```bash
cd ~    # or /usr/data on Creality OS / Nebula Pad
git clone https://github.com/MysteriousRSA/Klipper_AutoBeanZ.git
cd Klipper_AutoBeanZ
chmod +x install.sh
./install.sh
```

Then add to `printer.cfg`:

```ini
[include beanz/beanz.cfg]
[include beanz/beanz_prompts.cfg]   # Optional: BEANZ_WIZARD popup for Fluidd/Mainsail
```

*(Pass `./install.sh -n` if you prefer to restart Klipper manually from Fluidd/Mainsail.)*

---

## Configuration (`beanz/beanz.cfg`)

Fill in the four required values (`primary_probe`, `loadcell`, `sensor_x`, `sensor_y`):

```ini
[beanz]
# 1. Sensors (REQUIRED)
primary_probe: probe            # e.g. probe, bltouch, or named probe
loadcell: load_cell_probe       # Use "load_cell" on mainline Klipper

# 2. Probing Behavior
probe_speed: 1.0                # Z probing speed (mm/s); adjust for your loadcell sample rate
probe_samples: 3                # Runs per sensor (median is used)
#max_offset_delta: 1.5          # Optional guard: abort if |gcode_z_offset| exceeds this (mm)
home_after_measurement: False   # Keep False if homing clears Z offset

# 3. Location & Clearance (MEASURE ON YOUR PRINTER)
sensor_x: 0.0                   # REQUIRED: off-bed strike plate X
sensor_y: 0.0                   # REQUIRED: off-bed strike plate Y
travel_speed: 120.0             # XY travel speed (mm/s)
safe_z: 10.0                    # Must clear strike plate top by 5-10 mm

# 4. Optional Hooks
prep_gcode:
end_gcode:
```

> [!WARNING]
> **Example values only** — always measure and verify your own pin assignments, probe offsets, travel limits, and `safe_z` before running motion commands. Wrong coordinates can crash the toolhead.

---

## First-Run Checklist

1. Run `LOAD_CELL_DIAGNOSTIC` (confirm stable readings, expected sample rate, and low noise).
2. Run `LOAD_CELL_CALIBRATE` and `SAVE_CONFIG`.
3. Home (`G28`), jog to `(sensor_x, sensor_y)` and `(sensor_x - x_offset, sensor_y - y_offset)` at a high Z (`Z30`) to confirm alignment.
4. Run `BEANZ_CALIBRATE APPLY=0` (dry run) and check `BEANZ_STATUS` for repeatability and sample spread (`probe_spread` / `nozzle_spread`).
5. Add `BEANZ_CALIBRATE` to your `START_PRINT` macro **after** `G28`, `Z_TILT_ADJUST`, and any `SET_GCODE_OFFSET Z=0.0`, and **before** `BED_MESH_CALIBRATE`.

```ini
[gcode_macro START_PRINT]
gcode:
    {% set BED_TEMP = params.BED_TEMP|default(60)|float %}
    {% set EXTRUDER_TEMP = params.EXTRUDER_TEMP|default(210)|float %}
    M140 S{BED_TEMP}
    M104 S150
    M190 S{BED_TEMP}
    M109 S150
    SET_GCODE_OFFSET Z=0.0
    G28
    # Z_TILT_ADJUST / G28 Z here if used
    BEANZ_CALIBRATE
    BED_MESH_CALIBRATE ADAPTIVE=1
    M109 S{EXTRUDER_TEMP}
```

---

## Commands

| Command | Description |
| --- | --- |
| `BEANZ_CALIBRATE [SAMPLES=n] [APPLY=0\|1]` | Home if needed, probe with `primary_probe` then `loadcell`, and apply `SET_GCODE_OFFSET Z=...` (`APPLY=0` for dry run) |
| `BEANZ_STATUS` | Show coordinates, probe offset, and last measurement + sample spread |
| `BEANZ_WIZARD` | Open the guided Fluidd/Mainsail calibration popup (requires `[include beanz/beanz_prompts.cfg]` and `[respond]`) |

*(Alias: `AUTO_BEANZ_CALIBRATE`.)*

---

## Hardware Guides

- [docs/HARDWARE_MOUNTING.md](docs/HARDWARE_MOUNTING.md) — Off-bed mounting geometry & reachability
- [docs/WIRING_FLY_E3_ULTRA.md](docs/WIRING_FLY_E3_ULTRA.md) — Mellow Fly E3 Pro Ultra + Ender 3 V3 KE (`E3V3-LEVELING V1.2` / `AVIAIC HX711`) wiring & 3.3V guide

---

## Credits & Acknowledgements

- **[Klipper](https://www.klipper3d.org/)** and **[Kalico](https://docs.kalico.gg/)** teams and contributors for the probe, `load_cell`, `load_cell_probe`, and `hx71x` frameworks.
- **SimpleAF** community for Nebula Pad / Ender 3 V3 KE & SE Klipper integration patterns.
- **Mellow** (`mellow.klipper.cn`) for the example `FLY-E3 Ultra / Pro Ultra` pinout and wiring documentation in `docs/`.
- **Creality** for the example `E3V3-LEVELING V1.2` (`AVIAIC HX711`) hardware reference in `docs/`.
- **Klipper AutoBeanZ** contributors ([MysteriousRSA/Klipper_AutoBeanZ](https://github.com/MysteriousRSA/Klipper_AutoBeanZ)).

---

## Disclaimer

Provided **"AS IS"**, without warranty of any kind. Always verify wiring, coordinates, travel limits, and calibration values before commanding motion. The author and contributors are not responsible for any damage to your printer, property, or health.

## License

GNU General Public License v3.0 — see [LICENSE](LICENSE).
