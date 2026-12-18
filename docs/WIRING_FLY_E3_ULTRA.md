# Wiring Guide: Ender 3 V3 KE Loadcell PCB to Mellow Fly E3 Pro Ultra

## 1. Identify Your Ender 3 V3 KE Loadcell Hardware

The Ender 3 V3 KE / SE uses a strain gauge wired to a small adapter/amp PCB
(commonly labeled `PCBA_E3V3-Leveling V1.2`).

Check the 4-pin / 5-pin connector on your PCB before powering anything on:

| Wire / Label | Meaning | Notes |
| --- | --- | --- |
| `VCC` / `3V3` / `5V` | Power supply | Use **3.3V** if your PCB/ADC supports 3.3V (matches STM32H723 logic levels!). Check IC markings on your board. |
| `GND` | Ground | Common ground to mainboard |
| `CLK` / `SCK` | Serial Clock | Connect to a free MCU GPIO pin (`sclk_pin`) |
| `DO` / `DOUT` / `SDO` | Serial Data Out | Connect to a free MCU GPIO pin (`dout_pin`) |

> **Important Check:** If your PCB only routes raw Wheatstone bridge wires
> (`E+`, `E-`, `A+`, `A-`) without an onboard HX711/CS1237 IC, wire the 4 bridge
> leads to a standard **HX711** (or **HX717** for faster 320 SPS probing)
> breakout module, and connect `VCC`, `GND`, `SCK`, `DT` to the Fly E3 Ultra.
>
> **3.3V vs 5V Logic Warning:** The Mellow Fly E3 Pro Ultra uses an **STM32H723**
> MCU whose GPIO inputs are **3.3V** (many STM32H7 pins are NOT 5V-tolerant when
> configured as analog/special inputs). Power the HX711 / amp PCB from **3.3V**
> whenever possible!

---

## 2. Mellow Fly E3 Pro Ultra (`STM32H723VGT6`) Pin Reference

Because you use a **CR-Touch** on the probe port (`PC5` / `PB0`), the **Z-Endstop**
port (`PC4`) is completely free!

| Fly E3 Ultra Port | MCU Pin | Status in Your Build |
| --- | --- | --- |
| Probe Signal (CR-Touch) | `PC5` | Used by `[bltouch] sensor_pin` |
| Probe Servo (CR-Touch) | `PB0` | Used by `[bltouch] control_pin` |
| **Z-Endstop (`Z_STOP`)** | **`PC4`** | **Free** — ideal for `dout_pin` |
| **X-Endstop (`X_STOP`)** | `PD12` | Free if using TMC2209 sensorless homing |
| **Y-Endstop (`Y_STOP`)** | `PB10` | Free if using TMC2209 sensorless homing |
| **Laser / Aux IO** | **`PB1`** | **Free** — ideal for `sclk_pin` |
| **Power-Detect / Aux** | `PD10` | Free if not using power-loss detection |
| **PS-ON** | `PD11` | Free if not using PSU relay control |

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
sclk_pin: PB1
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
sensor_x: -10.0
sensor_y: 110.0
```

### Mainline Klipper Fallback (`[load_cell]` + `[beanz]`)

```ini
[load_cell]
sensor_type: hx711
sclk_pin: PB1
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
