# Wiring Guide: Ender 3 V3 KE Loadcell PCB to Mellow Fly E3 Pro Ultra

## 1. Identify Your Ender 3 V3 KE Loadcell Hardware

The Ender 3 V3 KE / SE uses a strain gauge wired to a small adapter/amp PCB
commonly labeled **`E3V3-LEVELING V1.2`** (part `3011-01457`), carrying an
**`AVIAIC HX711`** (`U1`, SOP-16, with `R3` populated for **80 SPS** mode).

Check the 4-pin **`J5` communication connector** on your PCB before powering
anything on (Pin 1 is marked with a white triangle `◁`):

| `J5` Pin | Factory Wire Color | Meaning | Multimeter Check (Power Off) |
| --- | --- | --- | --- |
| **Pin 1 (`◁`)** | **Black** | `GND` | `~0 Ω` to PCB mounting hole ring (or `U1` Pin 14) |
| **Pin 2** | **Yellow** | `PD_SCK` or `DOUT` | Beep to `U1` Pin 11 (`PD_SCK`) vs Pin 12 (`DOUT`) |
| **Pin 3** | **White** | `DOUT` or `PD_SCK` | Beep to `U1` Pin 12 (`DOUT`) vs Pin 11 (`PD_SCK`) |
| **Pin 4** | **Red** | `VCC` | Continuity to `U1` Pin 16 (`DVDD`) / Pin 1 (`VSUP`) |

> **3.3V vs 5V Logic Warning:** The Mellow Fly E3 Pro Ultra uses an **STM32H723**
> MCU whose GPIO inputs are **3.3V** (not 5V-tolerant). Power the `E3V3-LEVELING V1.2`
> (`HX711`) from **3.3V** so `DOUT` outputs safe `0–3.3V` logic. If your
> `Z_STOP` `V+` pin reads `5V`, step it down with a small **3.3V LDO regulator
> module** (e.g. `AMS1117-3.3` breakout) — do **not** use a resistor divider or
> series diodes.
>
> **Important Check:** If your PCB only routes raw Wheatstone bridge wires
> (`E+`, `E-`, `A+`, `A-`) without an onboard HX711/CS1237 IC, wire the 4 bridge
> leads to a standard **HX711** (or **HX717** for faster 320 SPS probing)
> breakout module first.

---

## 2. Mellow Fly E3 Pro Ultra (`STM32H723VGT6`) Pin Reference

Because you use a **CR-Touch** on the probe port (`PC5` / `PB0`), the **Z-Endstop**
port (`PC4`) is completely free!

| Fly E3 Ultra Port | MCU Pin | Status in Your Build |
| --- | --- | --- |
| Probe Signal (CR-Touch) | `PC5` | Used by `[bltouch] sensor_pin` |
| Probe Servo (CR-Touch) | `PB0` | Used by `[bltouch] control_pin` |
| **Z-Endstop (`Z_STOP` / `IO2`)** | **`PC4`** | **Free** — ideal for `dout_pin` (shared with `DRIVER3` `DIAG`; leave sensorless homing off on Z) |
| **X-Endstop (`X_STOP` / `IO0`)** | `PD12` | Occupied by X endstop (or `DRIVER1` `DIAG` if sensorless) |
| **Y-Endstop (`Y_STOP` / `IO1`)** | `PB10` | Occupied by Y endstop (or `DRIVER2` `DIAG` if sensorless) |
| **`EXP1_4` (Display Header)** | **`PE6`** | **Free** when Nebula Pad uses `EXP2` — ideal for `sclk_pin` (`EXP1_9` is `GND`; avoid `EXP1_3`/`PA14` `SWCLK`) |
| **`LASER` / Aux IO** | `PB1` | Often reserved for filament runout sensor |
| **Power-Detect / Aux** | `PD10` | Free if not using power-loss detection |
| **PS-ON** | `PD11` | Free if not using PSU relay control |
| **`CAN` (`CAN_H`/`CAN_L`)** | `PB8`/`PB9` | **Do NOT use** for HX711 — behind CAN transceiver and power pin is `24V`/`5V` |

> **DO NOT** use `PA2` (Heater E0), `PA0` (Heater Bed), `PA3`/`PA4` (Thermistors),
> or `PE3`/`PB9`/`PA15`/`PD4` (Stepper axes). Always double-check the exact pinout
> diagram for your board revision at Mellow's Fly Docs (`mellow.klipper.cn`).
>
> **Endstop Header 5V Warning (Mellow Docs):** Mellow's endstop headers include
> a 5V pin. Never connect 5V directly to a Signal pin or short 5V to GND. Verify
> pin order (`5V / GND / Signal` vs `GND / Signal`) with a multimeter before plugging in!

---

## 3. Recommended Kalico / Klipper Config Example

### Kalico / SimpleAF (`[load_cell_probe]` + `[beanz]`)

```ini
[load_cell_probe]
register_as_probe: False
sensor_type: hx711
sclk_pin: PE6
dout_pin: ^PC4
gain: A-128
trigger_force: 75
force_safety_limit: 2000
pullback_speed: 0.5
pullback_distance: 0.5
tap_classifier: tap_quality
z_offset: 0.0
```

Then in `beanz/beanz.cfg`:

```ini
[beanz]
primary_probe: bltouch
loadcell: load_cell_probe
sensor_x: 228.0                 # Example for right-mounted BLTouch (x_offset: 40)
sensor_y: 110.0
```

### Mainline Klipper Fallback (`[load_cell]` + `[beanz]`)

```ini
[load_cell]
sensor_type: hx711
sclk_pin: PE6
dout_pin: ^PC4
gain: A-128
```

Then set `loadcell: load_cell` in `beanz/beanz.cfg`.

---

## 4. SimpleAF / Nebula Pad Firmware Check

If `LOAD_CELL_DIAGNOSTIC` reports `Unknown sensor_type 'hx711'` or MCU missing
`hx71x` command:
1. Check that your Nebula Pad SimpleAF Klipper/Kalico version includes `hx71x.py` and `load_cell` in `/usr/data/klipper/klippy/extras/`.
2. Recompile & flash Klipper firmware for the Mellow Fly E3 Pro Ultra (`STM32H723`, `128KiB bootloader`, `25MHz crystal`) with `Support HX711/HX717` enabled (`WANT_HX71X=y`).
