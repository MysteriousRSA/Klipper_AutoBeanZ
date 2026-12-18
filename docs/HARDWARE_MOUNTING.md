# Mechanical Mounting & Coordinate Geometry

## 1. Reachability Requirement (Any Printer)

Because `[beanz]` places **both** your `primary_probe` and the nozzle over the
**exact same point** `(sensor_x, sensor_y)`:

- **Bed probe over loadcell:** `toolhead_x = sensor_x - probe.x_offset`, `toolhead_y = sensor_y - probe.y_offset`
- **Nozzle over loadcell:** `toolhead_x = sensor_x`, `toolhead_y = sensor_y`

Choose an off-bed mounting location so that **both** `(sensor_x, sensor_y)` and
`(sensor_x - x_offset, sensor_y - y_offset)` are:
1. Within `[stepper_x]` / `[stepper_y]` `position_min` and `position_max`.
2. Physically clear of bed clips, frame extrusions, endstops, and belt tensioners.

> Tip: Mount the pad on the side **toward** which your probe is offset relative to
> the nozzle!
> - If your probe is to the **left** (`x_offset < 0`), mounting off the **left** or **front/back** edge is easiest (`sensor_x - x_offset` moves right into the bed area).
> - If your probe is to the **right** (`x_offset > 0`), mounting off the **right** edge is easiest (`sensor_x - x_offset` moves left into the bed area).

### Worked Example: Ender 3 V2 + Sprite Pro + CR-Touch

With a Sprite Pro and CR-Touch (`x_offset ≈ -31.8 mm`, `y_offset ≈ -40.5 mm`):
- **Right edge (`sensor_x = 240`):** `probe_toolhead_x = 240 - (-31.8) = 271.8 mm` (exceeds stock X travel).
- **Left edge (`sensor_x = -10`, with X endstop/min shifted):** `probe_toolhead_x = -10 - (-31.8) = +21.8 mm` (easily reachable).
- **Front edge (`sensor_y = -8`, `sensor_x = 20..180`):** `probe_toolhead_y = -8 - (-40.5) = +32.5 mm` (easily reachable without changing X travel).

---

## 2. Bed Sub-Frame vs. Static Frame Mounting

- Mount solidly to either the **printer frame** or a **rigid bed sub-frame** (avoid soft bed-leveling springs if the pad could tilt under nozzle load).
- Notice our Z-offset equation:
  ```text
  measured_z_offset = probe_raw_z - nozzle_z
  ```
  Because both sensors probe the **same pad** back-to-back, the **absolute height of the pad cancels out** — the pad does not need to sit flush with the build plate!

---

## 3. Strike Plate, Temperature & Safe Travel Z

1. **Flat Strike Plate:** Fasten a small, flat, rigid metal pad (e.g., 12–15 mm aluminum or stainless plate/washer) to the load cell. Both the nozzle tip and your bed probe pin/sensor need a consistent flat target surface.
2. **Pre-heat to ~150°C (`PROBE_TEMP = 150`):** Softens residual filament on the nozzle tip without causing molten ooze (especially important on fast-heating ceramic hotends). Using `prep_gcode` to wipe the nozzle before probing improves repeatability even further.
3. **Set `safe_z` safely:** Measure the approximate Z height of the top of your strike plate after `G28` and set `safe_z` well above it (e.g., at least 5–10 mm clear) so XY moves never collide with the pad or bed.
