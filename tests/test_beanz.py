import collections
import os
import sys
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
EXTRAS_DIR = os.path.join(REPO_ROOT, "klippy", "extras")
if EXTRAS_DIR not in sys.path:
    sys.path.insert(0, EXTRAS_DIR)

import beanz  # noqa: E402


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
    def __init__(self, text="", event_log=None, name="gcode"):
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
    def __init__(
        self,
        homed="xyz",
        axis_min=(-15.0, -10.0, -10.0),
        axis_max=(245.0, 235.0, 250.0),
    ):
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
        self.pos = [110.0, 110.0, 5.0, 0.0]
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


class FakeProbeSession:
    def __init__(self, probe):
        self.probe = probe
        self.results = []
        self.ended = False

    def run_probe(self, gcmd):
        pos = self.probe.toolhead.pos
        z_val = self.probe.sample_zs[self.probe.idx % len(self.probe.sample_zs)]
        self.probe.idx += 1
        self.results.append(
            ProbeResult(
                bed_x=pos[0] + self.probe.x_offset,
                bed_y=pos[1] + self.probe.y_offset,
                bed_z=z_val - self.probe.z_offset,
                test_x=pos[0],
                test_y=pos[1],
                test_z=z_val,
            )
        )

    def pull_probed_results(self):
        return list(self.results)

    def end_probe_session(self):
        self.ended = True


class FakeKlipperSessionProbe:
    def __init__(self, toolhead, x_offset, y_offset, z_offset, sample_zs, event_log):
        self.toolhead = toolhead
        self.x_offset = x_offset
        self.y_offset = y_offset
        self.z_offset = z_offset
        self.sample_zs = list(sample_zs)
        self.event_log = event_log
        self.idx = 0
        self.speeds = []
        self.sessions = 0

    def get_offsets(self):
        return (self.x_offset, self.y_offset, self.z_offset)

    def start_probe_session(self, gcmd):
        self.sessions += 1
        self.speeds.append(gcmd.get_float("PROBE_SPEED", 1.0))
        pos = self.toolhead.get_position()
        self.event_log.append(("primary_probe", (round(pos[0], 2), round(pos[1], 2))))
        return FakeProbeSession(self)


class FakeKalicoProbe:
    def __init__(self, toolhead, x_offset, y_offset, z_offset, z_return, tag, event_log):
        self.toolhead = toolhead
        self.x_offset = x_offset
        self.y_offset = y_offset
        self.z_offset = z_offset
        self.z_return = z_return
        self.tag = tag
        self.event_log = event_log
        self.calls = []

    def get_offsets(self):
        return (self.x_offset, self.y_offset, self.z_offset)

    def run_probe(self, gcmd):
        pos = list(self.toolhead.get_position())
        self.calls.append(
            {
                "xy": (round(pos[0], 2), round(pos[1], 2)),
                "probe_speed": gcmd.get_float("PROBE_SPEED", 1.0),
                "samples": gcmd.get_int("SAMPLES", 1),
                "samples_result": gcmd.get("SAMPLES_RESULT", "median"),
            }
        )
        self.event_log.append((self.tag, (round(pos[0], 2), round(pos[1], 2))))
        return [pos[0], pos[1], self.z_return]


class FakeKalicoLoadCellWrapper:
    def __init__(self, inner):
        self._printer_probe = inner


class FakeProbeList:
    def __init__(self, default_probe, named_probes=None):
        self.default_probe = default_probe
        self.named_probes = named_probes or {}

    def get_default_probe(self):
        return self.default_probe

    def get_probe(self, name):
        return self.named_probes.get(name)


class FakeLoadCell:
    def __init__(self, toolhead, surface_z, stiffness=1500.0):
        self.toolhead = toolhead
        self.surface_z = surface_z
        self.stiffness = stiffness
        self.callbacks = []

    def add_client(self, cb):
        self.callbacks.append(cb)

    def tare(self):
        pass

    def get_status(self, eventtime):
        z = self.toolhead.get_position()[2]
        force = 0.0 if z >= self.surface_z else (self.surface_z - z) * self.stiffness
        return {"force_g": force}


