# Mechanical Mounting & Coordinate Geometry (Ender 3 V2 + Sprite Pro + CR-Touch)

## 1. Where to Mount the Load Cell Off the Bed

With a **Sprite Pro Extruder** and **CR-Touch**, the CR-Touch sits to the
**left and front** of the nozzle (`x_offset ≈ -31.8 mm`, `y_offset ≈ -40.5 mm`).

Because `[auto_beanz]` must place **both** the nozzle AND the CR-Touch pin
over the **exact same point** `(pad_x, pad_y)`:

- **Nozzle over pad:** `toolhead_x = pad_x`, `toolhead_y = pad_y`
- **CR-Touch over pad:** `toolhead_x = pad_x - x_offset`, `toolhead_y = pad_y - y_offset`

### Reachability Check on an Ender 3 V2 (235 x 235 mm Bed)

With `x_offset = -31.8` and `y_offset = -40.5`:
- If you mount the pad off the **RIGHT** side (`pad_x = 240`):
  `CR-Touch toolhead_x = 240 - (-31.8) = 271.8 mm` -> **Exceeds stock X travel!**
- If you mount the pad off the **LEFT** side (`pad_x = -10`, after shifting X endstop or extending X min):
  `CR-Touch toolhead_x = -10 - (-31.8) = +21.8 mm` -> **Easily reachable!**
- If you mount the pad off the **FRONT** edge (`pad_y = -8`, `pad_x = 20..180`):
  `CR-Touch toolhead_y = -8 - (-40.5) = +32.5 mm` -> **Easily reachable without modifying X!**
- If your bed is `235x235` and printable area is `220x220`, you can also mount a
  slim bracket along the **left edge outside the 220x220 print area** if X can reach
  slightly negative (`position_min: -12`).

> Always verify **both** `(pad_x, pad_y)` and `(pad_x - x_offset, pad_y - y_offset)`
> are inside your `[stepper_x]` and `[stepper_y]` `position_min` / `position_max`
> and physically clear of the bed clips, gantry upright, and belt tensioners!

---

## 2. Mount to Y-Carriage / Bed Frame vs. Static Frame

- **Preferred: Mount to the Y-carriage / bed sub-frame** (if you use rigid spacers)
  OR **mount solidly to the printer frame (2040/4040 extrusion)**!
- **Why?** Notice our Z-offset formula:
  ```text
  measured_z_offset = probe_raw_z - nozzle_z - deflection_offset
  ```
  Because BOTH the nozzle and the CR-Touch probe the **same loadcell pad** within
  seconds of each other, the **absolute height of the pad cancels out**!
  Even if the pad sits 2 mm higher or 2 mm lower than the build plate, the measured
  `z_offset` between the CR-Touch trigger and the nozzle tip remains exact.
- **Keep the pad rigid!** Avoid mounting on soft springs where the pad could tilt
  under the 75g nozzle tap vs 3g CR-Touch tap.

---

## 3. Strike Plate & Nozzle Cleanliness

1. **Flat Strike Plate:** Fasten a small, flat, rigid metal pad (e.g., 12–15 mm
   aluminum or stainless washer/plate) to the load cell cantilever. Both the nozzle
   tip and the CR-Touch plastic pin need a flat, non-compressible surface at the
   same Z height.
2. **Pre-heat to ~150°C (`PROBE_TEMP = 150`):**
   - The **K1 Ceramic hotend** heats fast and can ooze at 200–220°C.
   - Probing at **150°C** softens cold filament on the nozzle tip so it yields
     without denting the pad, while preventing fresh molten ooze from creating a
     false offset.
   - Adding a silicone nozzle brush before `AUTO_BEANZ_CALIBRATE` makes results
     even more repeatable (`<= 0.01 mm` spread).
3. **Set `approach_z` & `safe_z` safely:**
   - Measure the approximate Z height of the top of your strike plate after `G28`.
   - Set `approach_z` at least **3–5 mm higher** than the strike plate, and
     `safe_z >= approach_z`.
