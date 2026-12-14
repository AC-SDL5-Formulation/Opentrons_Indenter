"""ianV2: calibration persistence, main-faithful run loop, partial CSVs."""

import csv
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import indenter.run.controller as controller_mod  # noqa: E402
from indenter.hardware.cnc import CNC_Machine  # noqa: E402
from indenter.hardware.force import ForceSensor  # noqa: E402
from indenter.hardware.state import MachineState  # noqa: E402
from indenter.plate import well_index, well_label  # noqa: E402
from indenter.run.controller import IndentController  # noqa: E402
from indenter.run.settings import RunSettings  # noqa: E402
from indenter.run.stress import stress_kpa  # noqa: E402


class PlateTests(unittest.TestCase):
    def test_labels_follow_main_index_order(self):
        self.assertEqual(well_label(0), "A1")
        self.assertEqual(well_label(5), "F1")
        self.assertEqual(well_label(6), "A2")
        self.assertEqual(well_label(47), "F8")
        for i in range(48):
            self.assertEqual(well_index(well_label(i)), i)


class MainParityTests(unittest.TestCase):
    def test_defaults_match_main_script(self):
        s = RunSettings()
        self.assertEqual(s.expected_height, 18.0)
        self.assertEqual(s.force_stop_n, 5.0)
        self.assertEqual(s.height_offset, 22.0)
        self.assertEqual(s.height_step, 0.05)
        self.assertEqual((s.coarse_step, s.coarse_force, s.coarse_backoff, s.coarse_max_steps), (0.5, 0.07, 0.6, 50))
        self.assertEqual((s.fine_step, s.fine_force, s.fine_backoff, s.fine_max_steps), (0.1, 0.05, 0.15, 100))
        self.assertEqual((s.indent_step, s.indent_max_steps), (0.05, 1000))
        self.assertEqual((s.crack_drop_frac, s.crack_min_points), (0.65, 5))
        self.assertEqual((s.blank_reads, s.blank_average, s.read_samples), (16, False, 8))

    def test_stress_matches_main_formula(self):
        for f in (0.0, 0.1234, 1.0, 4.9876):
            main_value = round(((f / 25520) * 1000) * 1000, 4)
            self.assertEqual(stress_kpa(f, 25.52), main_value)

    def test_ui_strings_are_coerced(self):
        s = RunSettings.from_dict({"force_stop_n": "3.5", "crack_min_points": "7", "stop_on_crack": "false"})
        self.assertEqual(s.force_stop_n, 3.5)
        self.assertEqual(s.crack_min_points, 7)
        self.assertFalse(s.stop_on_crack)


class ForceSignTests(unittest.TestCase):
    class _S:
        sensor_description = "Force"

        def __init__(self, v):
            self.values = [v]

        def clear(self):
            self.values = []

    def test_raw_sign_matches_main(self):
        f = ForceSensor()
        self.assertEqual(f._value_from_sensors([self._S(1.25)]), 1.25)  # main used the value as-is

    def test_invert_toggle(self):
        f = ForceSensor()
        f.invert = True
        self.assertEqual(f._value_from_sensors([self._S(1.25)]), -1.25)

    def test_defaults_include_main_pacing(self):
        s = RunSettings()
        self.assertFalse(s.invert_force)
        self.assertEqual(s.step_dwell_s, 1.0)


class StateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "machine_state.json"

    def test_fresh_state_is_locked(self):
        st = MachineState(self.path)
        self.assertTrue(st.lock_reason())

    def test_origin_then_a1_unlocks_and_survives_restart(self):
        st = MachineState(self.path)
        st.set_origin()
        self.assertIn("A1", st.lock_reason())
        st.save_a1("main_rack_A", 78.1, 71.6)
        self.assertEqual(st.lock_reason(), "")
        st2 = MachineState(self.path)
        self.assertEqual(st2.lock_reason(), "")
        self.assertEqual(st2.calibration_for("main_rack_A")["x_origin"], 78.1)

    def test_interrupted_move_marks_dirty_on_reload(self):
        st = MachineState(self.path)
        st.set_origin()
        st.save_a1("main_rack_A", 77.5, 72)
        st.begin_move({"x": 10, "y": 10, "z": -5})  # app dies here
        st2 = MachineState(self.path)
        self.assertTrue(st2.dirty)
        self.assertIn("no longer trusted", st2.lock_reason())

    def test_completed_move_saves_position(self):
        st = MachineState(self.path)
        st.begin_move({"x": 1, "y": 2, "z": -3})
        st.end_move(1, 2, -3)
        self.assertEqual(MachineState(self.path).position, {"x": 1, "y": 2, "z": -3})


class _FakeSerial:
    def __init__(self):
        self.sent = []
        self.is_open = True

    def write(self, data):
        self.sent.append(data.decode())

    def readline(self):
        return b"ok\n"

    def reset_input_buffer(self):
        pass


class CncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.state = MachineState(self.tmp / "s.json")

    def test_calibration_overrides_yaml_a1_but_keeps_spacing(self):
        cnc = CNC_Machine(virtual=True, state=self.state)
        yaml_x1, yaml_y1, _ = cnc.get_location_position("main_rack_A", 1)
        self.state.save_a1("main_rack_A", 80.0, 70.0)
        x0, y0, _ = cnc.get_location_position("main_rack_A", 0)
        x1, y1, _ = cnc.get_location_position("main_rack_A", 1)
        x6, y6, _ = cnc.get_location_position("main_rack_A", 6)
        self.assertEqual((x0, y0), (80.0, 70.0))
        self.assertAlmostEqual(x1 - x0, 13.08)
        self.assertAlmostEqual(y6 - y0, 13.08)
        self.assertNotEqual((x1, y1), (yaml_x1, yaml_y1))

    def test_restore_sends_g92_with_saved_position(self):
        self.state.end_move(12.5, 40.0, -3.0)
        cnc = CNC_Machine(virtual=False, state=self.state)
        cnc._ser = _FakeSerial()
        cnc.restore_position()
        self.assertIn("G92 X12.5 Y40.0 Z-3.0\n", cnc._ser.sent)
        self.assertEqual((cnc.x, cnc.y, cnc.z), (12.5, 40.0, -3.0))

    def test_mpos_is_converted_with_wco(self):
        cnc = CNC_Machine(virtual=False, state=self.state)
        cnc._parse_position("<Idle|MPos:0.000,0.000,0.000|FS:0,0|WCO:-12.500,-40.000,3.000>")
        self.assertEqual((cnc.x, cnc.y, cnc.z), (12.5, 40.0, -3.0))
        cnc._parse_position("<Idle|MPos:1.000,0.000,0.000|FS:0,0>")  # WCO cached
        self.assertEqual((cnc.x, cnc.y, cnc.z), (13.5, 40.0, -3.0))
        cnc._parse_position("<Idle|WPos:5.000,6.000,-7.000|FS:0,0>")
        self.assertEqual((cnc.x, cnc.y, cnc.z), (5.0, 6.0, -7.0))


class RunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        controller_mod.RESULTS_DIR = self.tmp
        self.cnc = CNC_Machine(virtual=True)
        self.cnc.connect()
        self.force = ForceSensor(virtual=True)
        self.force.connect("virtual")
        self.events = []
        self.ctl = IndentController(self.cnc, self.force, emit=lambda e, p: self.events.append((e, p)))

    def _settings(self, wells):
        return RunSettings.from_dict({"wells": wells, "virtual": True, "experiment_name": "unit test"})

    def _rows(self):
        with open(self.ctl.last_csv) as fh:
            return list(csv.DictReader(fh))

    def test_full_run_writes_csv_with_kpa_and_well_ids(self):
        self.ctl.start(self._settings([0, 7]))
        self.ctl.join(120)
        self.assertFalse(self.ctl.running)
        done = [p for e, p in self.events if e == "run_complete"][-1]
        self.assertEqual(done["status"], "complete", done)
        rows = self._rows()
        self.assertGreater(len(rows), 5)
        self.assertEqual({r["well_id"] for r in rows}, {"A1", "B2"})
        self.assertIn("stress_kPa", rows[0])
        self.assertNotIn("stress_mPa", rows[0])
        last = rows[-1]
        self.assertEqual(float(last["stress_kPa"]), stress_kpa(float(last["force_N"]), 25.52))
        settings_json = Path(self.ctl.last_csv).with_suffix(".settings.json")
        self.assertEqual(json.loads(settings_json.read_text())["wells_labels"], ["A1", "B2"])
        self.assertEqual((self.cnc.x, self.cnc.y, self.cnc.z), (0, 0, 0))

    def test_terminate_keeps_partial_rows_and_goes_home(self):
        self.ctl.start(self._settings([0, 1, 2]))
        deadline = time.time() + 60
        while time.time() < deadline and not any(e == "point" for e, _ in self.events):
            time.sleep(0.02)
        time.sleep(0.3)
        self.ctl.request_stop()
        self.ctl.join(60)
        done = [p for e, p in self.events if e == "run_complete"][-1]
        self.assertEqual(done["status"], "stopped")
        rows = self._rows()
        self.assertGreater(len(rows), 0)
        self.assertEqual(rows[0]["well_id"], "A1")
        self.assertEqual(len(rows), done["rows"])
        self.assertEqual(done["wells"]["A1"], "stopped")
        self.assertEqual(done["wells"]["C1"], "pending")
        self.assertEqual((self.cnc.x, self.cnc.y, self.cnc.z), (0, 0, 0))

    def test_inverted_sign_stops_instead_of_plunging(self):
        s = self._settings([0, 1])
        s.invert_force = True
        self.ctl.start(s)
        self.ctl.join(60)
        done = [p for e, p in self.events if e == "run_complete"][-1]
        self.assertEqual(done["status"], "error")
        self.assertIn("inverted", done["error"])
        self.assertEqual(done["wells"]["A1"], "skipped")
        # probe never went much past contact (simulated surface ~ -20.5 mm)
        zs = [p["z"] for e, p in self.events if e == "force" and "z" in p]
        self.assertGreater(min(zs), -23)
        self.assertEqual((self.cnc.x, self.cnc.y, self.cnc.z), (0, 0, 0))


if __name__ == "__main__":
    unittest.main()
