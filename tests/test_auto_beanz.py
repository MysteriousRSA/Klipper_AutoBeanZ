import collections
import os
import sys
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
EXTRAS_DIR = os.path.join(REPO_ROOT, "klippy", "extras")
if EXTRAS_DIR not in sys.path:
    sys.path.insert(0, EXTRAS_DIR)

import auto_beanz  # noqa: E402


ProbeResult = collections.namedtuple(
    "probe_result", ["bed_x", "bed_y", "bed_z", "test_x", "test_y", "test_z"]
)


class CommandError(Exception):
    pass


class ConfigError(Exception):
    pass


class FakeReactor:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def pause(self, waketime):
        if waketime > self.now:
            self.now = waketime


class FakeGCodeCommand:
    error = CommandError

    def __init__(self, params=None):
        self.params = params or {}
        self.messages = []

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_float(self, name, default=None):
        if name not in self.params:
            return default
        return float(self.params[name])

    def get_int(self, name, default=None, minval=None):
        val = int(self.params.get(name, default))
        if minval is not None and val < minval:
            raise CommandError("value below minval")
        return val

    def respond_info(self, msg):
        self.messages.append(msg)


class FakeGCode:
    def __init__(self, event_log=None, kin=None):
        self.commands = {}
        self.scripts = []
        self.event_log = event_log if event_log is not None else []
        self.kin = kin

    def register_command(self, name, func, desc=None):
        self.commands[name] = func

    def run_script_from_command(self, script):
        self.scripts.append(script)
        self.event_log.append(("gcode", script))
        if script.strip().upper().startswith("G28") and self.kin is not None:
            self.kin.homed = "xyz"


class FakeTemplate:
    def __init__(self, text="", event_log=None, name="clean"):
        self.text = text
        self.runs = 0
        self.event_log = event_log
        self.name = name

    def run_gcode_from_command(self):
        self.runs += 1
        if self.event_log is not None and self.text:
            self.event_log.append(("template", self.name, self.text))


class FakeGCodeMacro:
    def __init__(self, event_log=None):
        self.event_log = event_log

    def load_template(self, config, option, default=""):
        return FakeTemplate(
            config.get(option, default), event_log=self.event_log, name=option
        )


class FakeKinematics:
    def __init__(self, homed="xyz", axis_min=(-15.0, -10.0, -10.0), axis_max=(245.0, 235.0, 250.0)):
        self.homed = homed
        self.axis_min = axis_min
        self.axis_max = axis_max

    def get_status(self, eventtime):
        return {
            "homed_axes": self.homed,
            "axis_minimum": list(self.axis_min),
            "axis_maximum": list(self.axis_max),
        }


class FakeToolhead:
    def __init__(self, kin=None):
        self.pos = [110.0, 110.0, 15.0, 0.0]
        self.kin = kin or FakeKinematics()
        self.moves = []

    def get_kinematics(self):
        return self.kin

    def get_position(self):
        return list(self.pos)

    def manual_move(self, pos, speed):
        self.pos = list(pos) + ([0.0] * (4 - len(pos)))
        self.moves.append((list(self.pos), speed))

    def wait_moves(self):
        pass


class FakeLoadCell:
    """Simulates an off-bed cantilever strain gauge around pad_surface_z."""

    def __init__(self, toolhead, pad_xy, pad_surface_z, stiffness_g_per_mm=1500.0, noise=0.0):
        self.toolhead = toolhead
        self.pad_xy = pad_xy
        self.pad_surface_z = pad_surface_z
        self.stiffness = stiffness_g_per_mm
        self.noise = noise
        self.callbacks = []
        self.tared = 0
        self.tare_offset = 0.0

    def add_client(self, cb):
        self.callbacks.append(cb)

    def tare(self):
        self.tared += 1
        self.tare_offset = 0.0

    def _surface_z(self, x, y):
        if callable(self.pad_surface_z):
            return self.pad_surface_z(x, y)
        return self.pad_surface_z

    def _current_force(self):
        x, y, z, _ = self.toolhead.get_position()
        if not callable(self.pad_surface_z):
            if abs(x - self.pad_xy[0]) > 8.0 or abs(y - self.pad_xy[1]) > 8.0:
                return 0.0
        surface_z = self._surface_z(x, y)
        if z >= surface_z:
            return self.noise
        compression = surface_z - z
        return compression * self.stiffness + self.noise

    def get_status(self, eventtime):
        return {"force_g": self._current_force(), "tare_counts": 0}


