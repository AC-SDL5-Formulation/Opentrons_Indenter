"""Indent / relaxation run loop.

The stress-strain loop follows main's move_to_locations.py step for step:
  home -> A1 -> blank -> for each well: coarse approach -> fine approach ->
  height = (z_value - 0.05 * r) + 22 -> indent until force stop or crack.
Every constant in that script is a RunSettings field, so the UI can change it.

Rows are written to the CSV as they are measured (flushed every point), so a
Terminate or a crash still leaves a usable partial CSV.
"""

from __future__ import annotations

import csv
import json
import os
import random
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from indenter.hardware.cnc import CNCMotionError, CNC_Machine
from indenter.hardware.force import ForceSensor
from indenter.paths import RESULTS_DIR
from indenter.plate import well_label
from indenter.run.settings import RunSettings
from indenter.run.stress import stress_kpa

EmitFn = Callable[[str, Dict[str, Any]], None]

CSV_FIELDS = [
    "experiment",
    "sample_label",
    "well_id",
    "well_index",
    "run_order",
    "point_index",
    "mode",
    "height",
    "distance_mm",
    "z",
    "force_N",
    "strain_percent",
    "stress_kPa",
    "contact_area_mm2",
    "blank_N",
    "time_s",
    "timestamp",
]


class StopRequested(Exception):
    """Terminate was pressed."""


class _CsvSink:
    """Append rows to disk immediately so partial runs are never lost."""

    def __init__(self, path: Path):
        self.path = path
        self._fh = open(path, "w", newline="")
        self._w = csv.DictWriter(self._fh, fieldnames=CSV_FIELDS, extrasaction="ignore")
        self._w.writeheader()
        self._fh.flush()
        self.rows = 0

    def write(self, row: Dict[str, Any]) -> None:
        self._w.writerow(row)
        self._fh.flush()
        self.rows += 1

    def sync(self) -> None:
        try:
            os.fsync(self._fh.fileno())
        except OSError:
            pass

    def close(self) -> None:
        if not self._fh.closed:
            self.sync()
            self._fh.close()


