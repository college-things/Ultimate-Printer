"""Everything the machine has learned about one pen on one paper, and about its own geometry.

Kept as a JSON file per pen and paper, with a history of every change so any of them can be undone.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path


@dataclass
class Profile:
    name: str = "default"

    # The pen
    tip_mm: float = 0.42              # width of the line this pen leaves
    press_mm: float = 0.60            # how far below first contact the head goes: about 1 N on the printed leaves
    press_swing_mm: float = 0.10      # how much heavier wide lines are pressed than thin ones
    land_lead_mm: float = 0.6         # the pen starts down this far before a stroke, already moving
    lift_tail_mm: float = 0.5         # and is told to lift this far before its end
    follow_mm: float = 0.8            # path flown on past the end while the pen rises
    prime_after_s: float = 40.0       # scribble on the scrap strip after this long without ink

    # The hand's pace
    draw_speed: float = 45.0          # mm/s on straights
    corner_gain: float = 16.0         # speed = gain * radius^(1/3): the two-thirds power law of human movement
    min_speed: float = 5.0
    land_speed: float = 14.0
    accel: float = 2500.0             # mm/s^2 while writing
    travel_speed: float = 160.0
    word_pause_s: float = 0.16        # median pause between words
    line_pause_s: float = 0.45        # and at the end of a line
    pause_spread: float = 0.45        # log-normal spread of both

    # The machine's own corrections, found by the camera
    offset_x: float = 0.0             # pen tip against where the calibration thinks it is, mm
    offset_y: float = 0.0
    backlash_x: float = 0.0
    backlash_y: float = 0.0

    history: list = field(default_factory=list)

    @classmethod
    def load(cls, path: str | Path) -> "Profile":
        path = Path(path)
        if not path.exists():
            return cls(name=path.stem)
        data = json.loads(path.read_text())
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})

    def save(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False))

    def change(self, reason: str, **values: float) -> dict:
        """Applies new values and records what they replaced. Returns the record."""
        record = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "reason": reason, "before": {}, "after": {}}
        for key, value in values.items():
            if not hasattr(self, key) or key in ("history", "name"):
                raise KeyError(key)
            record["before"][key] = getattr(self, key)
            record["after"][key] = value
            setattr(self, key, value)
        self.history.append(record)
        return record

    def undo(self) -> dict | None:
        """Puts back what the last change replaced."""
        if not self.history:
            return None
        record = self.history.pop()
        for key, value in record["before"].items():
            setattr(self, key, value)
        return record


# How far each setting may move, whatever a feedback loop asks for.
LIMITS = {
    "press_mm": (0.10, 1.20),
    "press_swing_mm": (0.0, 0.30),
    "land_lead_mm": (0.0, 2.0),
    "lift_tail_mm": (0.0, 2.0),
    "follow_mm": (0.2, 2.0),
    "draw_speed": (15.0, 90.0),
    "corner_gain": (6.0, 40.0),
    "land_speed": (4.0, 40.0),
    "word_pause_s": (0.02, 0.8),
    "prime_after_s": (5.0, 300.0),
    "offset_x": (-5.0, 5.0),
    "offset_y": (-5.0, 5.0),
    "backlash_x": (0.0, 0.6),
    "backlash_y": (0.0, 0.6),
}


def clamp(key: str, value: float) -> float:
    low, high = LIMITS.get(key, (-float("inf"), float("inf")))
    return max(low, min(high, value))
