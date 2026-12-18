# Klipper AutoBeanZ

Automatic Z-offset calibration plugin for Klipper using an **off-bed load cell / strain gauge** alongside a **CR-Touch / BLTouch** bed probe.

Designed specifically for setups like an **Ender 3 V2** with:
- **Sprite Pro Extruder** + **K1 Ceramic Hotend**
- **CR-Touch** (`[bltouch]`) for Z-homing and bed mesh
- **Nebula Pad** running **SimpleAF / Klipper** (or standard Raspberry Pi / SBC Klipper)
- **Mellow Fly E3 Pro Ultra** (`STM32H723`) mainboard
- **Ender 3 V3 KE strain gauge + loadcell amp PCB** mounted off the side of the bed

---

## How It Works

Every time you run `AUTO_BEANZ_CALIBRATE` before a print:

1. **Nozzle probes the off-bed load cell pad** at `pad_xy_position` -> records `nozzle_z`.
2. **CR-Touch probes the exact same point** on the pad (automatically moving the toolhead to `(pad_x - bltouch.x_offset, pad_y - bltouch.y_offset)`) -> records `probe_raw_z`.
3. **Calculates the exact live CR-Touch `z_offset`**:
   ```text
   measured_z_offset = probe_raw_z - nozzle_z - deflection_offset
   gcode_z_offset    = configured_bltouch_z_offset - measured_z_offset + extra_offset
   ```
4. **Applies `SET_GCODE_OFFSET Z=<gcode_z_offset>`** automatically, compensating for nozzle swaps, K1 ceramic hotend thermal expansion, and bed/mount drift — completely independent of the loadcell pad's physical height!

```text
   CR-Touch triggers at Z = probe_raw_z
         |
         v   (true probe z_offset)
   Nozzle touches loadcell pad at Z = nozzle_z  ---> [ Strain Gauge Pad ]
```

---

## Features

- **No conflict with `[bltouch]`**: Uses Klipper's `[load_cell]` sensor (not `[load_cell_probe]`), so your CR-Touch stays as `[probe]` for `G28` and `BED_MESH_CALIBRATE`.
- **Two sensor backends**:
  - `[load_cell]` mode (`hx711`, `hx717`, `ads1220`, `cs1237`) — supports native `LoadCellEndstop` when available **and** a universal host-monitored coarse+fine step-descent probe (`load_cell_method: step`) that works on Klipper/Kalico/SimpleAF without custom MCU endstop patches.
  - `trigger_pin` digital endstop mode — for comparator/switch-output loadcell PCBs.
- **Compatible with modern & legacy Klipper `probe.py`**: Supports both `ProbeSession` (`ProbeResult.test_z`) and legacy `run_probe()`.
- **Safety guards**: Enforces `G28` homed check, X/Y stepper bounds check on **both** the nozzle position and CR-Touch position, `safe_z >= approach_z`, `force_safety_limit`, optional `min_nozzle_temp`/`max_nozzle_temp`, and `max_deviation` abort.
- **SimpleAF / Nebula Pad ready**: `install.sh` auto-detects `/usr/data/klipper` (Nebula Pad / Creality OS) as well as `~/klipper` (standard Pi/SBC).

---

## Installation

SSH into your Nebula Pad (SimpleAF) or Raspberry Pi and run:

```bash
cd ~    # or /usr/data on Nebula Pad
git clone https://github.com/MysteriousRSA/Klipper_AutoBeanZ.git
cd Klipper_AutoBeanZ
chmod +x install.sh
./install.sh
```

If your Klipper/Moonraker paths are non-standard, pass them explicitly:

```bash
./install.sh -k /usr/data/klipper -m /usr/data/printer_data/config/moonraker.conf -c /usr/data/printer_data/config
```

Then include the config in your `printer.cfg`:

```ini
[include auto_beanz.cfg]
```

> **MCU Firmware Note (`hx711`):** Make sure your Mellow Fly E3 Pro Ultra Klipper firmware was built with load cell / HX71x support enabled (`WANT_HX71X=y` in `make menuconfig` -> *Optional features* -> *Support HX711/HX717*, enabled by default on modern Klipper/Kalico).

---

## Initial Setup & Calibration

1. **Wire & Mount Hardware**
   - See [docs/WIRING_FLY_E3_ULTRA.md](docs/WIRING_FLY_E3_ULTRA.md) for Mellow Fly E3 Pro Ultra + Ender 3 V3 KE strain gauge PCB wiring.
   - See [docs/HARDWARE_MOUNTING.md](docs/HARDWARE_MOUNTING.md) for off-bed mounting geometry with Sprite Pro + CR-Touch.
2. **Verify Load Cell Sensor**
   ```gcode
   LOAD_CELL_DIAGNOSTIC LOAD_CELL=auto_beanz_cell
   LOAD_CELL_CALIBRATE LOAD_CELL=auto_beanz_cell
   SAVE_CONFIG
   ```
3. **Measure `pad_xy_position`**
   - Jog the nozzle over the center of your off-bed strike plate and record `X, Y`.
   - Verify the CR-Touch can also reach `(pad_x - bltouch.x_offset, pad_y - bltouch.y_offset)` without hitting stepper limits or gantry hardware!
   - Update `pad_xy_position`, `approach_z` (must be **above** the pad surface!), and `safe_z` in `auto_beanz.cfg`.
4. **Test Individual Probes**
   ```gcode
   G28
   AUTO_BEANZ_PROBE_NOZZLE
   AUTO_BEANZ_PROBE_CRTOUCH
   AUTO_BEANZ_CALIBRATE APPLY=0
   ```
5. **Tune `deflection_offset` Once**
   - Run `AUTO_BEANZ_CALIBRATE` (with `APPLY=1`), start a first-layer test square, and baby-step Z until squish is perfect.
   - If you had to baby-step `+0.04 mm` (further from bed), set `deflection_offset: 0.040` in `auto_beanz.cfg` (assuming it started at `0.000`). If you stepped `-0.04 mm` (closer), decrease `deflection_offset` by `0.04`.
6. **Add to `START_PRINT`**
   - See [config/macros_start_print.cfg](config/macros_start_print.cfg). Always probe at ~150°C with a clean nozzle before `BED_MESH_CALIBRATE`.

---

## G-Code Commands

| Command | Description |
| --- | --- |
| `AUTO_BEANZ_CALIBRATE [APPLY=0\|1] [SAMPLES=n] [DEFLECTION_OFFSET=x] [EXTRA_OFFSET=x]` | Probe loadcell with nozzle + CR-Touch and compute/apply exact Z offset |
| `AUTO_BEANZ_PROBE_NOZZLE [SAMPLES=n]` | Probe only the loadcell pad with the nozzle |
| `AUTO_BEANZ_PROBE_CRTOUCH [SAMPLES=n]` | Probe only the loadcell pad with the CR-Touch |
| `AUTO_BEANZ_STATUS` | Print target XY coordinates, configured offset, and last calibration result |
| `AUTO_BEANZ_SET_DEFLECTION [DEFLECTION_OFFSET=x] [EXTRA_OFFSET=x]` | Temporarily adjust offsets in memory |

---

## Moonraker Update Manager

`install.sh` automatically appends this block to `moonraker.conf`:

```ini
[update_manager auto_beanz]
type: git_repo
path: ~/Klipper_AutoBeanZ
origin: https://github.com/MysteriousRSA/Klipper_AutoBeanZ.git
install_script: install.sh
managed_services: klipper
primary_branch: main
```

---

## License

GNU General Public License v3.0 — see [LICENSE](LICENSE).
