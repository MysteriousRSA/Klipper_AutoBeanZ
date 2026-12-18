# Klipper AutoBeanZ (`[beanz]`)

A minimal **Klipper / Kalico plugin** for automatic Z-offset calibration on any printer that pairs an already-calibrated **primary bed probe** (`[probe]` or `[bltouch]`) with an already-calibrated **off-bed load cell** (`[load_cell_probe]` with `register_as_probe: False`, or `[load_cell]`).

---

## Prerequisites (Before Installation)

Before installing and configuring **Klipper AutoBeanZ**, make sure your printer meets these three requirements:

1. **Correctly calibrated probe X and Y offsets:** Your primary bed probe (`[probe]` / `[bltouch]`) must have accurate `x_offset` and `y_offset` values configured so the plugin can position the probe over the exact same physical point as the nozzle. Follow the official Klipper guide: [Calibrating Probe X and Y Offsets (Klipper Docs)](https://www.klipper3d.org/Probe_Calibrate.html#calibrating-probe-x-and-y-offsets).
2. **A calibrated load cell:** Your off-bed load cell (`[load_cell_probe]` with `register_as_probe: False` in Kalico/SimpleAF, or `[load_cell]`) must already be wired, verified with `LOAD_CELL_DIAGNOSTIC`, and calibrated (`counts_per_gram` & `reference_tare_counts` saved via `LOAD_CELL_CALIBRATE`). Follow the official Klipper guide: [Load Cells Setup & Calibration (Klipper Docs)](https://www.klipper3d.org/Load_Cell.html) (or [Kalico Load Cell Docs](https://docs.kalico.gg/Load_Cell.html)).
3. **Physical travel clearance off the build plate:** Your printer must have enough motion travel so **both** the nozzle at `(sensor_x, sensor_y)` **and** the primary probe at `(sensor_x - probe.x_offset, sensor_y - probe.y_offset)` can reach the same safe off-bed loadcell point inside your `[stepper_x]` / `[stepper_y]` `position_min` and `position_max` limits without colliding with frame hardware. See [docs/HARDWARE_MOUNTING.md](docs/HARDWARE_MOUNTING.md).

---

## Sequence (`BEANZ_CALIBRATE`)

1. **Home the printer** (`G28` if X/Y/Z are not already homed).
2. **Run `prep_gcode`** (optional — e.g., deploy a servo or run nozzle cleaning after homing).
3. **Probe Z over the loadcell with `primary_probe`** at `(sensor_x - probe.x_offset, sensor_y - probe.y_offset)` (`probe_samples` runs, median value).
4. **Probe Z over the loadcell with the nozzle** at `(sensor_x, sensor_y)` using `loadcell` (`probe_samples` runs, median value).
5. **Run `end_gcode`** (optional — e.g., retract a servo).
6. **Compare Z measurements and apply the new Z-offset**:
   ```text
   measured_z_offset = probe_raw_z - nozzle_z
   gcode_z_offset    = configured_probe_z_offset - measured_z_offset
   ```
   Executes `SET_GCODE_OFFSET Z=<gcode_z_offset>`, then optionally runs `G28` if `home_after_measurement: True`.

---

## Installation

SSH into your Klipper/Kalico host (Raspberry Pi, CB1/BTT Pi, Nebula Pad / SimpleAF, etc.) and run:

```bash
cd ~    # or /usr/data on Creality OS / Nebula Pad
git clone https://github.com/MysteriousRSA/Klipper_AutoBeanZ.git
cd Klipper_AutoBeanZ
chmod +x install.sh
./install.sh
```

[install.sh](install.sh) symlinks [beanz.py](klippy/extras/beanz.py) into Klipper's `klippy/extras/` and creates `<printer_data>/config/beanz/` with a single primary configuration file: [beanz.cfg](config/beanz/beanz.cfg).

Add it to `printer.cfg`:

```ini
[include beanz/beanz.cfg]
```

---

## Configuration (`beanz/beanz.cfg`)

Your primary probe and loadcell must already be configured and calibrated separately (e.g. `LOAD_CELL_DIAGNOSTIC` + `LOAD_CELL_CALIBRATE` for `[load_cell_probe]` with `register_as_probe: False` in Kalico/SimpleAF, and `PROBE_CALIBRATE` for `[bltouch]`/`[probe]`).

```ini
[beanz]
primary_probe: probe           # REQUIRED: e.g. probe, bltouch, or named probe
loadcell: load_cell_probe      # REQUIRED: e.g. load_cell_probe or load_cell
probe_speed: 1.0               # Z speed while probing (mm/s)
probe_samples: 3               # Number of runs per sensor (median is used)
home_after_measurement: False  # Re-home (G28) after applying the new offset

sensor_x: -10.0                # REQUIRED: X coordinate of the off-bed loadcell
sensor_y: 110.0                # REQUIRED: Y coordinate of the off-bed loadcell
travel_speed: 120.0            # XY travel speed to the sensor coordinates (mm/s)
safe_z: 10.0                   # Minimum Z height for safe XY travel (mm)

prep_gcode:
end_gcode:
```

> **Note:** `primary_probe`, `loadcell`, `sensor_x`, and `sensor_y` are all **required**. `[beanz]` refuses to load if any of them are blank or missing. INI config sections cannot have two keys both named `speed`, so Z probing speed is `probe_speed` and XY travel speed is `travel_speed`.
>
> **Note on `home_after_measurement: True`:** Standard Klipper `G28` preserves `SET_GCODE_OFFSET`, but if your `[homing_override]` macro explicitly calls `SET_GCODE_OFFSET Z=0`, disable that line or keep `home_after_measurement: False`.

---

## Complete Example (**FOR REFERENCE ONLY — DO NOT USE AS-IS**)

> [!WARNING]
> **THIS IS AN EXAMPLE ONLY — DO NOT COPY AND USE THIS CONFIG AS-IS!**
> Pin assignments, `x_offset`/`y_offset`, `z_offset`, `counts_per_gram`, `sensor_x`/`sensor_y`, and `safe_z` are hardware-specific. Using example values on your machine without verifying and calibrating them for your own printer **may crash the toolhead or probe and cause hardware damage**.

In `printer.cfg`, you already have your standard `[bltouch]` and `[load_cell]` configured and calibrated separately:

```ini
# printer.cfg
[bltouch]
sensor_pin: ^PC5
control_pin: PB0
x_offset: -31.8
y_offset: -40.5
z_offset: 2.000                # Calibrated via PROBE_CALIBRATE

[load_cell]
sensor_type: hx711
sclk_pin: PB1
dout_pin: ^PC4
counts_per_gram: 131.75        # Calibrated via LOAD_CELL_CALIBRATE
reference_tare_counts: 537140  # Calibrated via LOAD_CELL_CALIBRATE

[include beanz/beanz.cfg]
```

And your filled-in `beanz/beanz.cfg` looks like this:

```ini
# <printer_data>/config/beanz/beanz.cfg
[beanz]
primary_probe: bltouch
loadcell: load_cell
probe_speed: 1.0
probe_samples: 3
home_after_measurement: False

sensor_x: -10.0
sensor_y: 110.0
travel_speed: 120.0
safe_z: 10.0

prep_gcode:
    M109 S150

end_gcode:
```

> **Kalico / SimpleAF alternative:** If you configured `[load_cell_probe]` with `register_as_probe: False` instead of `[load_cell]`, set `loadcell: load_cell_probe` in `beanz/beanz.cfg`.

---

## G-Code Commands

| Command | Description |
| --- | --- |
| `BEANZ_CALIBRATE [SAMPLES=n] [APPLY=0\|1]` | Run the full sequence and apply `SET_GCODE_OFFSET Z=...` (pass `APPLY=0` for a dry run) |
| `BEANZ_STATUS` | Show sensor coordinates, configured probe offset, and last calibration result |

(`AUTO_BEANZ_CALIBRATE` is also registered as an alias for `BEANZ_CALIBRATE`.)

---

## Example `START_PRINT` Integration

```ini
[gcode_macro START_PRINT]
gcode:
    {% set BED_TEMP = params.BED_TEMP|default(60)|float %}
    {% set EXTRUDER_TEMP = params.EXTRUDER_TEMP|default(210)|float %}
    M140 S{BED_TEMP}
    M104 S150                  # Soften tip residue without oozing
    M190 S{BED_TEMP}
    M109 S150
    SET_GCODE_OFFSET Z=0.0
    G28
    BEANZ_CALIBRATE
    BED_MESH_CALIBRATE ADAPTIVE=1
    M109 S{EXTRUDER_TEMP}
```

---

## Example Hardware Guides

- [docs/HARDWARE_MOUNTING.md](docs/HARDWARE_MOUNTING.md) — Off-bed mounting geometry & reachability (with Ender 3 V2 + Sprite Pro + CR-Touch example)
- [docs/WIRING_FLY_E3_ULTRA.md](docs/WIRING_FLY_E3_ULTRA.md) — Example board wiring (Mellow Fly E3 Pro Ultra + Ender 3 V3 KE strain gauge PCB + Nebula Pad / SimpleAF)

---

## Disclaimer

This software and documentation are provided **"AS IS"**, without warranty of any kind. By installing or running **Klipper AutoBeanZ**, you accept full responsibility for verifying your wiring, coordinates, travel limits, and calibration values before commanding printer motion. **The author and contributors are in no way responsible for any damage caused to your printer or property, or for any impact on the user's mental or physical health.**

---

## License

GNU General Public License v3.0 — see [LICENSE](LICENSE).
