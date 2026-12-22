"""Turning a page with the gantry.

A suction cup on the head takes the right-hand page part-way along its width, lifts it, carries it in an arc
over the spine and lets it fall on the left. Two clamps on the bed hold the outer edges while writing.
Every number here is geometry to measure on the built machine.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .gcode import Machine, Program


@dataclass
class Notebook:
    spine_x: float = 204.0           # machine X of the fold (cad/machine.py puts the plate's middle here)
    page_width: float = 170.0
    top_y: float = 230.0             # machine Y of the page's top edge
    page_height: float = 205.0
    surface_z: float = 12.0          # Z at which the cup touches the right-hand page
    turn_bed_y: float = 127.0        # where the bed stops for a turn (head over the middle of the page's height)
    grab_from_spine: float = 100.0   # where along the page the cup takes hold
    cup_dx: float = 0.0              # cup centre against the pen tip
    cup_dy: float = -28.0
    cup_dz: float = 0.0              # cup lip against the pen tip, when the cup is swung down
    roller_dz: float = 1.0           # how far the head comes down to roll the page flat


def turn(notebook: Notebook, machine: Machine, forward: bool = True, lift_speed: float = 25.0, carry_speed: float = 60.0) -> Program:
    """G-code that turns one page. `forward` takes the right-hand page to the left; False brings one back."""
    side = 1.0 if forward else -1.0
    r = notebook.grab_from_spine
    spine = notebook.spine_x
    y = notebook.turn_bed_y - notebook.cup_dy
    z0 = notebook.surface_z - notebook.cup_dz
    near, far = ("RIGHT", "LEFT") if forward else ("LEFT", "RIGHT")

    def head_x(page_x: float) -> float:
        return page_x - notebook.cup_dx

    program = Program()
    out = program.lines
    peak = z0 + r * 0.85
    if peak + 10 > machine.z_max:
        raise ValueError(f"turn needs Z {peak + 10:.0f} mm, machine has {machine.z_max:.0f}")
    out += [
        f"; turn page {'forward' if forward else 'back'}",
        "G90", "PEN_UP",
        f"G1 Z{z0 + 25:.2f} F{lift_speed * 60:.0f}",
        f"G0 X{head_x(spine + side * r):.2f} Y{y:.2f} F9000",
        f"CLAMP_{near}_OPEN",
        "CUP_DOWN",
        "VACUUM_ON",
        f"G1 Z{z0 - 1.0:.2f} F600",              # press the cup on; its bellows take up the millimetre
        "G4 P500",
        # Bow the page: up a little and in towards the spine. A second sheet picked up with it peels off here.
        f"G1 Z{z0 + 15:.2f} F900",
        f"G1 X{head_x(spine + side * (r - 10)):.2f} F1200",
        "G4 P300",
        f"G1 X{head_x(spine + side * (r - 4)):.2f} F1200",
    ]
    # Over the spine in an arc. The page bends, so the arc is flatter than the page is long.
    start_angle = np.arccos((r - 4) / r)
    for angle in np.linspace(start_angle, np.radians(150), 14):
        x = spine + side * r * np.cos(angle)
        z = z0 + max(15.0, r * 0.85 * np.sin(angle))
        out.append(f"G1 X{head_x(x):.2f} Z{z:.2f} F{carry_speed * 60:.0f}")
    out += [
        f"CLAMP_{far}_OPEN",
        "VACUUM_OFF",                            # the valve vents and the page falls the rest of the way
        "G4 P600",
        "CUP_UP",
        # Roll it flat from the spine outwards.
        f"G1 Z{z0 + 20:.2f} F{lift_speed * 60:.0f}",
        f"G0 X{spine - side * 12:.2f} F6000",
        "ROLLER_DOWN",
        f"G1 Z{notebook.surface_z - notebook.roller_dz:.2f} F900",
        f"G1 X{spine - side * (notebook.page_width - 12):.2f} F3600",
        f"G1 Z{z0 + 20:.2f} F{lift_speed * 60:.0f}",
        "ROLLER_UP",
        f"CLAMP_{far}_CLOSE",
        f"CLAMP_{near}_CLOSE",
        "M400",
    ]
    program.seconds = 15.0
    return program


@dataclass
class TurnCheck:
    ok: bool
    reason: str
    action: str       # "continue", "turn_back", "turn_again" or "stop"


def check(written_coverage: float, blank_coverage: float, expected_written: float, attempts: int,
          blank_limit: float = 0.004, max_attempts: int = 2) -> TurnCheck:
    """Decides from a photo of the new spread whether exactly one page was turned.

    After a forward turn the left page must show what was just written, and the right page must be empty.
    `written_coverage` and `blank_coverage` are Inkwell's writing coverage of the two pages;
    `expected_written` is the coverage of the page that was just written, measured before the turn.
    """
    left_matches = written_coverage >= 0.5 * expected_written and written_coverage <= 2.0 * expected_written + blank_limit
    right_blank = blank_coverage <= blank_limit
    if left_matches and right_blank:
        return TurnCheck(True, "one page turned", "continue")
    if attempts >= max_attempts:
        return TurnCheck(False, "page turn failed twice", "stop")
    if not left_matches and written_coverage <= blank_limit:
        # The left page is empty: more than one sheet went over.
        return TurnCheck(False, "two pages turned", "turn_back")
    if not right_blank:
        # The right page still carries the writing: nothing turned.
        return TurnCheck(False, "no page turned", "turn_again")
    return TurnCheck(False, "the spread does not look as expected", "stop")
