# Klipper AutoBeanZ

A generic **Klipper plugin** for automatic Z-offset calibration on any 3D printer that uses a **primary bed probe** (`[bltouch]` or `[probe]` — such as CR-Touch, BLTouch, inductive, Klicky, or microprobe) alongside an **off-bed nozzle-contact sensor** (load cell / strain gauge or digital endstop).

---

## How It Works

Every time you run `AUTO_BEANZ_CALIBRATE` before a print:

1. **Nozzle probes the off-bed load cell pad** at `pad_xy_position` -> records `nozzle_z`.
2. **Your bed probe probes the exact same point** on the pad (automatically moving the toolhead to `(pad_x - probe.x_offset, pad_y - probe.y_offset)`) -> records `probe_raw_z`.
3. **Calculates the exact live probe `z_offset`**:
   ```text
   measured_z_offset = probe_raw_z - nozzle_z - deflection_offset
   gcode_z_offset    = configured_probe_z_offset - measured_z_offset + extra_offset
   ```
4. **Applies `SET_GCODE_OFFSET Z=<gcode_z_offset>`** automatically, compensating for nozzle swaps, hotend thermal expansion, and mount/bed drift — completely independent of the loadcell pad's physical height!

```text
   Bed probe triggers at Z = probe_raw_z
         |
         v   (true probe z_offset)
   Nozzle touches loadcell pad at Z = nozzle_z  ---> [ Off-Bed Sensor Pad ]
```

---

## Features

- **Universal Klipper compatibility**: Works on Cartesian, CoreXY, and any printer running `[bltouch]` or `[probe]` on standard Klipper (`~/klipper`), Kalico, or embedded hosts like SimpleAF / Nebula Pad (`/usr/data/klipper`).
- **No conflict with `[bltouch]` / `[probe]`**: Uses Klipper's `[load_cell]` sensor (not `[load_cell_probe]`), so your primary probe stays intact for `G28` and `BED_MESH_CALIBRATE`.
- **Two sensor backends**:
  - `[load_cell]` mode (`hx711`, `hx717`, `ads1220`, `cs1237`) — supports native `LoadCellEndstop` when available **and** a universal host-monitored coarse+fine step-descent probe (`load_cell_method: step`) that works without custom MCU endstop patches.
  - `trigger_pin` digital endstop mode — for comparator or mechanical switch nozzle-contact pads.
- **Supports modern & legacy Klipper `probe.py`**: Handles both `ProbeSession` (`ProbeResult.test_z`) and legacy `run_probe()`.
- **Safety guards**: Enforces `G28` homed check, X/Y axis bounds check on **both** the nozzle position and bed-probe position, `safe_z >= approach_z`, `force_safety_limit`, optional `min_nozzle_temp`/`max_nozzle_temp`, and `max_deviation` abort.

---

## Installation

SSH into your Klipper host (Raspberry Pi, CB1/BTT Pi, Nebula Pad / SimpleAF, etc.) and run:

```bash
cd ~    # or /usr/data on Creality OS / Nebula Pad
git clone https://github.com/MysteriousRSA/Klipper_AutoBeanZ.git
cd Klipper_AutoBeanZ
chmod +x install.sh
./install.sh
```

If your Klipper/Moonraker paths are non-standard, pass them explicitly:

```bash
./install.sh -k /path/to/klipper -m /path/to/moonraker.conf -c /path/to/config
```

Then include the primary config file from `printer.cfg` (the installer creates a dedicated `auto_beanz/` folder inside your Klipper `config/` directory for all plugin configs):

```ini
[include auto_beanz/auto_beanz.cfg]
```

> **MCU Firmware Note (`[load_cell]`):** If using an HX711/HX717 ADC, ensure your MCU Klipper firmware was compiled with load cell / HX71x support enabled (`WANT_HX71X=y` in `make menuconfig` -> *Optional features*, enabled by default in modern Klipper/Kalico).

---

## Initial Setup & Calibration

