"""Run settings. Defaults are copied from main's move_to_locations.py.

Every field is editable in the UI (Run tab -> Advanced). Changing nothing
reproduces main's script exactly.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List


@dataclass
class RunSettings:
    experiment_name: str = ""
    mode: str = "stress_strain"  # stress_strain | relaxation
    wells: List[int] = field(default_factory=lambda: [0])
    location_name: str = "main_rack_A"

    # --- sample + probe (main: expected_height = 18, area 25520 -> 25.52 mm^2) ---
    expected_height: float = 18.0
    contact_area_mm2: float = 25.52
    height_offset: float = 22.0  # main: height = (z_value - 0.05 * r) + 22
    height_step: float = 0.05  # the 0.05 in that height formula

    # --- stopping (main: maximum_force = 5, crack if len > maximum_force and drop to 65 %) ---
    force_stop_n: float = 5.0
    stop_on_crack: bool = True
    crack_drop_frac: float = 0.65
    crack_min_points: int = 5  # main uses len(force_newtons) > maximum_force (= 5)
    crack_min_force_n: float = 0.1

    # --- blank (main: 16 reads at A1, keep the last one) ---
    home_at_start: bool = True
    blank_at_a1: bool = True
    blank_reads: int = 16
    blank_average: bool = False  # False = main (last reading); True = mean of reads
    read_samples: int = 8  # main: 8 reads per step, keep the 8th

    # --- force sign + pacing ---
    invert_force: bool = False  # off = main (compression reads positive)
    wrong_sign_abort_n: float = 0.2  # stop if force goes this negative while pressing
    # main reopened the serial port and slept 1 s (wake_up) before EVERY move,
    # so each step paused >= 1 s. Hydrogels are viscoelastic, so this pause is
    # part of the method: keep 1.0 to reproduce main / thesis data.
    step_dwell_s: float = 1.0

    # --- approach + indent (main values) ---
    coarse_approach: bool = True
    coarse_step: float = 0.5
    coarse_force: float = 0.07
    coarse_backoff: float = 0.6
    coarse_max_steps: int = 50
    fine_approach: bool = True
    fine_step: float = 0.1
    fine_force: float = 0.05
    fine_backoff: float = 0.15
    fine_max_steps: int = 100
    do_indent: bool = True
    indent_step: float = 0.05
    indent_max_steps: int = 1000

    # --- relaxation (ian branch extra; not in main) ---
    relaxation_hold_frac: float = 0.05
    relaxation_samples: int = 30

    home_at_end: bool = True
    virtual: bool = False
    speed: int = 3000

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None) -> "RunSettings":
        if not data:
            return cls()
        defaults = cls()
        known = {f.name for f in cls.__dataclass_fields__.values()}
        kwargs = {}
        for key, value in data.items():
            if key not in known or value is None or value == "":
                continue
            default = getattr(defaults, key)
            try:
                if isinstance(default, bool):
                    value = value if isinstance(value, bool) else str(value).lower() in ("1", "true", "on", "yes")
                elif isinstance(default, int) and not isinstance(default, bool):
                    value = int(float(value))
                elif isinstance(default, float):
                    value = float(value)
            except (TypeError, ValueError):
                continue
            kwargs[key] = value
        settings = cls(**kwargs)
        if settings.mode not in ("stress_strain", "relaxation"):
            settings.mode = "stress_strain"
        settings.wells = [int(w) for w in (settings.wells or [0])]
        if not settings.wells:
            settings.wells = [0]
        settings.contact_area_mm2 = max(0.001, float(settings.contact_area_mm2))
        settings.read_samples = max(1, settings.read_samples)
        settings.blank_reads = max(1, settings.blank_reads)
        return settings
