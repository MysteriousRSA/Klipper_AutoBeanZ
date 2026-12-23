# Klipper AutoBeanZ - Automatic Z-Offset Calibration using an off-bed
# Loadcell alongside any calibrated Klipper/Kalico bed probe.
#
# Copyright (C) 2026 Klipper_AutoBeanZ contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import logging
import statistics


class _ProbeGCodeProxy:
    """Wrap a GCodeCommand to forward probe_speed and probe_samples."""

    def __init__(self, base_gcmd, overrides):
        self._base = base_gcmd
        self._overrides = {
            k.upper(): v for k, v in overrides.items() if v is not None
        }
        self.error = base_gcmd.error

    def get(self, name, default=None, parser=str):
        key = name.upper()
        if key in self._overrides:
            val = self._overrides[key]
            return parser(val) if parser is not None else val
        try:
            return self._base.get(name, default, parser=parser)
        except TypeError:
            val = self._base.get(name, default)
            return parser(val) if (val is not None and parser is not None) else val

    def get_int(self, name, default=None, minval=None, maxval=None):
        key = name.upper()
        if key in self._overrides:
            val = int(self._overrides[key])
            if minval is not None and val < minval:
                raise self.error("%s must be >= %s" % (name, minval))
            if maxval is not None and val > maxval:
                raise self.error("%s must be <= %s" % (name, maxval))
            return val
        try:
            return self._base.get_int(
                name, default, minval=minval, maxval=maxval
            )
        except TypeError:
            return self._base.get_int(name, default, minval=minval)

    def get_float(
        self, name, default=None, minval=None, maxval=None, above=None, below=None
    ):
        key = name.upper()
        if key in self._overrides:
            val = float(self._overrides[key])
            if minval is not None and val < minval:
                raise self.error("%s must be >= %s" % (name, minval))
            if maxval is not None and val > maxval:
                raise self.error("%s must be <= %s" % (name, maxval))
            if above is not None and val <= above:
                raise self.error("%s must be > %s" % (name, above))
            if below is not None and val >= below:
                raise self.error("%s must be < %s" % (name, below))
            return val
        try:
            return self._base.get_float(
                name,
                default,
                minval=minval,
                maxval=maxval,
                above=above,
                below=below,
            )
        except TypeError:
            return self._base.get_float(name, default)

    def __getattr__(self, item):
        return getattr(self._base, item)


class _LoadCellStreamSampler:
    """Fallback sampler for standalone Klipper [load_cell] objects."""

    def __init__(self, printer, load_cell):
        self.printer = printer
        self.load_cell = load_cell
        self.reactor = printer.get_reactor()
        self._samples = []
        self._active = False
        self._client_registered = False

    def _on_data(self, msg):
        if not self._active:
            return False
        data = msg.get("data", ()) if isinstance(msg, dict) else ()
        for item in data:
            if isinstance(item, (tuple, list)) and len(item) >= 2:
                self._samples.append(float(item[1]))
            elif isinstance(item, (int, float)):
                self._samples.append(float(item))
        return True

    def start(self):
        self._samples.clear()
        self._active = True
        if not self._client_registered and hasattr(self.load_cell, "add_client"):
            self.load_cell.add_client(self._on_data)
            self._client_registered = True

    def stop(self):
        self._active = False
        self._client_registered = False

    def read_force(self, min_new_samples=1, timeout=0.5, poll_interval=0.01):
        if self._client_registered:
            start_idx = len(self._samples)
            deadline = self.reactor.monotonic() + timeout
            while len(self._samples) - start_idx < min_new_samples:
                now = self.reactor.monotonic()
                if now >= deadline:
                    break
                self.reactor.pause(min(now + poll_interval, deadline))
            new_vals = self._samples[start_idx:]
            if new_vals:
                return sum(new_vals) / len(new_vals)

        if hasattr(self.load_cell, "get_status"):
            status = self.load_cell.get_status(self.reactor.monotonic())
            for key in ("force_g", "force", "grams", "weight"):
                if key in status and status[key] is not None:
                    return float(status[key])
        raise self.printer.command_error(
            "beanz: unable to read force samples from [load_cell]"
        )


