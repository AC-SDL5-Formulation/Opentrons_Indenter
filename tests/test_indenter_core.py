import queue
import time
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from indenter.hardware.cnc import CNC_Machine
from indenter.hardware.force import ForceSensor, _ensure_event_loop
from indenter.ot.protocol_gen import generate_protocol
from indenter.run.settings import RunSettings
from indenter.run.stress import stress_mpa


class StressFormulaTests(unittest.TestCase):
    def test_one_newton_per_square_mm_is_one_mpa(self):
        self.assertEqual(stress_mpa(25.52, 25.52), 1.0)

    def test_zero_area_is_safe(self):
        self.assertEqual(stress_mpa(1.0, 0), 0.0)


class SettingsTests(unittest.TestCase):
    def test_from_dict_filters_unknown_keys(self):
        s = RunSettings.from_dict({"mode": "relaxation", "wells": [2, 8], "nope": 1})
        self.assertEqual(s.mode, "relaxation")
        self.assertEqual(s.wells, [2, 8])
        self.assertEqual(s.contact_area_mm2, 25.52)


class ProtocolTests(unittest.TestCase):
    def test_generated_protocol_compiles(self):
        src = generate_protocol(
            {
                "dispense_DMAm": True,
                "pipette_mix": True,
                "uv_stand_move": False,
            }
        )
        compile(src, "indenter_prep_protocol.py", "exec")
        self.assertIn("dispense_reagent(DMAm_replicates", src)
        self.assertIn("UV-stand pickup/dropoff skipped", src)
        self.assertNotIn("usbmodem", src)


class _FakeForceChannel:
    def __init__(self):
        self.values = []
        self.sensor_description = "Force"

    def clear(self):
        self.values.clear()


class _FakeGoDirect:
    """Minimal godirect device: read() appends one queued sample."""

    def __init__(self, samples):
        self._responses = queue.Queue()
        self._channel = _FakeForceChannel()
        self.read_calls = 0
        for sample in samples:
            self._responses.put(sample)

    def read(self, timeout=50):
        self.read_calls += 1
        try:
            sample = self._responses.get_nowait()
        except queue.Empty:
            return False
        self._channel.values.append(sample)
        return True

    def get_enabled_sensors(self):
        return [self._channel]


class ForceScanTests(unittest.TestCase):
    def test_virtual_scan_lists_a_device(self):
        force = ForceSensor(virtual=True)
        devices = force.scan_ble()
        self.assertEqual(devices[0]["name"], "GDX-FOR VIRTUAL")

    def test_event_loop_can_be_created_on_a_worker_thread(self):
        import asyncio
        import threading

        seen = []

        def worker():
            try:
                asyncio.get_event_loop()
            except RuntimeError:
                seen.append("missing")
            _ensure_event_loop()
            asyncio.get_event_loop()
            seen.append("ok")

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()
        self.assertIn("ok", seen)


class ForceLatestTests(unittest.TestCase):
    def test_read_latest_keeps_newest_sample(self):
        force = ForceSensor(virtual=False)
        device = _FakeGoDirect([0.1, 0.2, 0.9])
        force._device = device
        force.last_force_n = 0.0

        latest = force.read_latest()

        self.assertEqual(latest, 0.9)  # same sign as main (no negation)
        self.assertEqual(force.last_force_n, 0.9)
        self.assertTrue(device._responses.empty())
        self.assertEqual(device.read_calls, 3)
        self.assertEqual(device._channel.values, [])

    def test_read_latest_does_not_block_on_empty_queue(self):
        force = ForceSensor(virtual=False)
        device = _FakeGoDirect([])
        force._device = device
        force.last_force_n = -0.4

        def slow_read(timeout=50):
            device.read_calls += 1
            time.sleep(1)
            return False

        device.read = slow_read
        started = time.monotonic()
        latest = force.read_latest()
        elapsed = time.monotonic() - started

        self.assertEqual(latest, -0.4)
        self.assertEqual(force.last_force_n, -0.4)
        self.assertEqual(device.read_calls, 0)
        self.assertLess(elapsed, 0.2)


class LayoutTests(unittest.TestCase):
    def test_main_rack_grid(self):
        cnc = CNC_Machine(virtual=True)
        layout = cnc.layout("main_rack_A")
        self.assertEqual(layout["num_x"], 6)
        self.assertEqual(layout["num_y"], 8)
        self.assertEqual(len(layout["wells"]), 48)
        x, y, z = cnc.get_location_position("main_rack_A", 7)
        self.assertAlmostEqual(x, 77.5 + 13.08)
        self.assertAlmostEqual(y, 72 + 13.08)


if __name__ == "__main__":
    unittest.main()