1. **Mount & Wire Sensor**
   - See [docs/HARDWARE_MOUNTING.md](docs/HARDWARE_MOUNTING.md) for off-bed mounting geometry and XY reachability checks.
   - See [docs/WIRING_FLY_E3_ULTRA.md](docs/WIRING_FLY_E3_ULTRA.md) for an example wiring guide (Mellow Fly E3 Pro Ultra + Ender 3 V3 KE strain gauge PCB).
2. **Verify Load Cell Sensor** (if using `[load_cell]`)
   ```gcode
   LOAD_CELL_DIAGNOSTIC LOAD_CELL=auto_beanz_cell
   LOAD_CELL_CALIBRATE LOAD_CELL=auto_beanz_cell
   SAVE_CONFIG
   ```
3. **Configure `pad_xy_position` & Speeds in `auto_beanz/auto_beanz.cfg`**
   - Jog the nozzle over your off-bed strike plate and set one or more `X, Y` probe points in `pad_xy_position`.
   - Verify your primary bed probe can also reach `(pad_x - probe.x_offset, pad_y - probe.y_offset)` within `stepper_x` / `stepper_y` limits and clear of frame/gantry hardware.
   - Tune `travel_speed`, `z_hop_speed`, `probing_speed`, `second_probing_speed`, `pullback_speed`, `pullback_dist`, `approach_z` (must be **above** the pad surface!), and `safe_z` in `auto_beanz/auto_beanz.cfg`.
4. **Test Individual Probes**
   ```gcode
   G28
   AUTO_BEANZ_PROBE_NOZZLE
   AUTO_BEANZ_PROBE_BED_PROBE
   AUTO_BEANZ_CALIBRATE APPLY=0
   ```
5. **Tune `deflection_offset` Once**
   - Run `AUTO_BEANZ_CALIBRATE` (with `APPLY=1`), print a first-layer test, and baby-step Z until squish is ideal.
   - Adjust `deflection_offset` in `auto_beanz/auto_beanz.cfg` (increasing `deflection_offset` moves the nozzle **further** from the bed).
6. **Add to `START_PRINT`**
   - See [config/auto_beanz/macros_start_print.cfg](config/auto_beanz/macros_start_print.cfg) (also copied to `auto_beanz/macros_start_print.cfg`). Probing at ~150°C with a clean nozzle before `BED_MESH_CALIBRATE` prevents filament ooze from skewing the offset.

---

## G-Code Commands

| Command | Description |
| --- | --- |
| `AUTO_BEANZ_CALIBRATE [APPLY=0\|1] [SAMPLES=n] [DEFLECTION_OFFSET=x] [EXTRA_OFFSET=x]` | Probe loadcell with nozzle + primary bed probe and compute/apply exact Z offset |
| `AUTO_BEANZ_PROBE_NOZZLE [SAMPLES=n]` | Probe only the loadcell pad with the nozzle |
| `AUTO_BEANZ_PROBE_BED_PROBE [SAMPLES=n]` | Probe only the loadcell pad with the primary bed probe (`AUTO_BEANZ_PROBE_CRTOUCH` also aliased) |
| `AUTO_BEANZ_STATUS` | Print target XY coordinates, configured offset, and last calibration result |
| `AUTO_BEANZ_SET_DEFLECTION [DEFLECTION_OFFSET=x] [EXTRA_OFFSET=x]` | Temporarily adjust offsets in memory |

---

## Example Hardware Guides

- [docs/HARDWARE_MOUNTING.md](docs/HARDWARE_MOUNTING.md) — General mounting & reachability guide (includes an Ender 3 V2 + Sprite Pro + CR-Touch worked example)
- [docs/WIRING_FLY_E3_ULTRA.md](docs/WIRING_FLY_E3_ULTRA.md) — Example board wiring (Mellow Fly E3 Pro Ultra + Ender 3 V3 KE strain gauge PCB + Nebula Pad / SimpleAF)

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