class FakeProbeSession:
    def __init__(self, probe, gcmd):
        self.probe = probe
        self.gcmd = gcmd
        self.results = []
        self.ended = False

    def run_probe(self, gcmd):
        raw_z = self.probe._compute_trigger_z()
        res = ProbeResult(
            bed_x=self.probe.toolhead.pos[0] + self.probe.x_offset,
            bed_y=self.probe.toolhead.pos[1] + self.probe.y_offset,
            bed_z=raw_z - self.probe.z_offset,
            test_x=self.probe.toolhead.pos[0],
            test_y=self.probe.toolhead.pos[1],
            test_z=raw_z,
        )
        self.results.append(res)

    def pull_probed_results(self):
        return list(self.results)

    def end_probe_session(self):
        self.ended = True


class FakeBLTouchModern:
    def __init__(self, toolhead, x_offset, y_offset, z_offset, true_z_offset, pad_surface_z):
        self.toolhead = toolhead
        self.x_offset = x_offset
        self.y_offset = y_offset
        self.z_offset = z_offset
        self.true_z_offset = true_z_offset
        self.pad_surface_z = pad_surface_z

    def get_offsets(self):
        return (self.x_offset, self.y_offset, self.z_offset)

    def _compute_trigger_z(self):
        if callable(self.pad_surface_z):
            px = self.toolhead.pos[0] + self.x_offset
            py = self.toolhead.pos[1] + self.y_offset
            return self.pad_surface_z(px, py) + self.true_z_offset
        return self.pad_surface_z + self.true_z_offset

    def start_probe_session(self, gcmd):
        return FakeProbeSession(self, gcmd)


class FakeBLTouchLegacy:
    def __init__(self, x_offset, y_offset, z_offset, true_z_offset, pad_surface_z):
        self.x_offset = x_offset
        self.y_offset = y_offset
        self.z_offset = z_offset
        self.true_z_offset = true_z_offset
        self.pad_surface_z = pad_surface_z

    def get_offsets(self):
        return (self.x_offset, self.y_offset, self.z_offset)

    def run_probe(self, gcmd):
        return [0.0, 0.0, self.pad_surface_z + self.true_z_offset]


class FakeHoming:
    def __init__(self, trigger_z):
        self.trigger_z = trigger_z
        self.calls = []

    def probing_move(self, mcu_endstop, pos, speed):
        self.calls.append((mcu_endstop, list(pos), speed))
        return [pos[0], pos[1], self.trigger_z]


class FakePins:
    def __init__(self):
        self.endstops = {}

    def setup_pin(self, pin_type, pin_desc):
        obj = ("endstop", pin_type, pin_desc)
        self.endstops[pin_desc] = obj
        return obj


class FakeKalicoLoadCellProbe:
    """Mimics Kalico LoadCellPrinterProbe wrapping a PrinterProbe."""

    class _InnerProbe:
        def __init__(self, toolhead, pad_surface_z, event_log):
            self.toolhead = toolhead
            self.pad_surface_z = pad_surface_z
            self.event_log = event_log
            self.calls = []

        def run_probe(self, gcmd):
            pos = list(self.toolhead.get_position())
            self.calls.append(
                {
                    "xy": (round(pos[0], 2), round(pos[1], 2)),
                    "samples": gcmd.get_int("SAMPLES", 1),
                    "probe_speed": gcmd.get_float("PROBE_SPEED", 2.0),
                    "pullback_speed": gcmd.get_float("PULLBACK_SPEED", None),
                    "pullback_distance": gcmd.get_float("PULLBACK_DISTANCE", None),
                }
            )
            self.event_log.append(("load_cell_probe", (round(pos[0], 2), round(pos[1], 2))))
            return [pos[0], pos[1], self.pad_surface_z]

    def __init__(self, toolhead, pad_surface_z, event_log):
        self._printer_probe = self._InnerProbe(toolhead, pad_surface_z, event_log)