class Beanz:
    """Automatic Z-offset calibration using an off-bed loadcell and bed probe."""

    DEFAULT_TRIGGER_FORCE = 75.0
    DEFAULT_SAFETY_LIMIT = 1500.0
    DEFAULT_STEP_SIZE = 0.02

    def __init__(self, config):
        self.config = config
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.name = config.get_name()

        # Required probe, loadcell, and off-bed sensor coordinates
        self.primary_probe_name = self._require_str(config, "primary_probe")
        self.loadcell_name = self._require_str(config, "loadcell")
        self.sensor_x = self._require_float(config, "sensor_x")
        self.sensor_y = self._require_float(config, "sensor_y")

        # Z probing speed, sample count (median), safety guard, and post-measure homing
        self.probe_speed = config.getfloat("probe_speed", 1.0, above=0.0)
        self.probe_samples = config.getint("probe_samples", 3, minval=1)
        raw_max_delta = config.get("max_offset_delta", None)
        if raw_max_delta is not None and str(raw_max_delta).strip():
            self.max_offset_delta = config.getfloat("max_offset_delta", above=0.0)
        else:
            self.max_offset_delta = None
        self.home_after_measurement = config.getboolean(
            "home_after_measurement", False
        )

        # Travel speed and safe travel Z
        self.travel_speed = config.getfloat("travel_speed", 120.0, above=0.0)
        self.safe_z = config.getfloat("safe_z", 10.0, above=0.0)

        # Optional G-code hooks (before probing after homing, and after probing)
        gcode_macro = self.printer.load_object(config, "gcode_macro")
        self.prep_gcode = gcode_macro.load_template(config, "prep_gcode", "")
        self.end_gcode = gcode_macro.load_template(config, "end_gcode", "")

        # Resolved on klippy:connect
        self.toolhead = None
        self.primary_probe = None
        self.loadcell_probe = None
        self.loadcell_sensor = None
        self.loadcell_endstop = None
        self.last_result = None

        self.printer.register_event_handler("klippy:connect", self._handle_connect)
        self._register_commands()

    @staticmethod
    def _require_str(config, option):
        val = config.get(option, None)
        if val is None or not str(val).strip():
            raise config.error(
                "beanz: '%s' must be specified (cannot be blank)" % (option,)
            )
        return str(val).strip()

    @staticmethod
    def _require_float(config, option):
        val = config.get(option, None)
        if val is None or not str(val).strip():
            raise config.error(
                "beanz: '%s' must be specified (cannot be blank)" % (option,)
            )
        return config.getfloat(option)

    def _handle_connect(self):
        self.toolhead = self.printer.lookup_object("toolhead")
        self.primary_probe = self._resolve_primary_probe()
        self._resolve_loadcell()

    def _get_probe_list(self):
        probes_obj = self.printer.lookup_object("probes", None)
        if probes_obj is not None:
            return probes_obj
        try:
            from . import probe as probe_mod
            if hasattr(probe_mod, "ProbeList"):
                return probe_mod.ProbeList.get_list(self.printer)
        except Exception:
            pass
        return None

    @staticmethod
    def _unwrap_probe(obj):
        if obj is None:
            return None
        if hasattr(obj, "run_probe") or hasattr(obj, "start_probe_session"):
            return obj
        if hasattr(obj, "_printer_probe"):
            return obj._printer_probe
        return None

    def _resolve_primary_probe(self):
        probe_list = self._get_probe_list()
        if probe_list is not None and hasattr(probe_list, "get_probe"):
            found = probe_list.get_probe(self.primary_probe_name)
            if found is not None:
                return found
        for cand in (
            self.primary_probe_name,
            "probe " + self.primary_probe_name,
        ):
            found = self._unwrap_probe(
                self.printer.lookup_object(cand, None)
            )
            if found is not None:
                return found
        if self.primary_probe_name.lower() == "bltouch":
            probe_obj = self.printer.lookup_object("probe", None)
            if probe_obj is not None:
                return probe_obj
        raise self.printer.config_error(
            "beanz: primary_probe '%s' not found"
            % (self.primary_probe_name,)
        )

    def _resolve_loadcell(self):
        probe_list = self._get_probe_list()

        # 1) Check ProbeList / named [load_cell_probe ...]
        if probe_list is not None and hasattr(probe_list, "get_probe"):
            short = self.loadcell_name.split(" ")[-1]
            for cand in (self.loadcell_name, short):
                found = probe_list.get_probe(cand)
                if found is not None:
                    self.loadcell_probe = found
                    return
        for cand in (
            self.loadcell_name,
            "load_cell_probe " + self.loadcell_name,
        ):
            found = self._unwrap_probe(
                self.printer.lookup_object(cand, None)
            )
            if found is not None:
                self.loadcell_probe = found
                return

        # 2) Check standalone [load_cell ...]
        for cand in (self.loadcell_name, "load_cell " + self.loadcell_name):
            lc_obj = self.printer.lookup_object(cand, None)
            if lc_obj is not None:
                self.loadcell_sensor = lc_obj
                self.loadcell_endstop = self._try_init_loadcell_endstop(lc_obj)
                return

        raise self.printer.config_error(
            "beanz: loadcell '%s' not found" % (self.loadcell_name,)
        )

    def _try_init_loadcell_endstop(self, load_cell):
        try:
            from . import load_cell_probe
        except Exception:
            return None
        endstop_cls = getattr(load_cell_probe, "LoadCellEndstop", None)
        if endstop_cls is None or not hasattr(load_cell, "get_mcu"):
            return None
        try:
            candidate = endstop_cls(self.config, load_cell)
            if hasattr(candidate, "home_start"):
                return candidate
        except Exception as exc:
            logging.info("beanz: LoadCellEndstop init skipped (%s)", exc)
        return None

    def _register_commands(self):
        self.gcode.register_command(
            "BEANZ_CALIBRATE",
            self.cmd_BEANZ_CALIBRATE,
            desc=self.cmd_BEANZ_CALIBRATE_help,
        )
        self.gcode.register_command(
            "AUTO_BEANZ_CALIBRATE",
            self.cmd_BEANZ_CALIBRATE,
            desc=self.cmd_BEANZ_CALIBRATE_help,
        )
        self.gcode.register_command(
            "BEANZ_STATUS",
            self.cmd_BEANZ_STATUS,
            desc=self.cmd_BEANZ_STATUS_help,
        )

    def get_status(self, eventtime):
        return {
            "last_result": self.last_result or {},
            "sensor_x": self.sensor_x,
            "sensor_y": self.sensor_y,
            "safe_z": self.safe_z,
        }

    # ------------------------------------------------------------------
    # Geometry & Motion
    # ------------------------------------------------------------------

    def _get_probe_offsets(self):
        if hasattr(self.primary_probe, "get_offsets"):
            return self.primary_probe.get_offsets()
        raise self.printer.command_error(
            "beanz: primary_probe does not expose get_offsets()"
        )

    def _compute_targets(self):
        px, py, pz = self._get_probe_offsets()
        nozzle_xy = (self.sensor_x, self.sensor_y)
        probe_xy = (self.sensor_x - px, self.sensor_y - py)
        return probe_xy, nozzle_xy, pz

    def _ensure_homed(self):
        kin_status = self.toolhead.get_kinematics().get_status(
            self.reactor.monotonic()
        )
        homed = kin_status.get("homed_axes", "")
        if not all(axis in homed for axis in ("x", "y", "z")):
            self.gcode.run_script_from_command("G28")

    def _check_bounds(self, targets):
        kin_status = self.toolhead.get_kinematics().get_status(
            self.reactor.monotonic()
        )
        axis_min = kin_status.get("axis_minimum")
        axis_max = kin_status.get("axis_maximum")
        if axis_min is None or axis_max is None:
            return
        for label, (tx, ty) in targets:
            if tx < axis_min[0] or tx > axis_max[0]:
                raise self.printer.command_error(
                    "beanz: %s X=%.2f is outside stepper_x limits [%.2f, %.2f]"
                    % (label, tx, axis_min[0], axis_max[0])
                )
            if ty < axis_min[1] or ty > axis_max[1]:
                raise self.printer.command_error(
                    "beanz: %s Y=%.2f is outside stepper_y limits [%.2f, %.2f]"
                    % (label, ty, axis_min[1], axis_max[1])
                )

    def _move_safe_z(self):
        pos = list(self.toolhead.get_position())
        if pos[2] < self.safe_z:
            pos[2] = self.safe_z
            self.toolhead.manual_move(pos, self.travel_speed)
            self.toolhead.wait_moves()

    def _move_xy(self, x, y):
        self._move_safe_z()
        pos = list(self.toolhead.get_position())
        pos[0] = x
        pos[1] = y
        self.toolhead.manual_move(pos, self.travel_speed)
        self.toolhead.wait_moves()

    def _move_z(self, z, speed):
        pos = list(self.toolhead.get_position())
        pos[2] = z
        self.toolhead.manual_move(pos, speed)
        self.toolhead.wait_moves()

    # ------------------------------------------------------------------
    # Probing Helpers (Klipper / Kalico)
    # ------------------------------------------------------------------

    def _measure_with_klipper_probe(self, target_probe, gcmd, label, samples):
        if hasattr(target_probe, "start_probe_session"):
            vals = []
            proxy = _ProbeGCodeProxy(gcmd, {"PROBE_SPEED": self.probe_speed})
            session = target_probe.start_probe_session(proxy)
            try:
                for idx in range(samples):
                    session.run_probe(proxy)
                    epos = session.pull_probed_results()[-1]
                    z_val = float(
                        epos.test_z if hasattr(epos, "test_z") else epos[2]
                    )
                    vals.append(z_val)
                    gcmd.respond_info(
                        "beanz: %s sample %d/%d: z=%.5f"
                        % (label, idx + 1, samples, z_val)
                    )
            finally:
                session.end_probe_session()
            return statistics.median(vals), vals

        if hasattr(target_probe, "run_probe"):
            proxy = _ProbeGCodeProxy(
                gcmd,
                {
                    "PROBE_SPEED": self.probe_speed,
                    "SAMPLES": samples,
                    "SAMPLES_RESULT": "median",
                },
            )
            epos = target_probe.run_probe(proxy)
            z_val = float(epos.test_z if hasattr(epos, "test_z") else epos[2])
            gcmd.respond_info(
                "beanz: %s median (%d samples): z=%.5f" % (label, samples, z_val)
            )
            return z_val, [z_val]

        raise gcmd.error(
            "beanz: unsupported probe interface for '%s'" % (label,)
        )

    def _measure_loadcell_fallback(self, gcmd, samples):
        if self.loadcell_endstop is not None:
            phoming = self.printer.lookup_object("homing")
            kin_status = self.toolhead.get_kinematics().get_status(
                self.reactor.monotonic()
            )
            min_z = kin_status.get("axis_minimum", [0.0, 0.0, -5.0])[2]
            vals = []
            for idx in range(samples):
                self._move_safe_z()
                if hasattr(self.loadcell_sensor, "tare"):
                    try:
                        self.loadcell_sensor.tare()
                    except TypeError:
                        pass
                pos = list(self.toolhead.get_position())
                pos[2] = min_z
                epos = phoming.probing_move(
                    self.loadcell_endstop, pos, self.probe_speed
                )
                z_val = float(epos[2])
                vals.append(z_val)
                gcmd.respond_info(
                    "beanz: loadcell sample %d/%d: z=%.5f"
                    % (idx + 1, samples, z_val)
                )
            self._move_safe_z()
            return statistics.median(vals), vals

        sampler = _LoadCellStreamSampler(self.printer, self.loadcell_sensor)
        kin_status = self.toolhead.get_kinematics().get_status(
            self.reactor.monotonic()
        )
        min_z = kin_status.get("axis_minimum", [0.0, 0.0, -5.0])[2]
        vals = []
        sampler.start()
        try:
            for idx in range(samples):
                self._move_safe_z()
                if hasattr(self.loadcell_sensor, "tare"):
                    try:
                        self.loadcell_sensor.tare()
                    except TypeError:
                        pass
                baseline = sampler.read_force(1)
                if abs(baseline) >= self.DEFAULT_SAFETY_LIMIT:
                    raise gcmd.error(
                        "beanz: loadcell force %.1fg already above safety limit at safe_z"
                        % (abs(baseline),)
                    )
                cur_z = self.toolhead.get_position()[2]
                hit_z = None
                while cur_z > min_z:
                    cur_z = max(min_z, cur_z - self.DEFAULT_STEP_SIZE)
                    self._move_z(cur_z, self.probe_speed)
                    raw_f = sampler.read_force(1)
                    force = abs(raw_f - baseline)
                    if max(abs(raw_f), force) >= self.DEFAULT_SAFETY_LIMIT:
                        raise gcmd.error(
                            "beanz: loadcell force %.1fg exceeded safety limit"
                            % (max(abs(raw_f), force),)
                        )
                    if force >= self.DEFAULT_TRIGGER_FORCE:
                        hit_z = cur_z
                        break
                if hit_z is None:
                    raise gcmd.error(
                        "beanz: loadcell did not trigger above Z=%.2f" % (min_z,)
                    )
                vals.append(hit_z)
                gcmd.respond_info(
                    "beanz: loadcell sample %d/%d: z=%.5f"
                    % (idx + 1, samples, hit_z)
                )
        finally:
            sampler.stop()
            self._move_safe_z()
        return statistics.median(vals), vals

    def _measure_nozzle_on_loadcell(self, gcmd, samples):
        if self.loadcell_probe is not None:
            return self._measure_with_klipper_probe(
                self.loadcell_probe, gcmd, "loadcell", samples
            )
        return self._measure_loadcell_fallback(gcmd, samples)

    # ------------------------------------------------------------------
    # Z-Offset Math & Calibration Command
    # ------------------------------------------------------------------

    @staticmethod
    def calculate_offsets(nozzle_z, probe_raw_z, configured_z_offset):
        measured_z_offset = probe_raw_z - nozzle_z
        gcode_z_offset = configured_z_offset - measured_z_offset
        return measured_z_offset, gcode_z_offset

    cmd_BEANZ_CALIBRATE_help = (
        "Home, run prep_gcode, probe loadcell with primary_probe then nozzle, "
        "and apply exact Z offset"
    )

    def cmd_BEANZ_CALIBRATE(self, gcmd):
        samples = gcmd.get_int("SAMPLES", self.probe_samples, minval=1)
        apply_offset = bool(gcmd.get_int("APPLY", 1))

        if (
            not self.primary_probe_name
            or not self.loadcell_name
            or self.sensor_x is None
            or self.sensor_y is None
        ):
            raise gcmd.error(
                "beanz: primary_probe, loadcell, sensor_x, and sensor_y must "
                "all be configured before running BEANZ_CALIBRATE"
            )

        # 1. Home the printer
        self._ensure_homed()

        probe_xy, nozzle_xy, cfg_z_offset = self._compute_targets()
        self._check_bounds(
            [("primary_probe", probe_xy), ("nozzle_loadcell", nozzle_xy)]
        )

        # 2. Optional prep_gcode (after homing, before probing)
        self.prep_gcode.run_gcode_from_command()

        # 3 & 4. Measure primary_probe Z over loadcell, then nozzle Z over loadcell
        try:
            self._move_xy(*probe_xy)
            probe_raw_z, probe_vals = self._measure_with_klipper_probe(
                self.primary_probe, gcmd, "primary_probe", samples
            )

            self._move_xy(*nozzle_xy)
            nozzle_z, nozzle_vals = self._measure_nozzle_on_loadcell(
                gcmd, samples
            )
        finally:
            self._move_safe_z()
            self.end_gcode.run_gcode_from_command()

        # 5. Compare Z measurements & set offset
        measured_z_offset, gcode_z_offset = self.calculate_offsets(
            nozzle_z=nozzle_z,
            probe_raw_z=probe_raw_z,
            configured_z_offset=cfg_z_offset,
        )

        probe_spread = (
            max(probe_vals) - min(probe_vals) if len(probe_vals) > 1 else 0.0
        )
        nozzle_spread = (
            max(nozzle_vals) - min(nozzle_vals) if len(nozzle_vals) > 1 else 0.0
        )

        self.last_result = {
            "probe_raw_z": round(probe_raw_z, 5),
            "nozzle_z": round(nozzle_z, 5),
            "configured_z_offset": round(cfg_z_offset, 5),
            "measured_z_offset": round(measured_z_offset, 5),
            "gcode_z_offset": round(gcode_z_offset, 5),
            "probe_spread": round(probe_spread, 5),
            "nozzle_spread": round(nozzle_spread, 5),
            "probe_samples": [round(v, 5) for v in probe_vals],
            "nozzle_samples": [round(v, 5) for v in nozzle_vals],
        }

        gcmd.respond_info(
            "beanz: primary_probe_z=%.5f (spread=%.5f), nozzle_z=%.5f (spread=%.5f) -> "
            "measured_z_offset=%.5f (cfg=%.5f, gcode_z_offset=%+.5f)"
            % (
                probe_raw_z,
                probe_spread,
                nozzle_z,
                nozzle_spread,
                measured_z_offset,
                cfg_z_offset,
                gcode_z_offset,
            )
        )

        if apply_offset:
            if (
                self.max_offset_delta is not None
                and abs(gcode_z_offset) > self.max_offset_delta
            ):
                raise gcmd.error(
                    "beanz: calculated gcode_z_offset=%+.5f exceeds "
                    "max_offset_delta=%.5f; refusing to apply"
                    % (gcode_z_offset, self.max_offset_delta)
                )
            self.gcode.run_script_from_command(
                "SET_GCODE_OFFSET Z=%.5f" % (gcode_z_offset,)
            )

        if self.home_after_measurement:
            self.gcode.run_script_from_command("G28")

    cmd_BEANZ_STATUS_help = "Report Beanz configuration and last calibration result"

    def cmd_BEANZ_STATUS(self, gcmd):
        probe_xy, nozzle_xy, cfg_z_offset = self._compute_targets()
        msg = (
            "beanz: sensor=(%.2f, %.2f), probe_xy=(%.2f, %.2f), "
            "cfg_z_offset=%.4f, probe_speed=%.2f, probe_samples=%d"
            % (
                nozzle_xy[0],
                nozzle_xy[1],
                probe_xy[0],
                probe_xy[1],
                cfg_z_offset,
                self.probe_speed,
                self.probe_samples,
            )
        )
        if self.last_result:
            msg += (
                "\nlast_result: primary_probe_z=%.5f, nozzle_z=%.5f, "
                "measured_z_offset=%.5f, gcode_z_offset=%+.5f"
                % (
                    self.last_result["probe_raw_z"],
                    self.last_result["nozzle_z"],
                    self.last_result["measured_z_offset"],
                    self.last_result["gcode_z_offset"],
                )
            )
        gcmd.respond_info(msg)


def load_config(config):
    return Beanz(config)