class FakePrinter:
    def __init__(self, event_log=None, kin=None):
        self.event_log = event_log if event_log is not None else []
        self.objects = {
            "gcode": FakeGCode(event_log=self.event_log, kin=kin),
            "gcode_macro": FakeGCodeMacro(event_log=self.event_log),
        }
        self.handlers = {}
        self.reactor = FakeReactor()
        self.command_error = CommandError
        self.config_error = ConfigError

    def add_object(self, name, obj):
        self.objects[name] = obj

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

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
    error = ConfigError

    def __init__(self, printer, name, values):
        self.printer = printer
        self.name = name
        self.values = dict(values)

    def get_printer(self):
        return self.printer

    def get_name(self):
        return self.name

    def get(self, option, default=None):
        return self.values.get(option, default)

    def getfloat(self, option, default=None, above=None, minval=None):
        if option not in self.values:
            if default is None:
                raise ConfigError("missing %s" % (option,))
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


class TestBeanz(unittest.TestCase):
    def test_kalico_full_sequence_with_prep_end_and_rehome(self):
        log = []
        kin = FakeKinematics(homed="")
        printer = FakePrinter(event_log=log, kin=kin)
        toolhead = FakeToolhead(kin=kin)
        printer.add_object("toolhead", toolhead)

        primary = FakeKalicoProbe(
            toolhead, -31.8, -40.5, 2.00, 3.70, "primary_probe", log
        )
        loadcell = FakeKalicoProbe(
            toolhead, 0.0, 0.0, 0.0, 1.25, "loadcell", log
        )
        printer.add_object("probe", primary)
        printer.add_object("load_cell_probe", FakeKalicoLoadCellWrapper(loadcell))
        printer.add_object(
            "probes",
            FakeProbeList(
                primary, {"probe": primary, "load_cell_probe": loadcell}
            ),
        )

        cfg = FakeConfig(
            printer,
            "beanz",
            {
                "primary_probe": "probe",
                "loadcell": "load_cell_probe",
                "probe_speed": 1.0,
                "probe_samples": 3,
                "home_after_measurement": True,
                "sensor_x": -10.0,
                "sensor_y": 110.0,
                "travel_speed": 120.0,
                "safe_z": 10.0,
                "prep_gcode": "DEPLOY_SERVO",
                "end_gcode": "RETRACT_SERVO",
            },
        )
        plugin = beanz.load_config(cfg)
        printer.connect()

        plugin.cmd_BEANZ_CALIBRATE(FakeGCodeCommand())

        # Sequence: G28 -> prep_gcode -> primary_probe -> loadcell -> end_gcode -> SET_GCODE_OFFSET -> G28
        self.assertEqual(
            log,
            [
                ("gcode", "G28"),
                ("template", "prep_gcode", "DEPLOY_SERVO"),
                ("primary_probe", (21.8, 150.5)),
                ("loadcell", (-10.0, 110.0)),
                ("template", "end_gcode", "RETRACT_SERVO"),
                ("gcode", "SET_GCODE_OFFSET Z=-0.45000"),
                ("gcode", "G28"),
            ],
        )
        self.assertEqual(primary.calls[0]["samples"], 3)
        self.assertEqual(primary.calls[0]["probe_speed"], 1.0)
        self.assertEqual(loadcell.calls[0]["samples"], 3)
        self.assertEqual(loadcell.calls[0]["probe_speed"], 1.0)
        self.assertAlmostEqual(plugin.last_result["measured_z_offset"], 2.45, places=5)
        self.assertAlmostEqual(plugin.last_result["gcode_z_offset"], -0.45, places=5)
        # Ensure toolhead lifted to safe_z (10.0) before horizontal moves
        self.assertGreaterEqual(toolhead.moves[0][0][2], 10.0)

    def test_named_probes_and_klipper_session_median(self):
        log = []
        kin = FakeKinematics(homed="xyz")
        printer = FakePrinter(event_log=log, kin=kin)
        toolhead = FakeToolhead(kin=kin)
        printer.add_object("toolhead", toolhead)

        # Samples [3.80, 3.70, 3.72] -> median 3.72
        named_primary = FakeKlipperSessionProbe(
            toolhead, -31.8, -40.5, 2.00, [3.80, 3.70, 3.72], log
        )
        named_lc = FakeKalicoProbe(
            toolhead, 0.0, 0.0, 0.0, 1.25, "my_lc", log
        )
        printer.add_object(
            "probes",
            FakeProbeList(
                None, {"my_crtouch": named_primary, "my_lc": named_lc}
            ),
        )

        cfg = FakeConfig(
            printer,
            "beanz",
            {
                "primary_probe": "my_crtouch",
                "loadcell": "my_lc",
                "probe_speed": 1.5,
                "probe_samples": 3,
                "home_after_measurement": False,
                "sensor_x": -10.0,
                "sensor_y": 110.0,
                "travel_speed": 100.0,
                "safe_z": 12.0,
            },
        )
        plugin = beanz.load_config(cfg)
        printer.connect()

        plugin.cmd_BEANZ_CALIBRATE(FakeGCodeCommand())

        # median(3.80, 3.70, 3.72) = 3.72 -> 3.72 - 1.25 = 2.47 -> gcode offset = 2.00 - 2.47 = -0.47
        self.assertAlmostEqual(plugin.last_result["probe_raw_z"], 3.72, places=5)
        self.assertAlmostEqual(plugin.last_result["probe_spread"], 0.10, places=5)
        self.assertAlmostEqual(plugin.last_result["nozzle_spread"], 0.0, places=5)
        self.assertAlmostEqual(plugin.last_result["measured_z_offset"], 2.47, places=5)
        self.assertAlmostEqual(plugin.last_result["gcode_z_offset"], -0.47, places=5)
        self.assertEqual(named_primary.sessions, 1)
        self.assertEqual(named_primary.speeds, [1.5])
        self.assertEqual(log.count(("gcode", "G28")), 0)
        self.assertIn("BEANZ_CALIBRATE", plugin.gcode.commands)
        self.assertIn("AUTO_BEANZ_CALIBRATE", plugin.gcode.commands)
        self.assertIn("BEANZ_STATUS", plugin.gcode.commands)

    def test_standalone_load_cell_fallback(self):
        log = []
        kin = FakeKinematics(homed="xyz")
        printer = FakePrinter(event_log=log, kin=kin)
        toolhead = FakeToolhead(kin=kin)
        printer.add_object("toolhead", toolhead)

        primary = FakeKalicoProbe(
            toolhead, -31.8, -40.5, 2.00, 3.70, "primary_probe", log
        )
        printer.add_object("probe", primary)
        printer.add_object("load_cell", FakeLoadCell(toolhead, surface_z=1.30))

        cfg = FakeConfig(
            printer,
            "beanz",
            {
                "primary_probe": "bltouch",
                "loadcell": "load_cell",
                "probe_speed": 1.0,
                "probe_samples": 3,
                "home_after_measurement": False,
                "sensor_x": -10.0,
                "sensor_y": 110.0,
                "travel_speed": 120.0,
                "safe_z": 4.0,
            },
        )
        plugin = beanz.load_config(cfg)
        printer.connect()

        # Dry run (APPLY=0) calculates result without running SET_GCODE_OFFSET
        plugin.cmd_BEANZ_CALIBRATE(FakeGCodeCommand({"APPLY": 0}))
        self.assertAlmostEqual(plugin.last_result["nozzle_z"], 1.24, delta=0.025)
        self.assertEqual(printer.objects["gcode"].scripts, [])

    def test_requires_probes_and_coordinates(self):
        base = {
            "primary_probe": "probe",
            "loadcell": "load_cell",
            "sensor_x": -10.0,
            "sensor_y": 110.0,
        }
        for missing_key in ("primary_probe", "loadcell", "sensor_x", "sensor_y"):
            for bad_val in (None, "", "   "):
                printer = FakePrinter()
                vals = dict(base)
                if bad_val is None:
                    vals.pop(missing_key)
                else:
                    vals[missing_key] = bad_val
                with self.assertRaises(ConfigError, msg="%s=%r" % (missing_key, bad_val)):
                    beanz.load_config(FakeConfig(printer, "beanz", vals))

    def test_out_of_bounds_abort(self):
        kin = FakeKinematics(homed="xyz")
        printer = FakePrinter(kin=kin)
        toolhead = FakeToolhead(kin=kin)
        printer.add_object("toolhead", toolhead)
        printer.add_object(
            "probe", FakeKalicoProbe(toolhead, -31.8, -40.5, 2.0, 3.0, "p", [])
        )
        printer.add_object("load_cell", FakeLoadCell(toolhead, surface_z=1.0))

        cfg = FakeConfig(
            printer,
            "beanz",
            {
                "primary_probe": "probe",
                "loadcell": "load_cell",
                "sensor_x": 240.0,  # 240 - (-31.8) = 271.8 > 245 max
                "sensor_y": 110.0,
            },
        )
        plugin = beanz.load_config(cfg)
        printer.connect()
        with self.assertRaises(CommandError):
            plugin.cmd_BEANZ_CALIBRATE(FakeGCodeCommand())

    def test_max_offset_delta_guard(self):
        kin = FakeKinematics(homed="xyz")
        printer = FakePrinter(kin=kin)
        toolhead = FakeToolhead(kin=kin)
        printer.add_object("toolhead", toolhead)

        primary = FakeKalicoProbe(
            toolhead, -31.8, -40.5, 2.00, 4.50, "primary_probe", []
        )
        loadcell = FakeKalicoProbe(
            toolhead, 0.0, 0.0, 0.0, 1.00, "loadcell", []
        )
        printer.add_object("probe", primary)
        printer.add_object("load_cell_probe", FakeKalicoLoadCellWrapper(loadcell))
        printer.add_object(
            "probes",
            FakeProbeList(
                primary, {"probe": primary, "load_cell_probe": loadcell}
            ),
        )

        # measured_z_offset = 4.50 - 1.00 = 3.50 -> gcode_z_offset = 2.00 - 3.50 = -1.50
        cfg = FakeConfig(
            printer,
            "beanz",
            {
                "primary_probe": "probe",
                "loadcell": "load_cell_probe",
                "sensor_x": -10.0,
                "sensor_y": 110.0,
                "max_offset_delta": 1.0,
            },
        )
        plugin = beanz.load_config(cfg)
        printer.connect()

        # Dry run (APPLY=0) still reports the value without raising
        plugin.cmd_BEANZ_CALIBRATE(FakeGCodeCommand({"APPLY": 0}))
        self.assertAlmostEqual(plugin.last_result["gcode_z_offset"], -1.50, places=5)
        self.assertEqual(printer.objects["gcode"].scripts, [])

        # Applying (APPLY=1) refuses because |-1.50| > 1.0
        with self.assertRaises(CommandError):
            plugin.cmd_BEANZ_CALIBRATE(FakeGCodeCommand({"APPLY": 1}))
        self.assertEqual(printer.objects["gcode"].scripts, [])

    def test_fallback_tares_before_safety_check(self):
        class DriftingLoadCell(FakeLoadCell):
            def __init__(self, toolhead, surface_z):
                super().__init__(toolhead, surface_z)
                self.drift = 2000.0
                self.tared = False

            def tare(self):
                self.drift = 0.0
                self.tared = True

            def get_status(self, eventtime):
                base = super().get_status(eventtime)
                return {"force_g": base["force_g"] + self.drift}

        kin = FakeKinematics(homed="xyz")
        printer = FakePrinter(kin=kin)
        toolhead = FakeToolhead(kin=kin)
        printer.add_object("toolhead", toolhead)
        printer.add_object(
            "probe", FakeKalicoProbe(toolhead, -31.8, -40.5, 2.0, 3.7, "p", [])
        )
        lc = DriftingLoadCell(toolhead, surface_z=1.30)
        printer.add_object("load_cell", lc)

        cfg = FakeConfig(
            printer,
            "beanz",
            {
                "primary_probe": "probe",
                "loadcell": "load_cell",
                "sensor_x": -10.0,
                "sensor_y": 110.0,
                "safe_z": 4.0,
            },
        )
        plugin = beanz.load_config(cfg)
        printer.connect()

        plugin.cmd_BEANZ_CALIBRATE(FakeGCodeCommand({"APPLY": 0}))
        self.assertTrue(lc.tared)
        self.assertAlmostEqual(plugin.last_result["nozzle_z"], 1.24, delta=0.025)


if __name__ == "__main__":
    unittest.main()