class FakeProbeList:
    def __init__(self, default_probe, extra_probes=None):
        self.default_probe = default_probe
        self.extra_probes = extra_probes or {}

    def get_default_probe(self):
        return self.default_probe

    def get_probe(self, name):
        return self.extra_probes.get(name)


class FakeExtruder:
    def __init__(self, temp=150.0):
        self.temp = temp

    def get_status(self, eventtime):
        return {"temperature": self.temp}


class FakePrinter:
    def __init__(self):
        self.objects = {
            "gcode": FakeGCode(),
            "gcode_macro": FakeGCodeMacro(),
            "pins": FakePins(),
        }
        self.handlers = {}
        self.reactor = FakeReactor()
        self.command_error = CommandError
        self.config_error = ConfigError

    def add_object(self, name, obj):
        self.objects[name] = obj

    def lookup_object(self, name, default=None):
        if name in self.objects:
            return self.objects[name]
        return default

    def load_object(self, config, name):
        return self.objects[name]

    def register_event_handler(self, event, cb):
        self.handlers.setdefault(event, []).append(cb)

    def get_reactor(self):
        return self.reactor

    def connect(self):
        for cb in self.handlers.get("klippy:connect", []):
            cb()


class FakeConfig:
    def __init__(self, printer, name, values):
        self.printer = printer
        self.name = name
        self.values = dict(values)

    error = ConfigError

    def get_printer(self):
        return self.printer

    def get_name(self):
        return self.name

    def get(self, option, default=None):
        return self.values.get(option, default)

    def getfloat(self, option, default=None, above=None, minval=None):
        if option not in self.values:
            return default
        val = float(self.values[option])
        if above is not None and val <= above:
            raise ConfigError("%s must be > %s" % (option, above))
        if minval is not None and val < minval:
            raise ConfigError("%s must be >= %s" % (option, minval))
        return val

    def getint(self, option, default=None, minval=None):
        val = int(self.values.get(option, default))
        if minval is not None and val < minval:
            raise ConfigError("%s must be >= %s" % (option, minval))
        return val

    def getboolean(self, option, default=False):
        val = self.values.get(option, default)
        if isinstance(val, bool):
            return val
        return str(val).strip().lower() in ("1", "true", "yes", "on")

    def getfloatlist(self, option, default=None, count=None):
        if option not in self.values:
            return default
        raw = self.values[option]
        vals = [float(x.strip()) for x in str(raw).split(",")]
        if count is not None and len(vals) != count:
            raise ConfigError("%s expected %d floats" % (option, count))
        return vals

    def getchoice(self, option, choices, default=None):
        val = self.values.get(option, default)
        if val not in choices:
            raise ConfigError("%s invalid choice %r" % (option, val))
        return choices[val]


