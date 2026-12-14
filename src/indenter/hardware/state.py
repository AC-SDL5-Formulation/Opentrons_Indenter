"""Persistent CNC position + calibration (no limit switches on the 3018).

GRBL forgets where it is at every power-on / serial reset and reports 0,0,0.
We remember the last confirmed position in machine_state.json and push it back
to GRBL with G92 on connect.

The file is written twice per move:
  before: moving=True, target=<where we are going>
  after:  moving=False, position=<where we ended up>
If the app dies or power drops between the two, the file stays "dirty". Runs
are then locked until the user re-zeroes the origin and confirms A1.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class MachineState:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self.data: Dict[str, Any] = self._load()

    # ---------- file io ----------
    def _default(self) -> Dict[str, Any]:
        return {
            "position": None,  # {"x":..,"y":..,"z":..}
            "moving": False,
            "target": None,
            "dirty": False,
            "origin_set_at": None,
            "calibration": {},  # location_name -> {x_origin, y_origin, calibrated_at}
            "calibrated": False,  # A1 confirmed since the last origin reset / dirty stop
            "updated_at": None,
        }

    def _load(self) -> Dict[str, Any]:
        data = self._default()
        try:
            if self.path.exists():
                data.update(json.loads(self.path.read_text()) or {})
        except Exception as exc:  # corrupt file -> treat as unknown position
            print(f"[state] could not read {self.path}: {exc}", flush=True)
            data["dirty"] = True
            data["calibrated"] = False
        # A move that never reported back means we do not know where the head is.
        if data.get("moving"):
            data["dirty"] = True
            data["calibrated"] = False
        return data

    def _save(self) -> None:
        self.data["updated_at"] = _now()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2))
        os.replace(tmp, self.path)  # atomic: never leaves a half-written file

    # ---------- motion bookkeeping ----------
    def begin_move(self, target: Dict[str, Optional[float]]) -> None:
        with self._lock:
            self.data["moving"] = True
            self.data["target"] = target
            self._save()

    def end_move(self, x: float, y: float, z: float) -> None:
        with self._lock:
            self.data["moving"] = False
            self.data["target"] = None
            self.data["position"] = {"x": x, "y": y, "z": z}
            self._save()

    def mark_dirty(self, reason: str = "") -> None:
        """A move failed (alarm, hold, timeout): position is no longer trusted."""
        with self._lock:
            self.data.update(dirty=True, calibrated=False, last_error=reason)
            self._save()

    # ---------- calibration ----------
    def set_origin(self) -> None:
        """User confirmed the head is at the physical origin (0,0,0)."""
        with self._lock:
            self.data.update(
                position={"x": 0.0, "y": 0.0, "z": 0.0},
                moving=False,
                target=None,
                dirty=False,
                last_error="",
                calibrated=False,  # A1 still needs confirming in this frame
                origin_set_at=_now(),
            )
            self._save()

    def save_a1(self, location: str, x: float, y: float) -> None:
        with self._lock:
            self.data.setdefault("calibration", {})[location] = {
                "x_origin": round(float(x), 3),
                "y_origin": round(float(y), 3),
                "calibrated_at": _now(),
            }
            self.data["calibrated"] = True
            self.data["dirty"] = False
            self._save()

    def confirm_a1(self) -> None:
        with self._lock:
            self.data["calibrated"] = True
            self.data["dirty"] = False
            self._save()

    # ---------- queries ----------
    @property
    def position(self) -> Optional[Dict[str, float]]:
        return self.data.get("position")

    @property
    def dirty(self) -> bool:
        return bool(self.data.get("dirty"))

    def calibration_for(self, location: str) -> Optional[Dict[str, Any]]:
        return (self.data.get("calibration") or {}).get(location)

    def lock_reason(self) -> str:
        """Empty string means runs are allowed."""
        if self.dirty:
            why = self.data.get("last_error") or "crash or power loss"
            return (
                f"Position no longer trusted ({why}). If the CNC pill shows an alarm, click "
                "Clear alarm. Then jog to your origin (turn on Ignore soft limits if needed), "
                "click Set origin here, and confirm A1."
            )
        if self.position is None:
            return "Position unknown. Jog to your origin, click Set origin here, then confirm A1."
        if not self.data.get("calibrated"):
            return "Confirm or save A1 on the Calibrate tab before running."
        return ""

    def summary(self) -> Dict[str, Any]:
        return {
            "position": self.position,
            "dirty": self.dirty,
            "calibrated": bool(self.data.get("calibrated")),
            "origin_set_at": self.data.get("origin_set_at"),
            "calibration": self.data.get("calibration") or {},
            "lock_reason": self.lock_reason(),
            "last_error": self.data.get("last_error") or "",
            "updated_at": self.data.get("updated_at"),
        }
