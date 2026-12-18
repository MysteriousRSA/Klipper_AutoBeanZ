# Klipper AutoBeanZ - Automatic Z-Offset Calibration using an off-bed
# Loadcell / Strain Gauge alongside any Klipper/Kalico bed probe ([probe] / [bltouch]).
#
# Copyright (C) 2026 Klipper_AutoBeanZ contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import logging
import statistics


class _ProbeGCodeProxy:
    """Wrap a GCodeCommand to pass AutoBeanZ speeds/samples into Klipper/Kalico probes."""

    def __init__(self, base_gcmd, overrides):
        self._base = base_gcmd
        self._overrides = {k.upper(): v for k, v in overrides.items() if v is not None}
        self.error = base_gcmd.error

    def _get_raw(self, name, default=None):
        key = name.upper()
        if key in self._overrides:
            return self._overrides[key]
        return self._base.get(name, default)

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
    """Subscribe to Klipper [load_cell] bulk updates and track live force."""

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
        """Return averaged recent force (grams), falling back to get_status."""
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
            "auto_beanz: unable to read force samples from [load_cell]"
        )


class AutoBeanZ:
    """Automatic Z-offset calibration comparing bed probe vs nozzle-on-loadcell."""

    def __init__(self, config):
        self.config = config
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.name = config.get_name()

        # Sensor sources (at least one explicitly configured, or auto-detected
        # from [load_cell_probe] / [load_cell] on klippy:connect):
        #   1. load_cell_probe (Kalico/SimpleAF native [load_cell_probe] with register_as_probe: False)
        #   2. load_cell       (Klipper native [load_cell <name>] fallback)
        #   3. trigger_pin     (digital endstop pin)
        self.load_cell_probe_name = config.get("load_cell_probe", None)
        self.load_cell_name = config.get("load_cell", None)
        self.trigger_pin = config.get("trigger_pin", None)
        self.bed_probe_name = config.get("probe", None)

        configured_sources = sum(
            1
            for v in (
                self.load_cell_probe_name,
                self.load_cell_name,
                self.trigger_pin,
            )
            if v
        )
        if configured_sources > 1:
            raise config.error(
                "auto_beanz: configure at most one of 'load_cell_probe', "
                "'load_cell', or 'trigger_pin'"
            )

        self.load_cell_method = config.getchoice(
            "load_cell_method",
            {"auto": "auto", "endstop": "endstop", "step": "step"},
            default="auto",
        )

        # Physical coordinates of the off-bed loadcell probe point(s)
        self.pad_points = self._parse_xy_points(config, "pad_xy_position")
        self.pad_xy = self.pad_points[0]
        self.probe_points_override = self._parse_xy_points(
            config, "probe_xy_position", required=False
        )
        if (
            self.probe_points_override is not None
            and len(self.probe_points_override) != len(self.pad_points)
        ):
            raise config.error(
                "auto_beanz: probe_xy_position count (%d) must match "
                "pad_xy_position count (%d)"
                % (len(self.probe_points_override), len(self.pad_points))
            )

        # Homing & motion parameters
        self.home_mode = config.getchoice(
            "home_mode",
            {"if_needed": "if_needed", "always": "always", "never": "never"},
            default="if_needed",
        )
        self.approach_z = config.getfloat("approach_z", 8.0, above=0.0)
        self.safe_z = config.getfloat(
            "safe_z", max(12.0, self.approach_z), above=0.0
        )
        if self.safe_z < self.approach_z:
            raise config.error(
                "auto_beanz: safe_z (%.2f) must be >= approach_z (%.2f)"
                % (self.safe_z, self.approach_z)
            )
        self.min_probe_z = config.getfloat("min_probe_z", -5.0)
        self.travel_speed = config.getfloat("travel_speed", 120.0, above=0.0)
        self.z_hop_speed = config.getfloat("z_hop_speed", 10.0, above=0.0)
        self.probing_speed = config.getfloat("probing_speed", 2.0, above=0.0)
        self.second_probing_speed = config.getfloat(
            "second_probing_speed", 1.0, above=0.0
        )

        # Pullback parameters (used both by Kalico [load_cell_probe] and fallback)
        pullback_dist = config.getfloat("pullback_dist", None, above=0.0)
        if pullback_dist is None:
            pullback_dist = config.getfloat("retract_dist", 0.5, above=0.0)
        self.pullback_dist = pullback_dist
        self.pullback_speed = config.getfloat("pullback_speed", 0.5, above=0.0)

        # Fallback [load_cell] step/force parameters
        self.trigger_force = config.getfloat("trigger_force", 75.0, above=0.0)
        self.pre_trigger_force = config.getfloat(
            "pre_trigger_force", 20.0, above=0.0
        )
        self.force_safety_limit = config.getfloat(
            "force_safety_limit", 1500.0, above=self.trigger_force
        )
        self.coarse_step_size = config.getfloat(
            "coarse_step_size", 0.05, above=0.0
        )
        self.fine_step_size = config.getfloat("fine_step_size", 0.01, above=0.0)
        self.step_settle_time = config.getfloat(
            "step_settle_time", 0.025, minval=0.0
        )
        self.tare_samples = config.getint("tare_samples", 5, minval=1)
        self.zero_force_extrapolation = config.getboolean(
            "zero_force_extrapolation", False
        )

        # Sampling & statistical consistency
        self.samples = config.getint("samples", 3, minval=1)
        self.samples_result = config.getchoice(
            "samples_result",
            {"median": "median", "average": "average"},
            default="median",
        )
        self.samples_tolerance = config.getfloat(
            "samples_tolerance", 0.05, minval=0.0
        )
        self.samples_tolerance_retries = config.getint(
            "samples_tolerance_retries", 3, minval=0
        )

        # Offset & safety tuning
        self.deflection_offset = config.getfloat("deflection_offset", 0.0)
        self.extra_offset = config.getfloat("extra_offset", 0.0)
        self.max_deviation = config.getfloat("max_deviation", 1.0, above=0.0)
        self.apply_offset = config.getboolean("apply_offset", True)
        # Default sequence: Home -> Clean -> Bed Probe -> Nozzle Loadcell -> Compare
        self.probe_nozzle_first = config.getboolean("probe_nozzle_first", False)

        # Optional temperature window for probing
        self.max_nozzle_temp = config.getfloat(
            "max_nozzle_temp", None, above=0.0
        )
        self.min_nozzle_temp = config.getfloat(
            "min_nozzle_temp", None, minval=0.0
        )

        # Optional nozzle cleaning sequence and post-calibration hook
        gcode_macro = self.printer.load_object(config, "gcode_macro")
        clean_tpl = config.get("nozzle_clean_gcode", None)
        clean_opt = (
            "nozzle_clean_gcode"
            if clean_tpl is not None
            else "before_calibrate_gcode"
        )
        self.nozzle_clean_gcode = gcode_macro.load_template(
            config, clean_opt, ""
        )
        self.after_calibrate_gcode = gcode_macro.load_template(
            config, "after_calibrate_gcode", ""
        )

        # Resolved on klippy:connect
        self.toolhead = None
        self.probe = None
        self.load_cell_probe = None
        self.load_cell = None
        self.mcu_endstop = None
        self.load_cell_endstop = None
        self.last_result = None

        if self.trigger_pin:
            ppins = self.printer.lookup_object("pins")
            self.mcu_endstop = ppins.setup_pin("endstop", self.trigger_pin)

        self.printer.register_event_handler("klippy:connect", self._handle_connect)
        if self.mcu_endstop is not None:
            self.printer.register_event_handler(
                "homing:home_rails_begin", self._handle_home_rails_begin
            )

        self._register_commands()

    def _handle_connect(self):
        self.toolhead = self.printer.lookup_object("toolhead")
        self.probe = self._resolve_bed_probe()

        if self.mcu_endstop is not None:
            return

        if self.load_cell_probe_name:
            self.load_cell_probe = self._lookup_load_cell_probe(
                self.load_cell_probe_name
            )
            return

        if self.load_cell_name:
            self.load_cell = self._lookup_load_cell(self.load_cell_name)
            if self.load_cell_method in ("auto", "endstop"):
                self.load_cell_endstop = self._try_init_load_cell_endstop()
            return

        # Auto-detect Kalico [load_cell_probe] first, then [load_cell]
        detected_lcp = self._try_autodetect_load_cell_probe()
        if detected_lcp is not None:
            self.load_cell_probe = detected_lcp
            return

        detected_lc = self.printer.lookup_object("load_cell", None)
        if detected_lc is not None:
            self.load_cell = detected_lc
            if self.load_cell_method in ("auto", "endstop"):
                self.load_cell_endstop = self._try_init_load_cell_endstop()
            return

        raise self.printer.config_error(
            "auto_beanz: no nozzle sensor configured or detected; configure "
            "[load_cell_probe] (register_as_probe: False), 'load_cell', or "
            "'trigger_pin'"
        )

    def _handle_home_rails_begin(self, homing_state, rails):
        return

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

    def _unwrap_probe(self, obj):
        if obj is None:
            return None
        if hasattr(obj, "run_probe") or hasattr(obj, "start_probe_session"):
            return obj
        if hasattr(obj, "_printer_probe"):
            return obj._printer_probe
        return None

    def _resolve_bed_probe(self):
        probe_list = self._get_probe_list()
        if self.bed_probe_name and probe_list is not None:
            found = probe_list.get_probe(self.bed_probe_name)
            if found is not None:
                return found
        if self.bed_probe_name:
            found = self._unwrap_probe(
                self.printer.lookup_object(self.bed_probe_name, None)
            )
            if found is not None:
                return found
            raise self.printer.config_error(
                "auto_beanz: could not find primary bed probe '%s'"
                % (self.bed_probe_name,)
            )
        if probe_list is not None and hasattr(probe_list, "get_default_probe"):
            default_probe = probe_list.get_default_probe()
            if default_probe is not None:
                return default_probe
        probe_obj = self.printer.lookup_object("probe", None)
        if probe_obj is None:
            raise self.printer.config_error(
                "auto_beanz: requires a [bltouch] or [probe] section"
            )
        return probe_obj

    def _try_autodetect_load_cell_probe(self):
        probe_list = self._get_probe_list()
        if probe_list is not None and hasattr(probe_list, "get_probe"):
            found = probe_list.get_probe("load_cell_probe")
            if found is not None and found is not self.probe:
                return found
        obj = self.printer.lookup_object("load_cell_probe", None)
        unwrapped = self._unwrap_probe(obj)
        if unwrapped is not None and unwrapped is not self.probe:
            return unwrapped
        return None

    def _lookup_load_cell_probe(self, name):
        probe_list = self._get_probe_list()
        if probe_list is not None and hasattr(probe_list, "get_probe"):
            short = name.split(" ")[-1]
            for cand in (name, short):
                found = probe_list.get_probe(cand)
                if found is not None:
                    return found
        candidates = [name]
        if not name.startswith("load_cell_probe"):
            candidates.insert(0, "load_cell_probe " + name)
        for cand in candidates:
            obj = self._unwrap_probe(self.printer.lookup_object(cand, None))
            if obj is not None:
                return obj
        raise self.printer.config_error(
            "auto_beanz: could not find load_cell_probe '%s'" % (name,)
        )

    def _lookup_load_cell(self, name):
        candidates = [name]
        if not name.startswith("load_cell"):
            candidates.insert(0, "load_cell " + name)
        for cand in candidates:
            obj = self.printer.lookup_object(cand, None)
            if obj is not None:
                return obj
        raise self.printer.config_error(
            "auto_beanz: could not find load_cell object '%s'" % (name,)
        )

    def _try_init_load_cell_endstop(self):
        if self.load_cell is None:
            return None
        try:
            from . import load_cell_probe
        except Exception:
            load_cell_probe = None

        if load_cell_probe is None or not hasattr(
            load_cell_probe, "LoadCellEndstop"
        ):
            if self.load_cell_method == "endstop":
                raise self.printer.config_error(
                    "auto_beanz: load_cell_method=endstop requested, but "
                    "LoadCellEndstop is unavailable in this Klipper build"
                )
            return None

        try:
            endstop_cls = load_cell_probe.LoadCellEndstop
            if hasattr(self.load_cell, "get_mcu"):
                candidate = endstop_cls(self.config, self.load_cell)
                if hasattr(candidate, "home_start"):
                    return candidate
        except Exception as exc:
            logging.info(
                "auto_beanz: LoadCellEndstop init failed (%s), using step probe",
                exc,
            )
            if self.load_cell_method == "endstop":
                raise self.printer.config_error(
                    "auto_beanz: LoadCellEndstop initialization failed: %s"
                    % (exc,)
                )
        return None

    def _register_commands(self):
        self.gcode.register_command(
            "AUTO_BEANZ_CALIBRATE",
            self.cmd_AUTO_BEANZ_CALIBRATE,
            desc=self.cmd_AUTO_BEANZ_CALIBRATE_help,
        )
        self.gcode.register_command(
            "AUTO_BEANZ_PROBE_NOZZLE",
            self.cmd_AUTO_BEANZ_PROBE_NOZZLE,
            desc=self.cmd_AUTO_BEANZ_PROBE_NOZZLE_help,
        )
        self.gcode.register_command(
            "AUTO_BEANZ_PROBE_BED_PROBE",
            self.cmd_AUTO_BEANZ_PROBE_BED_PROBE,
            desc=self.cmd_AUTO_BEANZ_PROBE_BED_PROBE_help,
        )
        self.gcode.register_command(
            "AUTO_BEANZ_PROBE_CRTOUCH",
            self.cmd_AUTO_BEANZ_PROBE_BED_PROBE,
            desc=self.cmd_AUTO_BEANZ_PROBE_BED_PROBE_help,
        )
        self.gcode.register_command(
            "AUTO_BEANZ_STATUS",
            self.cmd_AUTO_BEANZ_STATUS,
            desc=self.cmd_AUTO_BEANZ_STATUS_help,
        )
        self.gcode.register_command(
            "AUTO_BEANZ_SET_DEFLECTION",
            self.cmd_AUTO_BEANZ_SET_DEFLECTION,
            desc=self.cmd_AUTO_BEANZ_SET_DEFLECTION_help,
        )

    @staticmethod
    def _parse_xy_points(config, option, required=True):
        raw = config.get(option, None)
        if raw is None:
            if required:
                raise config.error(
                    "auto_beanz: missing required option '%s'" % (option,)
                )
            return None
        points = []
        for line in str(raw).replace(";", "\n").splitlines():
            clean = line.split("#", 1)[0].strip()
            if not clean:
                continue
            parts = [p.strip() for p in clean.split(",") if p.strip()]
            if len(parts) != 2:
                raise config.error(
                    "auto_beanz: invalid XY coordinate %r in '%s'"
                    % (clean, option)
                )
            try:
                points.append((float(parts[0]), float(parts[1])))
            except ValueError as exc:
                raise config.error(
                    "auto_beanz: non-numeric XY coordinate %r in '%s': %s"
                    % (clean, option, exc)
                )
        if not points:
            raise config.error(
                "auto_beanz: option '%s' must contain at least one X, Y pair"
                % (option,)
            )
        return points

    def _active_nozzle_mode(self):
        if self.mcu_endstop is not None:
            return "endstop"
        if self.load_cell_probe is not None:
            return "load_cell_probe"
        return "load_cell"

    def get_status(self, eventtime):
        return {
            "last_result": self.last_result or {},
            "deflection_offset": self.deflection_offset,
            "extra_offset": self.extra_offset,
            "pad_xy_position": [list(pt) for pt in self.pad_points],
            "mode": self._active_nozzle_mode(),
        }

    # ------------------------------------------------------------------
    # Geometry, Homing & Safety Validation
    # ------------------------------------------------------------------

    def _get_probe_offsets(self):
        if hasattr(self.probe, "get_offsets"):
            return self.probe.get_offsets()
        raise self.printer.command_error(
            "auto_beanz: active [probe]/[bltouch] does not expose get_offsets()"
        )

    def _compute_targets(self):
        px, py, pz = self._get_probe_offsets()
        targets = []
        for idx, (nozzle_x, nozzle_y) in enumerate(self.pad_points):
            if self.probe_points_override is not None:
                probe_toolhead_x, probe_toolhead_y = self.probe_points_override[idx]
            else:
                probe_toolhead_x = nozzle_x - px
                probe_toolhead_y = nozzle_y - py
            targets.append(
                ((nozzle_x, nozzle_y), (probe_toolhead_x, probe_toolhead_y))
            )
        return targets, pz

    def _ensure_homed(self, gcmd, home_override=None):
        kin_status = self.toolhead.get_kinematics().get_status(
            self.reactor.monotonic()
        )
        homed = kin_status.get("homed_axes", "")
        is_homed = all(axis in homed for axis in ("x", "y", "z"))

        if home_override is True or (
            home_override is None and self.home_mode == "always"
        ):
            self.gcode.run_script_from_command("G28")
        elif not is_homed:
            if home_override is False or self.home_mode == "never":
                raise self.printer.command_error(
                    "auto_beanz: Must home all axes (G28) before calibrating"
                )
            self.gcode.run_script_from_command("G28")

    def _check_homed_and_bounds(self, targets):
        kin_status = self.toolhead.get_kinematics().get_status(
            self.reactor.monotonic()
        )
        homed = kin_status.get("homed_axes", "")
        for axis in ("x", "y", "z"):
            if axis not in homed:
                raise self.printer.command_error(
                    "auto_beanz: Must home all axes (G28) before calibrating"
                )

        axis_min = kin_status.get("axis_minimum")
        axis_max = kin_status.get("axis_maximum")
        if axis_min is not None and axis_max is not None:
            for label, (tx, ty) in targets:
                if tx < axis_min[0] or tx > axis_max[0]:
                    raise self.printer.command_error(
                        "auto_beanz: %s X=%.2f is outside stepper_x limits "
                        "[%.2f, %.2f]"
                        % (label, tx, axis_min[0], axis_max[0])
                    )
                if ty < axis_min[1] or ty > axis_max[1]:
                    raise self.printer.command_error(
                        "auto_beanz: %s Y=%.2f is outside stepper_y limits "
                        "[%.2f, %.2f]"
                        % (label, ty, axis_min[1], axis_max[1])
                    )

    def _check_nozzle_temperature(self):
        if self.min_nozzle_temp is None and self.max_nozzle_temp is None:
            return
        extruder = self.printer.lookup_object("extruder", None)
        if extruder is None:
            return
        status = extruder.get_status(self.reactor.monotonic())
        temp = status.get("temperature", 0.0)
        if self.min_nozzle_temp is not None and temp < self.min_nozzle_temp:
            raise self.printer.command_error(
                "auto_beanz: nozzle temperature %.1fC is below min_nozzle_temp %.1fC"
                % (temp, self.min_nozzle_temp)
            )
        if self.max_nozzle_temp is not None and temp > self.max_nozzle_temp:
            raise self.printer.command_error(
                "auto_beanz: nozzle temperature %.1fC exceeds max_nozzle_temp %.1fC"
                % (temp, self.max_nozzle_temp)
            )

    # ------------------------------------------------------------------
    # Motion Helpers
    # ------------------------------------------------------------------

    def _move_z_safe(self, min_z=None):
        pos = list(self.toolhead.get_position())
        target_z = max(pos[2], self.safe_z if min_z is None else min_z)
        if target_z > pos[2]:
            pos[2] = target_z
            self.toolhead.manual_move(pos, self.z_hop_speed)
            self.toolhead.wait_moves()

    def _move_xy(self, x, y):
        self._move_z_safe()
        pos = list(self.toolhead.get_position())
        pos[0] = x
        pos[1] = y
        self.toolhead.manual_move(pos, self.travel_speed)
        self.toolhead.wait_moves()

    def _move_z(self, z, speed=None):
        pos = list(self.toolhead.get_position())
        pos[2] = z
        self.toolhead.manual_move(pos, speed or self.z_hop_speed)
        self.toolhead.wait_moves()

    # ------------------------------------------------------------------
    # Statistical Aggregation & Native Probe Runners
    # ------------------------------------------------------------------

    @staticmethod
    def _aggregate_samples(values, method):
        if method == "average":
            return sum(values) / len(values)
        return statistics.median(values)

    def _run_sampled(self, gcmd, probe_fn, label, samples=None):
        count = samples if samples is not None else self.samples
        retries = 0
        while True:
            results = []
            for idx in range(count):
                z_val = probe_fn(gcmd, sample_index=idx)
                results.append(z_val)
                gcmd.respond_info(
                    "auto_beanz: %s sample %d/%d: z=%.5f"
                    % (label, idx + 1, count, z_val)
                )
            spread = max(results) - min(results)
            if spread <= self.samples_tolerance or self.samples_tolerance == 0.0:
                return self._aggregate_samples(results, self.samples_result), results
            retries += 1
            if retries > self.samples_tolerance_retries:
                raise gcmd.error(
                    "auto_beanz: %s samples exceeded tolerance %.4fmm "
                    "(spread=%.4fmm, samples=%s)"
                    % (
                        label,
                        self.samples_tolerance,
                        spread,
                        [round(v, 5) for v in results],
                    )
                )
            gcmd.respond_info(
                "auto_beanz: %s spread %.4fmm > tolerance %.4fmm, retrying (%d/%d)"
                % (
                    label,
                    spread,
                    self.samples_tolerance,
                    retries,
                    self.samples_tolerance_retries,
                )
            )

    def _run_native_probe(self, target_probe, gcmd, label, samples, overrides=None):
        """
        Invoke Klipper's start_probe_session() or Kalico's run_probe().
        Returns (aggregated_raw_z, sample_list).
        """
        self._move_z(self.approach_z, self.z_hop_speed)

        if hasattr(target_probe, "start_probe_session"):
            def _one_session_sample(cur_gcmd, sample_index=0):
                session = target_probe.start_probe_session(cur_gcmd)
                try:
                    session.run_probe(cur_gcmd)
                    epos = session.pull_probed_results()[0]
                finally:
                    session.end_probe_session()
                return float(epos.test_z if hasattr(epos, "test_z") else epos[2])

            return self._run_sampled(gcmd, _one_session_sample, label, samples)

        if hasattr(target_probe, "run_probe"):
            params = {
                "SAMPLES": samples,
                "SAMPLES_TOLERANCE": self.samples_tolerance,
                "SAMPLES_TOLERANCE_RETRIES": self.samples_tolerance_retries,
                "SAMPLES_RESULT": self.samples_result,
            }
            if overrides:
                params.update(overrides)
            proxy = _ProbeGCodeProxy(gcmd, params)
            epos = target_probe.run_probe(proxy)
            z_val = float(epos.test_z if hasattr(epos, "test_z") else epos[2])
            gcmd.respond_info(
                "auto_beanz: %s (%d samples, %s): z=%.5f"
                % (label, samples, self.samples_result, z_val)
            )
            return z_val, [z_val]

        raise gcmd.error(
            "auto_beanz: unsupported probe interface on '%s'" % (label,)
        )

    def _probe_bed_probe_point(self, gcmd, label, samples):
        return self._run_native_probe(self.probe, gcmd, label, samples)

    # ------------------------------------------------------------------
    # Nozzle-on-Loadcell Probing
    # ------------------------------------------------------------------

    def _probe_nozzle_point(self, gcmd, label, samples):
        # Preferred: Kalico/SimpleAF native [load_cell_probe] (TapAnalysis + pullback)
        if self.load_cell_probe is not None:
            overrides = {
                "PROBE_SPEED": self.probing_speed,
                "LIFT_SPEED": self.z_hop_speed,
                "SAMPLE_RETRACT_DIST": self.pullback_dist,
            }
            # Respect Kalico's pullback validation bounds when overriding
            if 0.1 <= self.pullback_speed <= 1.0:
                overrides["PULLBACK_SPEED"] = self.pullback_speed
            if 0.01 <= self.pullback_dist <= 2.0:
                overrides["PULLBACK_DISTANCE"] = self.pullback_dist
            return self._run_native_probe(
                self.load_cell_probe, gcmd, label, samples, overrides=overrides
            )

        # Fallback: digital trigger_pin or mainline [load_cell] step/endstop probe
        return self._run_sampled(gcmd, self._probe_nozzle_once, label, samples)

    def _tare_load_cell(self, sampler):
        if hasattr(self.load_cell, "tare"):
            try:
                self.load_cell.tare()
            except TypeError:
                pass
        readings = []
        for _ in range(self.tare_samples):
            readings.append(sampler.read_force(min_new_samples=1))
        return sum(readings) / len(readings)

    @staticmethod
    def _linear_zero_intercept(points):
        """Given (z, force) points on linear contact ramp, return z at F=0."""
        n = len(points)
        if n < 2:
            return None
        sum_z = sum(p[0] for p in points)
        sum_f = sum(p[1] for p in points)
        sum_zz = sum(p[0] * p[0] for p in points)
        sum_zf = sum(p[0] * p[1] for p in points)
        denom = n * sum_zz - sum_z * sum_z
        if abs(denom) < 1e-12:
            return None
        slope = (n * sum_zf - sum_z * sum_f) / denom
        if slope >= -1e-6:
            return None
        intercept_f = (sum_f - slope * sum_z) / n
        return -intercept_f / slope

    def _probe_loadcell_endstop_once(self, gcmd, endstop, speed):
        phoming = self.printer.lookup_object("homing")
        pos = list(self.toolhead.get_position())
        pos[2] = self.min_probe_z
        epos = phoming.probing_move(endstop, pos, speed)
        return float(epos[2])

    def _probe_nozzle_once(self, gcmd, sample_index=0):
        if self.mcu_endstop is not None:
            self._move_z(self.approach_z, self.z_hop_speed)
            z_fast = self._probe_loadcell_endstop_once(
                gcmd, self.mcu_endstop, self.probing_speed
            )
            if self.second_probing_speed < self.probing_speed:
                self._move_z(z_fast + self.pullback_dist, self.pullback_speed)
                z_val = self._probe_loadcell_endstop_once(
                    gcmd, self.mcu_endstop, self.second_probing_speed
                )
            else:
                z_val = z_fast
            self._move_z(z_val + self.pullback_dist, self.pullback_speed)
            return z_val

        if self.load_cell_endstop is not None:
            self._move_z(self.approach_z, self.z_hop_speed)
            z_val = self._probe_loadcell_endstop_once(
                gcmd, self.load_cell_endstop, self.probing_speed
            )
            self._move_z(z_val + self.pullback_dist, self.pullback_speed)
            return z_val

        return self._probe_loadcell_step_once(gcmd)

    def _descend_until_force(
        self, gcmd, sampler, baseline, start_z, step_size, speed, threshold, phase
    ):
        cur_z = start_z
        ramp_points = []
        while cur_z > self.min_probe_z:
            cur_z = max(self.min_probe_z, cur_z - step_size)
            self._move_z(cur_z, speed)
            if self.step_settle_time > 0.0:
                self.reactor.pause(
                    self.reactor.monotonic() + self.step_settle_time
                )
            raw_force = sampler.read_force(min_new_samples=1)
            force = abs(raw_force - baseline)
            if max(abs(raw_force), force) >= self.force_safety_limit:
                raise gcmd.error(
                    "auto_beanz: force %.1fg exceeded force_safety_limit "
                    "%.1fg during %s probe!"
                    % (max(abs(raw_force), force), self.force_safety_limit, phase)
                )
            if force >= self.pre_trigger_force:
                ramp_points.append((cur_z, force))
            if force >= threshold:
                return cur_z, ramp_points
        return None, ramp_points

    def _probe_loadcell_step_once(self, gcmd):
        sampler = _LoadCellStreamSampler(self.printer, self.load_cell)
        sampler.start()
        try:
            self._move_z(self.approach_z, self.z_hop_speed)
            initial_raw = abs(sampler.read_force(min_new_samples=1))
            if initial_raw >= self.force_safety_limit:
                raise gcmd.error(
                    "auto_beanz: initial loadcell force %.1fg at approach_z=%.2f "
                    "exceeded force_safety_limit %.1fg!"
                    % (initial_raw, self.approach_z, self.force_safety_limit)
                )
            baseline = self._tare_load_cell(sampler)

            coarse_threshold = min(self.pre_trigger_force, self.trigger_force)
            coarse_hit_z, _ = self._descend_until_force(
                gcmd,
                sampler,
                baseline,
                self.toolhead.get_position()[2],
                self.coarse_step_size,
                self.probing_speed,
                coarse_threshold,
                "coarse",
            )
            if coarse_hit_z is None:
                raise gcmd.error(
                    "auto_beanz: loadcell did not trigger above min_probe_z=%.2f"
                    % (self.min_probe_z,)
                )

            retract_z = coarse_hit_z + self.pullback_dist
            self._move_z(retract_z, self.pullback_speed)
            baseline = self._tare_load_cell(sampler)

            trigger_z, ramp_points = self._descend_until_force(
                gcmd,
                sampler,
                baseline,
                retract_z,
                self.fine_step_size,
                self.second_probing_speed,
                self.trigger_force,
                "fine",
            )
            if trigger_z is None:
                raise gcmd.error(
                    "auto_beanz: loadcell did not reach trigger_force=%.1fg "
                    "above min_probe_z=%.2f"
                    % (self.trigger_force, self.min_probe_z)
                )

            z_zero = self._linear_zero_intercept(ramp_points)
            if z_zero is not None:
                est_deflection = z_zero - trigger_z
                gcmd.respond_info(
                    "auto_beanz: trigger_z=%.5f (at %.1fg), "
                    "extrapolated_zero_z=%.5f (est. deflection=%.4fmm)"
                    % (trigger_z, self.trigger_force, z_zero, est_deflection)
                )
                if self.zero_force_extrapolation and 0.0 <= est_deflection <= 0.5:
                    trigger_z = z_zero

            self._move_z(trigger_z + self.pullback_dist, self.pullback_speed)
            return trigger_z
        finally:
            sampler.stop()

    # ------------------------------------------------------------------
    # Z-Offset Math
    # ------------------------------------------------------------------

    @staticmethod
    def calculate_offsets(
        nozzle_z,
        probe_raw_z,
        configured_z_offset,
        deflection_offset=0.0,
        extra_offset=0.0,
    ):
        """
        Compute true bed-probe z_offset and required SET_GCODE_OFFSET Z value.

        When the bed probe triggers on the loadcell pad: toolhead Z = probe_raw_z.
        When the nozzle touches the same pad: toolhead Z = nozzle_z.
        Because the bed probe triggers below the nozzle tip:
            measured_z_offset = probe_raw_z - nozzle_z - deflection_offset
        And Klipper currently assumes z_offset = configured_z_offset, so:
            gcode_z_offset = configured_z_offset - measured_z_offset + extra_offset
        Positive deflection_offset or extra_offset moves the nozzle FURTHER
        away from the print bed.
        """
        measured_z_offset = probe_raw_z - nozzle_z - deflection_offset
        gcode_z_offset = configured_z_offset - measured_z_offset + extra_offset
        return measured_z_offset, gcode_z_offset

    # ------------------------------------------------------------------
    # G-Code Commands
    # ------------------------------------------------------------------

    cmd_AUTO_BEANZ_CALIBRATE_help = (
        "Home, clean nozzle (optional), probe loadcell with bed probe and "
        "nozzle, and set exact Z offset"
    )

    def cmd_AUTO_BEANZ_CALIBRATE(self, gcmd):
        deflection = gcmd.get_float("DEFLECTION_OFFSET", self.deflection_offset)
        extra = gcmd.get_float("EXTRA_OFFSET", self.extra_offset)
        samples = gcmd.get_int("SAMPLES", self.samples, minval=1)
        apply_offset = bool(gcmd.get_int("APPLY", 1 if self.apply_offset else 0))
        home_param = gcmd.get("HOME", None)
        home_override = None if home_param is None else bool(int(home_param))

        # 1. Home the printer
        self._ensure_homed(gcmd, home_override=home_override)

        targets, cfg_z_offset = self._compute_targets()
        bounds_checks = []
        for idx, (nozzle_xy, probe_xy) in enumerate(targets):
            suffix = "" if len(targets) == 1 else "_%d" % (idx + 1,)
            bounds_checks.append(("nozzle_pad" + suffix, nozzle_xy))
            bounds_checks.append(("probe_over_pad" + suffix, probe_xy))
        self._check_homed_and_bounds(bounds_checks)
        self._check_nozzle_temperature()

        # 2. Optional nozzle cleaning sequence
        self.nozzle_clean_gcode.run_gcode_from_command()

        # 3 & 4. Measure bed probe Z and nozzle Z over each loadcell point
        point_results = []
        all_nozzle_samples = []
        all_probe_samples = []
        try:
            for idx, (nozzle_xy, probe_xy) in enumerate(targets):
                pt_tag = "" if len(targets) == 1 else "_p%d" % (idx + 1,)
                if self.probe_nozzle_first:
                    self._move_xy(*nozzle_xy)
                    nozzle_z, nozzle_samples = self._probe_nozzle_point(
                        gcmd, "nozzle_loadcell" + pt_tag, samples
                    )
                    self._move_xy(*probe_xy)
                    probe_raw_z, probe_samples = self._probe_bed_probe_point(
                        gcmd, "bed_probe" + pt_tag, samples
                    )
                else:
                    self._move_xy(*probe_xy)
                    probe_raw_z, probe_samples = self._probe_bed_probe_point(
                        gcmd, "bed_probe" + pt_tag, samples
                    )
                    self._move_xy(*nozzle_xy)
                    nozzle_z, nozzle_samples = self._probe_nozzle_point(
                        gcmd, "nozzle_loadcell" + pt_tag, samples
                    )

                pt_measured, _ = self.calculate_offsets(
                    nozzle_z=nozzle_z,
                    probe_raw_z=probe_raw_z,
                    configured_z_offset=cfg_z_offset,
                    deflection_offset=deflection,
                    extra_offset=0.0,
                )
                point_results.append(
                    {
                        "nozzle_xy": list(nozzle_xy),
                        "probe_xy": list(probe_xy),
                        "nozzle_z": round(nozzle_z, 5),
                        "probe_raw_z": round(probe_raw_z, 5),
                        "measured_z_offset": round(pt_measured, 5),
                    }
                )
                all_nozzle_samples.extend(nozzle_samples)
                all_probe_samples.extend(probe_samples)
        finally:
            self._move_z_safe()

        # 5. Compare Z measurements & apply exact z_offset
        nozzle_z_agg = self._aggregate_samples(
            [p["nozzle_z"] for p in point_results], self.samples_result
        )
        probe_raw_z_agg = self._aggregate_samples(
            [p["probe_raw_z"] for p in point_results], self.samples_result
        )
        measured_z_offset = self._aggregate_samples(
            [p["measured_z_offset"] for p in point_results], self.samples_result
        )
        gcode_z_offset = cfg_z_offset - measured_z_offset + extra

        deviation = abs(measured_z_offset - cfg_z_offset)
        if deviation > self.max_deviation:
            raise gcmd.error(
                "auto_beanz: measured z_offset=%.5f differs from configured "
                "z_offset=%.5f by %.5fmm (> max_deviation=%.3fmm). Aborting!"
                % (
                    measured_z_offset,
                    cfg_z_offset,
                    deviation,
                    self.max_deviation,
                )
            )

        self.last_result = {
            "nozzle_z": round(nozzle_z_agg, 5),
            "probe_raw_z": round(probe_raw_z_agg, 5),
            "configured_z_offset": round(cfg_z_offset, 5),
            "measured_z_offset": round(measured_z_offset, 5),
            "gcode_z_offset": round(gcode_z_offset, 5),
            "nozzle_samples": [round(v, 5) for v in all_nozzle_samples],
            "probe_samples": [round(v, 5) for v in all_probe_samples],
            "points": point_results,
        }

        gcmd.respond_info(
            "auto_beanz: probe_raw_z=%.5f, nozzle_z=%.5f (%d pt) -> "
            "measured_z_offset=%.5f (cfg=%.5f, gcode_z_offset=%+.5f)"
            % (
                probe_raw_z_agg,
                nozzle_z_agg,
                len(point_results),
                measured_z_offset,
                cfg_z_offset,
                gcode_z_offset,
            )
        )

        if apply_offset:
            self.gcode.run_script_from_command(
                "SET_GCODE_OFFSET Z=%.5f" % (gcode_z_offset,)
            )
            gcmd.respond_info(
                "auto_beanz: applied SET_GCODE_OFFSET Z=%.5f" % (gcode_z_offset,)
            )

        self.after_calibrate_gcode.run_gcode_from_command()

    cmd_AUTO_BEANZ_PROBE_NOZZLE_help = (
        "Probe only the off-bed loadcell pad with the nozzle"
    )

    def cmd_AUTO_BEANZ_PROBE_NOZZLE(self, gcmd):
        samples = gcmd.get_int("SAMPLES", self.samples, minval=1)
        targets, _ = self._compute_targets()
        self._check_homed_and_bounds(
            [
                ("nozzle_pad" + ("" if len(targets) == 1 else "_%d" % (i + 1)), nxy)
                for i, (nxy, _) in enumerate(targets)
            ]
        )
        self._check_nozzle_temperature()
        vals = []
        try:
            for i, (nozzle_xy, _) in enumerate(targets):
                pt_tag = "" if len(targets) == 1 else "_p%d" % (i + 1,)
                self._move_xy(*nozzle_xy)
                nozzle_z, _ = self._probe_nozzle_point(
                    gcmd, "nozzle_loadcell" + pt_tag, samples
                )
                vals.append(nozzle_z)
        finally:
            self._move_z_safe()
        agg = self._aggregate_samples(vals, self.samples_result)
        gcmd.respond_info("auto_beanz: nozzle_z=%.5f" % (agg,))

    cmd_AUTO_BEANZ_PROBE_BED_PROBE_help = (
        "Probe only the off-bed loadcell pad with the primary bed probe"
    )

    def cmd_AUTO_BEANZ_PROBE_BED_PROBE(self, gcmd):
        samples = gcmd.get_int("SAMPLES", self.samples, minval=1)
        targets, cfg_z_offset = self._compute_targets()
        self._check_homed_and_bounds(
            [
                ("probe_over_pad" + ("" if len(targets) == 1 else "_%d" % (i + 1)), pxy)
                for i, (_, pxy) in enumerate(targets)
            ]
        )
        vals = []
        try:
            for i, (_, probe_xy) in enumerate(targets):
                pt_tag = "" if len(targets) == 1 else "_p%d" % (i + 1,)
                self._move_xy(*probe_xy)
                probe_raw_z, _ = self._probe_bed_probe_point(
                    gcmd, "bed_probe" + pt_tag, samples
                )
                vals.append(probe_raw_z)
        finally:
            self._move_z_safe()
        agg = self._aggregate_samples(vals, self.samples_result)
        gcmd.respond_info(
            "auto_beanz: probe_raw_z=%.5f (bed_z=%.5f)"
            % (agg, agg - cfg_z_offset)
        )

    cmd_AUTO_BEANZ_STATUS_help = "Report AutoBeanZ configuration and last result"

    def cmd_AUTO_BEANZ_STATUS(self, gcmd):
        targets, cfg_z_offset = self._compute_targets()
        pts_desc = ", ".join(
            "(nozzle=(%.2f, %.2f), probe=(%.2f, %.2f))"
            % (nxy[0], nxy[1], pxy[0], pxy[1])
            for nxy, pxy in targets
        )
        msg = (
            "auto_beanz: mode=%s, points=[%s], cfg_z_offset=%.4f, "
            "deflection_offset=%.4f, extra_offset=%.4f"
            % (
                self._active_nozzle_mode(),
                pts_desc,
                cfg_z_offset,
                self.deflection_offset,
                self.extra_offset,
            )
        )
        if self.last_result:
            msg += (
                "\nlast_result: probe_raw_z=%.5f, nozzle_z=%.5f, "
                "measured_z_offset=%.5f, gcode_z_offset=%+.5f"
                % (
                    self.last_result["probe_raw_z"],
                    self.last_result["nozzle_z"],
                    self.last_result["measured_z_offset"],
                    self.last_result["gcode_z_offset"],
                )
            )
        gcmd.respond_info(msg)

    cmd_AUTO_BEANZ_SET_DEFLECTION_help = (
        "Temporarily override deflection_offset or extra_offset at runtime"
    )

    def cmd_AUTO_BEANZ_SET_DEFLECTION(self, gcmd):
        if gcmd.get("DEFLECTION_OFFSET", None) is not None:
            self.deflection_offset = gcmd.get_float("DEFLECTION_OFFSET")
        if gcmd.get("EXTRA_OFFSET", None) is not None:
            self.extra_offset = gcmd.get_float("EXTRA_OFFSET")
        gcmd.respond_info(
            "auto_beanz: deflection_offset=%.5f, extra_offset=%.5f"
            % (self.deflection_offset, self.extra_offset)
        )


def load_config(config):
    return AutoBeanZ(config)