class TestAutoBeanZ(unittest.TestCase):
    def _build_env(
        self,
        pad_surface_z=1.25,
        cfg_z_offset=2.00,
        true_z_offset=2.45,
        extra_cfg=None,
        modern_probe=True,
        homed="xyz",
    ):
        printer = FakePrinter()
        toolhead = FakeToolhead(FakeKinematics(homed=homed))
        printer.add_object("toolhead", toolhead)

        if modern_probe:
            probe = FakeBLTouchModern(
                toolhead,
                x_offset=-31.8,
                y_offset=-40.5,
                z_offset=cfg_z_offset,
                true_z_offset=true_z_offset,
                pad_surface_z=pad_surface_z,
            )
        else:
            probe = FakeBLTouchLegacy(
                x_offset=-31.8,
                y_offset=-40.5,
                z_offset=cfg_z_offset,
                true_z_offset=true_z_offset,
                pad_surface_z=pad_surface_z,
            )
        printer.add_object("probe", probe)

        load_cell = FakeLoadCell(
            toolhead=toolhead,
            pad_xy=(-10.0, 110.0),
            pad_surface_z=pad_surface_z,
            stiffness_g_per_mm=1500.0,
        )
        printer.add_object("load_cell auto_beanz_cell", load_cell)

        cfg_vals = {
            "load_cell": "auto_beanz_cell",
            "pad_xy_position": "-10.0, 110.0",
            "safe_z": 12.0,
            "approach_z": 6.0,
            "trigger_force": 75.0,
            "pre_trigger_force": 15.0,
            "coarse_step_size": 0.1,
            "fine_step_size": 0.01,
            "step_settle_time": 0.0,
            "samples": 3,
            "max_deviation": 1.0,
        }
        if extra_cfg:
            cfg_vals.update(extra_cfg)

        config = FakeConfig(printer, "auto_beanz", cfg_vals)
        plugin = auto_beanz.load_config(config)
        printer.connect()
        return printer, toolhead, load_cell, probe, plugin

    def test_calculate_offsets_math(self):
        # Pad at 1.00, cfg_z_offset=2.00, true=2.45 -> shift = -0.45 -> nozzle_z=0.55, probe_raw_z=3.00
        measured, gcode_off = auto_beanz.AutoBeanZ.calculate_offsets(
            nozzle_z=0.55,
            probe_raw_z=3.00,
            configured_z_offset=2.00,
            deflection_offset=0.0,
            extra_offset=0.0,
        )
        self.assertAlmostEqual(measured, 2.45, places=5)
        self.assertAlmostEqual(gcode_off, -0.45, places=5)

        # Positive deflection_offset moves nozzle further from bed (+gcode_off)
        measured_d, gcode_d = auto_beanz.AutoBeanZ.calculate_offsets(
            nozzle_z=0.50,
            probe_raw_z=3.00,
            configured_z_offset=2.00,
            deflection_offset=0.05,
            extra_offset=0.02,
        )
        self.assertAlmostEqual(measured_d, 2.45, places=5)
        self.assertAlmostEqual(gcode_d, -0.43, places=5)

    def test_calibrate_step_probe_modern_bltouch(self):
        printer, toolhead, _, _, plugin = self._build_env(
            pad_surface_z=1.25,
            cfg_z_offset=2.00,
            true_z_offset=2.45,
            extra_cfg={"zero_force_extrapolation": True},
        )
        gcmd = FakeGCodeCommand()
        plugin.cmd_AUTO_BEANZ_CALIBRATE(gcmd)

        # With zero_force_extrapolation=True on linear Hookean cantilever,
        # nozzle_z matches pad_surface_z (1.25) within fine step resolution.
        self.assertIsNotNone(plugin.last_result)
        self.assertAlmostEqual(plugin.last_result["measured_z_offset"], 2.45, delta=0.015)
        self.assertAlmostEqual(plugin.last_result["gcode_z_offset"], -0.45, delta=0.015)
        self.assertEqual(len(printer.objects["gcode"].scripts), 1)
        self.assertTrue(printer.objects["gcode"].scripts[0].startswith("SET_GCODE_OFFSET Z="))

        # Verify CR-Touch target coordinates: (-10 - (-31.8), 110 - (-40.5)) = (21.8, 150.5)
        xy_targets = {(round(m[0][0], 2), round(m[0][1], 2)) for m in toolhead.moves}
        self.assertIn((-10.0, 110.0), xy_targets)
        self.assertIn((21.8, 150.5), xy_targets)

    def test_calibrate_legacy_probe_without_extrapolation(self):
        # At trigger_force=75g and stiffness=1500g/mm, cantilever deflects 0.05mm.
        printer, _, _, _, plugin = self._build_env(
            pad_surface_z=1.25,
            cfg_z_offset=2.50,
            true_z_offset=2.45,
            extra_cfg={"deflection_offset": 0.05},
            modern_probe=False,
        )
        gcmd = FakeGCodeCommand()
        plugin.cmd_AUTO_BEANZ_CALIBRATE(gcmd)

        self.assertAlmostEqual(plugin.last_result["measured_z_offset"], 2.45, delta=0.015)
        self.assertAlmostEqual(plugin.last_result["gcode_z_offset"], 0.05, delta=0.015)

    def test_endstop_trigger_pin_mode(self):
        printer = FakePrinter()
        toolhead = FakeToolhead()
        printer.add_object("toolhead", toolhead)
        probe = FakeBLTouchModern(
            toolhead,
            x_offset=-31.8,
            y_offset=-40.5,
            z_offset=2.10,
            true_z_offset=2.45,
            pad_surface_z=0.80,
        )
        printer.add_object("probe", probe)
        printer.add_object("homing", FakeHoming(trigger_z=0.80))

        cfg = FakeConfig(
            printer,
            "auto_beanz",
            {
                "trigger_pin": "^PC4",
                "pad_xy_position": "-10.0, 110.0",
                "samples": 2,
                "safe_z": 10.0,
                "approach_z": 5.0,
                "probing_speed": 2.0,
                "second_probing_speed": 1.0,
            },
        )
        plugin = auto_beanz.load_config(cfg)
        printer.connect()
        plugin.cmd_AUTO_BEANZ_CALIBRATE(FakeGCodeCommand())

        self.assertAlmostEqual(plugin.last_result["measured_z_offset"], 2.45, places=5)
        self.assertAlmostEqual(plugin.last_result["gcode_z_offset"], -0.35, places=5)

    def test_max_deviation_abort(self):
        printer, _, _, _, plugin = self._build_env(
            pad_surface_z=1.0,
            cfg_z_offset=1.0,
            true_z_offset=3.0,
            extra_cfg={"max_deviation": 0.5},
        )
        with self.assertRaises(CommandError):
            plugin.cmd_AUTO_BEANZ_CALIBRATE(FakeGCodeCommand())
        self.assertEqual(printer.objects["gcode"].scripts, [])

    def test_unhomed_abort(self):
        _, _, _, _, plugin = self._build_env(
            homed="xy", extra_cfg={"home_mode": "never"}
        )
        with self.assertRaises(CommandError):
            plugin.cmd_AUTO_BEANZ_CALIBRATE(FakeGCodeCommand())

    def test_kalico_sequence_home_clean_probe_then_load_cell_probe(self):
        event_log = []
        kin = FakeKinematics(homed="")
        printer = FakePrinter()
        printer.add_object("gcode", FakeGCode(event_log=event_log, kin=kin))
        printer.add_object("gcode_macro", FakeGCodeMacro(event_log=event_log))
        toolhead = FakeToolhead(kin=kin)
        printer.add_object("toolhead", toolhead)

        class _SeqBLTouch(FakeBLTouchModern):
            def start_probe_session(self, gcmd):
                pos = list(self.toolhead.get_position())
                event_log.append(("bed_probe", (round(pos[0], 2), round(pos[1], 2))))
                return super().start_probe_session(gcmd)

        bed_probe = _SeqBLTouch(
            toolhead,
            x_offset=-31.8,
            y_offset=-40.5,
            z_offset=2.00,
            true_z_offset=2.45,
            pad_surface_z=1.25,
        )
        lc_probe = FakeKalicoLoadCellProbe(toolhead, pad_surface_z=1.25, event_log=event_log)
        printer.add_object("probe", bed_probe)
        printer.add_object("load_cell_probe", lc_probe)
        printer.add_object(
            "probes",
            FakeProbeList(
                bed_probe,
                {"probe": bed_probe, "load_cell_probe": lc_probe._printer_probe},
            ),
        )

        cfg = FakeConfig(
            printer,
            "auto_beanz",
            {
                "pad_xy_position": "-10.0, 110.0",
                "nozzle_clean_gcode": "CLEAN_NOZZLE",
                "probing_speed": 1.5,
                "pullback_speed": 0.4,
                "pullback_dist": 0.3,
                "samples": 3,
            },
        )
        plugin = auto_beanz.load_config(cfg)
        printer.connect()

        self.assertEqual(plugin._active_nozzle_mode(), "load_cell_probe")
        plugin.cmd_AUTO_BEANZ_CALIBRATE(FakeGCodeCommand())

        # Exact order: G28 -> clean -> bed_probe -> load_cell_probe -> SET_GCODE_OFFSET
        kinds = [e[0] for e in event_log]
        self.assertEqual(kinds[0], "gcode")
        self.assertEqual(event_log[0][1], "G28")
        self.assertEqual(kinds[1], "template")
        self.assertEqual(kinds[2], "bed_probe")
        self.assertEqual(event_log[2][1], (21.8, 150.5))
        # bed_probe ran 3 samples, then load_cell_probe ran once with SAMPLES=3
        lc_idx = kinds.index("load_cell_probe")
        self.assertEqual(event_log[lc_idx][1], (-10.0, 110.0))
        self.assertEqual(kinds[-1], "gcode")
        self.assertTrue(event_log[-1][1].startswith("SET_GCODE_OFFSET Z="))

        # Check Kalico load_cell_probe received pullback & speed overrides
        lc_call = lc_probe._printer_probe.calls[0]
        self.assertEqual(lc_call["samples"], 3)
        self.assertEqual(lc_call["probe_speed"], 1.5)
        self.assertEqual(lc_call["pullback_speed"], 0.4)
        self.assertEqual(lc_call["pullback_distance"], 0.3)

        self.assertAlmostEqual(plugin.last_result["measured_z_offset"], 2.45, places=5)
        self.assertAlmostEqual(plugin.last_result["gcode_z_offset"], -0.45, places=5)

    def test_out_of_bounds_abort(self):
        # Pad at X=240 with x_offset=-31.8 means CR-Touch needs X=271.8 > axis_max 245
        _, _, _, _, plugin = self._build_env(
            extra_cfg={"pad_xy_position": "240.0, 110.0"}
        )
        with self.assertRaises(CommandError) as ctx:
            plugin.cmd_AUTO_BEANZ_CALIBRATE(FakeGCodeCommand())
        self.assertIn("probe_over_pad", str(ctx.exception))

    def test_temperature_guard(self):
        printer, _, _, _, plugin = self._build_env(
            extra_cfg={"min_nozzle_temp": 140.0, "max_nozzle_temp": 170.0}
        )
        printer.add_object("extruder", FakeExtruder(temp=215.0))
        with self.assertRaises(CommandError):
            plugin.cmd_AUTO_BEANZ_CALIBRATE(FakeGCodeCommand())

    def test_probe_bed_probe_and_alias_commands(self):
        _, _, _, _, plugin = self._build_env(
            pad_surface_z=1.25,
            cfg_z_offset=2.00,
            true_z_offset=2.45,
        )
        gcmd_new = FakeGCodeCommand()
        plugin.cmd_AUTO_BEANZ_PROBE_BED_PROBE(gcmd_new)
        self.assertTrue(any("probe_raw_z=3.70000" in m for m in gcmd_new.messages))
        self.assertIn("AUTO_BEANZ_PROBE_BED_PROBE", plugin.gcode.commands)
        self.assertIn("AUTO_BEANZ_PROBE_CRTOUCH", plugin.gcode.commands)

    def test_multipoint_tilted_pad_and_pullback_speed(self):
        # Tilted pad: Z varies linearly with X and Y across two probe points
        tilted_z = lambda x, y: 1.0 + 0.05 * (x + 10.0) + 0.02 * (y - 110.0)
        printer, toolhead, _, _, plugin = self._build_env(
            pad_surface_z=tilted_z,
            cfg_z_offset=2.00,
            true_z_offset=2.45,
            extra_cfg={
                "pad_xy_position": "\n    -10.0, 110.0\n    -6.0, 114.0",
                "pullback_speed": 4.25,
                "pullback_dist": 1.25,
                "zero_force_extrapolation": True,
                "samples": 2,
            },
        )
        plugin.cmd_AUTO_BEANZ_CALIBRATE(FakeGCodeCommand())

        self.assertEqual(len(plugin.last_result["points"]), 2)
        self.assertAlmostEqual(plugin.last_result["measured_z_offset"], 2.45, delta=0.015)
        self.assertAlmostEqual(plugin.last_result["gcode_z_offset"], -0.45, delta=0.015)
        pullback_moves = [m for m in toolhead.moves if m[1] == 4.25]
        self.assertGreater(len(pullback_moves), 0)

    def test_force_safety_limit_abort(self):
        _, _, load_cell, _, plugin = self._build_env(
            pad_surface_z=10.0,  # Above approach_z=6.0 -> instant huge force
            extra_cfg={"force_safety_limit": 500.0},
        )
        load_cell.stiffness = 2000.0
        with self.assertRaises(CommandError) as ctx:
            plugin.cmd_AUTO_BEANZ_PROBE_NOZZLE(FakeGCodeCommand())
        self.assertIn("force_safety_limit", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
