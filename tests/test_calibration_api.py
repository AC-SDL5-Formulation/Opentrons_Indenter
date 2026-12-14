"""Calibration flow through the Flask API against a fake GRBL board."""

import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from indenter.hardware.state import MachineState  # noqa: E402


class FakeGrbl:
    """Understands G0/G1 (G90/G91), G92 and '?' well enough for the driver."""

    def __init__(self):
        self.pos = [0.0, 0.0, 0.0]  # work coordinates
        self.relative = False
        self.replies = []
        self.is_open = True
        self.log = []
        self.alarm = False

    def write(self, data):
        if data == b"\x18":  # soft reset: position lost, alarm stays latched
            self.log.append("^X")
            self.pos = [0.0, 0.0, 0.0]
            self.replies = []
            return
        for line in data.decode().splitlines():
            line = line.strip()
            if not line:
                continue
            self.log.append(line)
            if line == "?":
                x, y, z = self.pos
                st = "Alarm" if self.alarm else "Idle"
                self.replies.append(f"<{st}|WPos:{x:.3f},{y:.3f},{z:.3f}|FS:0,0>")
                continue
            if line == "$X":
                self.alarm = False
                self.replies.append("[MSG:Caution: Unlocked]")
                self.replies.append("ok")
                continue
            if self.alarm:
                self.replies.append("error:9")
                continue
            if line.startswith("G91"):
                self.relative = True
            elif line.startswith("G90"):
                self.relative = False
            elif line.startswith(("G0", "G1", "G92")):
                for axis, val in re.findall(r"([XYZ])(-?[\d.]+)", line):
                    i = "XYZ".index(axis)
                    v = float(val)
                    if line.startswith("G92") or not self.relative:
                        self.pos[i] = v
                    else:
                        self.pos[i] += v
            self.replies.append("ok")

    def readline(self):
        return (self.replies.pop(0) if self.replies else "ok").encode() + b"\n"

    def reset_input_buffer(self):
        self.replies = []

    def close(self):
        self.is_open = False


class CalibrationApiTests(unittest.TestCase):
    def setUp(self):
        import web_ui.server as server

        self.server = server
        self.tmp = Path(tempfile.mkdtemp())
        server.machine_state = MachineState(self.tmp / "machine_state.json")
        server.cnc.state = server.machine_state
        server._virtual = False
        server.cnc.VIRTUAL = False
        self.grbl = FakeGrbl()
        server.cnc._ser = self.grbl
        server.cnc.connected = True
        server.cnc.x = server.cnc.y = server.cnc.z = 0.0
        server.force.connected = True
        self.c = server.app.test_client()

    def post(self, path, body=None):
        return self.c.post(path, json=body or {})

    def test_full_calibration_unlocks_and_persists(self):
        st = self.c.get("/api/status").get_json()
        self.assertTrue(st["lock_reason"])
        self.assertEqual(self.post("/api/run/start", {"wells": [0]}).status_code, 423)

        self.assertEqual(self.post("/api/calibrate/set_origin").status_code, 200)
        self.assertIn("G92 X0 Y0 Z0", self.grbl.log)

        r = self.post("/api/calibrate/goto_well", {"index": 0, "z": -5})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(self.grbl.pos, [77.5, 72.0, -5.0])

        # nudge +0.5 X, -0.2 Y and save
        self.post("/api/cnc/jog", {"dx": 0.5})
        self.post("/api/cnc/jog", {"dy": -0.2})
        r = self.post("/api/calibrate/save_a1", {"location": "main_rack_A"})
        self.assertEqual(r.status_code, 200, r.get_json())
        d = r.get_json()
        self.assertEqual(d["lock_reason"], "")
        self.assertEqual(d["layout"]["a1"]["x"], 78.0)
        self.assertEqual(d["layout"]["a1"]["y"], 71.8)
        self.assertEqual(self.grbl.pos[2], 0.0)  # retracted after save

        # B2 = A1 + 13.08 in X and Y
        self.post("/api/calibrate/goto_well", {"index": 7, "z": 0})
        self.assertAlmostEqual(self.grbl.pos[0], 91.08)
        self.assertAlmostEqual(self.grbl.pos[1], 84.88)

        # "restart": new state object from disk, new GRBL at 0,0,0 -> G92 restores
        saved = MachineState(self.tmp / "machine_state.json")
        self.assertEqual(saved.lock_reason(), "")
        self.assertAlmostEqual(saved.position["x"], 91.08)
        self.server.cnc.state = saved
        fresh = FakeGrbl()
        self.server.cnc._ser = fresh
        self.server.cnc.restore_position()
        self.assertEqual(fresh.pos, [91.08, 84.88, 0.0])

    def test_confirm_requires_being_at_a1(self):
        self.post("/api/calibrate/set_origin")
        r = self.post("/api/calibrate/confirm_a1")
        self.assertEqual(r.status_code, 400)
        self.post("/api/calibrate/goto_well", {"index": 0, "z": 0})
        r = self.post("/api/calibrate/confirm_a1")
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["lock_reason"], "")

    def test_disconnect_parks_at_home(self):
        self.post("/api/calibrate/set_origin")
        self.post("/api/calibrate/goto_well", {"index": 3, "z": 0})
        r = self.post("/api/cnc/disconnect")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.grbl.pos, [0.0, 0.0, 0.0])
        self.assertEqual(self.server.machine_state.position, {"x": 0.0, "y": 0.0, "z": 0.0})

    def test_recover_after_crash_alarm(self):
        # calibrated and unlocked
        self.post("/api/calibrate/set_origin")
        self.post("/api/calibrate/goto_well", {"index": 0, "z": 0})
        self.post("/api/calibrate/confirm_a1")
        self.assertEqual(self.c.get("/api/status").get_json()["lock_reason"], "")

        # probe hits the plate, GRBL alarms mid-move
        self.grbl.alarm = True
        r = self.post("/api/calibrate/goto_well", {"index": 1, "z": -5})
        self.assertEqual(r.status_code, 400)
        st = self.c.get("/api/status").get_json()
        self.assertIn("no longer trusted", st["lock_reason"])  # locked immediately, no restart needed
        self.assertEqual(self.post("/api/run/start", {"wells": [0]}).status_code, 423)

        # set origin is refused while alarmed instead of silently 'succeeding'
        r = self.post("/api/calibrate/set_origin")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Clear alarm", r.get_json()["error"])

        # clear alarm -> re-zero -> confirm A1 -> unlocked
        r = self.post("/api/cnc/clear_alarm")
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertIn("^X", self.grbl.log)
        self.assertIn("$X", self.grbl.log)
        self.assertTrue(r.get_json()["lock_reason"])
        self.assertEqual(self.post("/api/calibrate/set_origin").status_code, 200)
        self.post("/api/calibrate/goto_well", {"index": 0, "z": 0})
        r = self.post("/api/calibrate/confirm_a1")
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["lock_reason"], "")


if __name__ == "__main__":
    unittest.main()