class IndentController:
    def __init__(self, cnc: CNC_Machine, force: ForceSensor, emit: Optional[EmitFn] = None):
        self.cnc = cnc
        self.force = force
        self._emit = emit or (lambda _event, _payload: None)
        self._abort = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.running = False
        self.stopping = False
        self.current_well: Optional[int] = None
        self.current_step = "Idle"
        self.results: List[Dict[str, Any]] = []
        self.last_csv = ""
        self.error = ""
        self.well_states: Dict[int, str] = {}
        self._sink: Optional[_CsvSink] = None
        self.cnc.should_abort = self._abort.is_set

    # ---------------- public ----------------
    def request_stop(self) -> None:
        self.stopping = True
        self._abort.set()

    def start(self, settings: RunSettings) -> None:
        if self.running:
            raise RuntimeError("A run is already in progress")
        self._abort.clear()
        self.stopping = False
        self.error = ""
        self.results = []
        self._open_csv(settings)
        self.running = True  # set before the thread starts so status is never stale
        self._thread = threading.Thread(
            target=self._run, args=(settings,), daemon=True, name="indent-run"
        )
        self._thread.start()

    def join(self, timeout: Optional[float] = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    # ---------------- helpers ----------------
    def _check_abort(self) -> None:
        if self._abort.is_set():
            raise StopRequested()

    def _emit_step(self, step: str, extra: Optional[dict] = None) -> None:
        self.current_step = step
        payload = {"step": step, "well": self.current_well}
        if self.current_well is not None:
            payload["well_id"] = well_label(self.current_well)
        if extra:
            payload.update(extra)
        self._emit("step", payload)

    def _log(self, message: str) -> None:
        print(f"[run] {message}", flush=True)
        self._emit("log", {"message": message})

    def _set_well(self, well: int, state: str) -> None:
        self.well_states[well] = state
        self._emit("well", {"index": well, "label": well_label(well), "state": state})

    def _read_force(self, settings: RunSettings) -> float:
        if self.cnc.z is not None:
            self.force.set_virtual_z(self.cnc.z)
        value = self.force.read_stable(settings.read_samples)
        if value < -abs(settings.wrong_sign_abort_n):
            # Pressing into a sample must read positive. A clearly negative
            # value means the sign is flipped, so contact would never be
            # detected and the probe would keep descending. Stop instead.
            raise CNCMotionError(
                f"Force read {value:.3f} N while pressing down. The force sign looks inverted, "
                "so contact can't be detected. Check the Force pill while pushing the probe up "
                "by hand (it should go positive), then switch 'Invert force sign' under Advanced "
                "if needed."
            )
        return value

    def _move_z(self, z: float, settings: RunSettings) -> bool:
        """Move Z; returns False (instead of raising) if z is below the mill's travel."""
        if z < self.cnc.Z_LOW_BOUND:
            self._log(
                f"Z {z:.2f} is below the mill limit ({self.cnc.Z_LOW_BOUND}); stopping this stage."
            )
            return False
        self.cnc.move_to_point(z=z, speed=settings.speed)
        self.force.set_virtual_z(z)
        if settings.step_dwell_s > 0 and not settings.virtual:
            # main paused >= 1 s per move (serial reopen + wake_up sleep)
            self._abort.wait(settings.step_dwell_s)
            self._check_abort()
        return True

    def _open_csv(self, settings: RunSettings) -> None:
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        name = settings.experiment_name.strip() or "indent"
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name)
        path = RESULTS_DIR / f"{stamp}_{safe}.csv"
        self._sink = _CsvSink(path)
        self.last_csv = str(path)
        meta = settings.to_dict()
        meta["wells_labels"] = [well_label(w) for w in settings.wells]
        meta["started_at"] = datetime.now().isoformat(timespec="seconds")
        path.with_suffix(".settings.json").write_text(json.dumps(meta, indent=2))

    def _record(self, row: Dict[str, Any]) -> None:
        self.results.append(row)
        if self._sink:
            self._sink.write(row)
        self._emit("point", row)

    def _safe_stop_motion(self) -> None:
        """Lift the probe and go home. Never aborts itself."""
        try:
            self._emit_step("Retract")
            self.cnc.retract_z(z_safe=self.cnc.Z_HIGH_BOUND, allow_abort=False)
        except Exception as exc:
            self._log(f"Retract failed: {exc}")
        try:
            self._emit_step("Home")
            self.cnc.home(allow_abort=False)
        except Exception as exc:
            self._log(f"Home failed: {exc}")

    # ---------------- run ----------------
    def _run(self, settings: RunSettings) -> None:
        self.cnc.VIRTUAL = settings.virtual
        self.force.VIRTUAL = settings.virtual
        self.cnc.should_abort = self._abort.is_set
        self.force.invert = bool(settings.invert_force)
        self.well_states = {int(w): "pending" for w in settings.wells}
        self._emit(
            "run_started",
            {
                "wells": list(self.well_states.keys()),
                "labels": [well_label(w) for w in self.well_states],
                "mode": settings.mode,
                "csv": Path(self.last_csv).name,
            },
        )
        status = "complete"
        try:
            if settings.home_at_start:
                self._emit_step("Home")
                self.cnc.home()
            self._check_abort()
            if settings.blank_at_a1:
                self._emit_step("Move to A1 for blank")
                self.cnc.move_to_location(settings.location_name, 0, safe=True, speed=settings.speed)
            self._check_abort()
            self._emit_step("Blank force")
            if self.cnc.z is not None:
                self.force.set_virtual_z(self.cnc.z)
            blank = self.force.zero(settings.blank_reads, settings.blank_average)
            self._emit("force", {"force_n": 0.0, "blank": blank})
            self._log(f"Blank = {blank:.4f} N")

            for order, well in enumerate(settings.wells, start=1):
                self._check_abort()
                self.current_well = well
                self._set_well(well, "active")
                try:
                    n = self._run_well(settings, well, order)
                    self._set_well(well, "done")
                    self._log(f"{well_label(well)}: {n} points")
                except CNCMotionError as exc:
                    self._set_well(well, "skipped")
                    self.error = str(exc)
                    self._log(f"{well_label(well)} skipped: {exc}")
                    raise
                finally:
                    if self._sink:
                        self._sink.sync()
                self._check_abort()
                self.cnc.retract_z(z_safe=self.cnc.Z_HIGH_BOUND)
        except (StopRequested, KeyboardInterrupt):
            status = "stopped"
            if self.current_well is not None and self.well_states.get(self.current_well) == "active":
                self._set_well(self.current_well, "stopped")
            self._log("Terminated. Partial CSV saved.")
        except Exception as exc:
            status = "error"
            self.error = str(exc)
            self._log(f"Run error: {exc}")
        finally:
            self.current_well = None
            try:
                if status == "complete":
                    if settings.home_at_end:
                        self._emit_step("Home")
                        self.cnc.home(allow_abort=False)
                    else:
                        self.cnc.retract_z(z_safe=self.cnc.Z_HIGH_BOUND, allow_abort=False)
                else:
                    self._safe_stop_motion()
            except Exception as exc:
                self._log(f"Final move failed: {exc}")
            if self._sink:
                self._sink.close()
            self._emit_step("Idle")
            self.running = False
            self.stopping = False
            self._abort.clear()
            self._emit(
                "run_complete",
                {
                    "status": status,
                    "csv": self.last_csv,
                    "csv_name": Path(self.last_csv).name if self.last_csv else "",
                    "rows": len(self.results),
                    "error": self.error,
                    "wells": {well_label(k): v for k, v in self.well_states.items()},
                },
            )

    def _base_row(self, settings: RunSettings, well: int, order: int) -> Dict[str, Any]:
        label = well_label(well)
        name = settings.experiment_name.strip()
        return {
            "experiment": name,
            "sample_label": f"{name} {label}".strip(),
            "well_id": label,
            "well_index": well,
            "run_order": order,
            "contact_area_mm2": settings.contact_area_mm2,
            "blank_N": round(self.force.blank, 4),
        }

    def _run_well(self, settings: RunSettings, well: int, order: int) -> int:
        label = well_label(well)
        if settings.virtual:
            # Simulated sample surface a few mm below the expected height.
            self.force._contact_z = -(settings.expected_height + 2.5 + random.uniform(-0.8, 0.8))
        self._emit_step(f"Moving to {label}")
        self.cnc.move_to_location(settings.location_name, well, safe=True, speed=settings.speed)
        self._emit("position", self.cnc.position())

        # ---- coarse approach (main: z = -18 - 0.5k, contact > 0.07 N, back off 0.6) ----
        z_value = -settings.expected_height
        if settings.coarse_approach:
            self._emit_step(f"{label}: coarse approach")
            found = False
            z = z_value
            for k in range(settings.coarse_max_steps):
                self._check_abort()
                z = -settings.expected_height - (settings.coarse_step * k)
                if not self._move_z(z, settings):
                    break
                force_n = self._read_force(settings)
                self._emit("force", {"force_n": force_n, "z": z, "well": well, "stage": "coarse"})
                if force_n > settings.coarse_force:
                    z_value = z + settings.coarse_backoff
                    found = True
                    break
            if not found:
                z_value = max(z, self.cnc.Z_LOW_BOUND)
                self._log(f"{label}: no contact in coarse approach; continuing from Z {z_value:.2f}")
            self._move_z(z_value, settings)

        # ---- fine approach (main: 0.1 steps, contact > 0.05 N, back off 0.15) ----
        r = 0
        if settings.fine_approach:
            self._emit_step(f"{label}: fine approach")
            found = False
            for r in range(settings.fine_max_steps):
                self._check_abort()
                z = z_value - (settings.fine_step * r)
                if not self._move_z(z, settings):
                    break
                force_n = self._read_force(settings)
                self._emit("force", {"force_n": force_n, "z": z, "well": well, "stage": "fine"})
                if force_n > settings.fine_force:
                    z_value = z + settings.fine_backoff
                    found = True
                    break
            if not found:
                # main leaves z_value unchanged when the fine loop finds nothing
                self._log(f"{label}: no contact in fine approach")

        # ---- height, exactly main's formula ----
        height = (z_value - (settings.height_step * r)) + settings.height_offset
        if height <= 0:
            self._log(f"{label}: height formula gave {height:.3f} mm; strain set to 0")

        if settings.mode == "relaxation":
            return self._relaxation(settings, well, order, z_value, height)
        if settings.do_indent:
            return self._indent(settings, well, order, z_value, height)
        return 0

    def _indent(self, settings: RunSettings, well: int, order: int, z_value: float, height: float) -> int:
        label = well_label(well)
        self._emit_step(f"{label}: indent")
        base = self._base_row(settings, well, order)
        force_hist: List[float] = []
        t0 = time.time()
        for r in range(settings.indent_max_steps):
            self._check_abort()
            z = z_value - (settings.indent_step * r)
            if not self._move_z(z, settings):
                break
            force_n = round(self._read_force(settings), 4)
            distance = round(settings.indent_step * r, 4)
            strain = round((distance / height) * 100, 4) if height > 0 else 0.0
            force_hist.append(force_n)
            self._record(
                {
                    **base,
                    "point_index": r + 1,
                    "mode": "stress_strain",
                    "height": height,
                    "distance_mm": distance,
                    "z": round(z, 4),
                    "force_N": force_n,
                    "strain_percent": strain,
                    "stress_kPa": stress_kpa(force_n, settings.contact_area_mm2),
                    "time_s": round(time.time() - t0, 3),
                    "timestamp": datetime.now().isoformat(timespec="milliseconds"),
                }
            )
            self._emit("force", {"force_n": force_n, "z": z, "well": well, "stage": "indent"})
            if force_n > settings.force_stop_n:
                break
            if (
                settings.stop_on_crack
                and len(force_hist) > settings.crack_min_points
                and force_hist[-1] < settings.crack_drop_frac * force_hist[-2]
                and force_hist[-1] > settings.crack_min_force_n
            ):
                self._log(f"{label}: crack detected at {distance} mm")
                break
        return len(force_hist)

    def _relaxation(self, settings: RunSettings, well: int, order: int, z_value: float, height: float) -> int:
        label = well_label(well)
        self._emit_step(f"{label}: hold (relaxation)")
        base = self._base_row(settings, well, order)
        compression = height * settings.relaxation_hold_frac
        hold_z = z_value - compression
        if not self._move_z(hold_z, settings):
            return 0
        start = time.time()
        n = 0
        for r in range(settings.relaxation_samples):
            self._check_abort()
            force_n = round(self._read_force(settings), 4)
            self._record(
                {
                    **base,
                    "point_index": r + 1,
                    "mode": "relaxation",
                    "height": height,
                    "distance_mm": round(compression, 4),
                    "z": round(hold_z, 4),
                    "force_N": force_n,
                    "strain_percent": round(settings.relaxation_hold_frac * 100, 4),
                    "stress_kPa": stress_kpa(force_n, settings.contact_area_mm2),
                    "time_s": round(time.time() - start, 3),
                    "timestamp": datetime.now().isoformat(timespec="milliseconds"),
                }
            )
            n += 1
            self._emit("force", {"force_n": force_n, "z": hold_z, "well": well, "stage": "relaxation"})
            if force_n > settings.force_stop_n:
                break
            time.sleep(0.2)
        return n
