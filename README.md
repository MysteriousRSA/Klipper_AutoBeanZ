# Klipper AutoBeanZ

A generic **Klipper / Kalico plugin** for automatic Z-offset calibration on any 3D printer that pairs a **primary bed probe** (`[bltouch]` or `[probe]` — CR-Touch, BLTouch, inductive, Klicky, microprobe, etc.) with an **off-bed load cell / strain gauge**.

---

## Sequence (`AUTO_BEANZ_CALIBRATE`)

1. **Home the printer** (`home_mode: if_needed` runs `G28` automatically if not homed, or set `home_mode: always`).
2. **(Optional) Nozzle cleaning sequence** (`nozzle_clean_gcode` — e.g. `CLEAN_NOZZLE` or SimpleAF `_SAF_NOZZLE_WIPE`).
3. **Position the bed probe over the loadcell** at `(pad_x - probe.x_offset, pad_y - probe.y_offset)` and measure `probe_raw_z` across `samples` taps.
4. **Position the nozzle over the loadcell** at `(pad_x, pad_y)` and measure `nozzle_z` across `samples` taps.
5. **Compare Z measurements and apply the exact Z-offset**:
   ```text
   measured_z_offset = probe_raw_z - nozzle_z - deflection_offset
   gcode_z_offset    = configured_probe_z_offset - measured_z_offset + extra_offset
   ```
   Applies `SET_GCODE_OFFSET Z=<gcode_z_offset>` so nozzle swaps, thermal expansion, and mount drift are compensated automatically — independent of the loadcell pad's physical height!

---

## Kalico / SimpleAF & Mainline Klipper Integration

- **Kalico / SimpleAF (Recommended):** Uses Kalico's native `[load_cell_probe]` with **`register_as_probe: False`** (the same multi-probe pattern used by SimpleAF's `loadcells_zoffset` for Ender 3 V3 KE / K1). Your primary `[bltouch]` / `[probe]` stays registered as the default bed probe, while AutoBeanZ drives Kalico's native `LoadCellEndstop`, `TapAnalysis`, `TapQualityClassifier`, `pullback_speed`, and `pullback_distance`.
- **Mainline Klipper fallback:** If your Klipper fork does not support `register_as_probe: False` on `[load_cell_probe]`, configure `[load_cell <name>]` (or a digital `trigger_pin`) instead.
- **Dedicated config folder:** [install.sh](install.sh) creates `<printer_data>/config/auto_beanz/` with a single primary [auto_beanz.cfg](config/auto_beanz/auto_beanz.cfg) where you set loadcell XY points, movement speeds, probing speeds, and pullback speed/distance.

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

Then include the primary config in your `printer.cfg`:

```ini
[include auto_beanz/auto_beanz.cfg]
```

---

## Initial Setup & Calibration

1. **Mount & Wire Sensor**
   - See [docs/HARDWARE_MOUNTING.md](docs/HARDWARE_MOUNTING.md) for off-bed mounting geometry and XY reachability checks.
   - See [docs/WIRING_FLY_E3_ULTRA.md](docs/WIRING_FLY_E3_ULTRA.md) for an example wiring guide (Mellow Fly E3 Pro Ultra + Ender 3 V3 KE strain gauge PCB).
2. **Verify & Calibrate the Load Cell**
   ```gcode
   LOAD_CELL_DIAGNOSTIC
   LOAD_CELL_CALIBRATE
   SAVE_CONFIG
   ```
3. **Set `pad_xy_position` & Speeds in `auto_beanz/auto_beanz.cfg`**
   - Set one `X, Y` point (or multiple points, one per line) over your loadcell strike plate.
   - Verify your primary bed probe can also reach `(pad_x - probe.x_offset, pad_y - probe.y_offset)` inside `stepper_x` / `stepper_y` limits.
   - Adjust `travel_speed`, `z_hop_speed`, `probing_speed`, `pullback_speed`, `pullback_dist`, `approach_z`, and `safe_z`.
4. **Test Individual Probes & Calibration**
   ```gcode
   AUTO_BEANZ_PROBE_BED_PROBE
   AUTO_BEANZ_PROBE_NOZZLE
   AUTO_BEANZ_CALIBRATE APPLY=0
   ```
5. **Add to `START_PRINT`**
   - See [config/auto_beanz/macros_start_print.cfg](config/auto_beanz/macros_start_print.cfg). Probing at ~150°C with a clean nozzle before `BED_MESH_CALIBRATE` avoids filament ooze throwing off the loadcell tap.

---

## G-Code Commands

| Command | Description |
| --- | --- |
| `AUTO_BEANZ_CALIBRATE [HOME=0\|1] [APPLY=0\|1] [SAMPLES=n] [DEFLECTION_OFFSET=x] [EXTRA_OFFSET=x]` | Run full sequence: Home -> Clean -> Bed Probe -> Nozzle Loadcell -> Set Z offset |
| `AUTO_BEANZ_PROBE_BED_PROBE [SAMPLES=n]` | Probe only the loadcell pad with the primary bed probe (`AUTO_BEANZ_PROBE_CRTOUCH` also aliased) |
| `AUTO_BEANZ_PROBE_NOZZLE [SAMPLES=n]` | Probe only the loadcell pad with the nozzle |
| `AUTO_BEANZ_STATUS` | Print active sensor mode, target XY points, and last calibration result |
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
