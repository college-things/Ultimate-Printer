"""Motion to G-code for Klipper.

The pen is lifted by a servo (PEN_UP / PEN_DOWN macros). Z holds the head at writing height and sets
how hard the spring presses. Klipper runs servo changes in step with motion, so a PEN_DOWN between two
moves takes effect exactly at their joint, with the head already moving.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

import numpy as np

from .kinematics import Motion
from .profile import Profile


class Placer(Protocol):
    def machine(self, page_mm: np.ndarray) -> np.ndarray: ...


@dataclass
class Machine:
    """Limits and heights of the built machine. Measure, then edit."""
    x_max: float = 408.0             # cad/machine.py: X travel on 550 mm rods
    y_max: float = 270.0
    z_max: float = 280.0
    z_contact: float = 12.0          # Z at which the pen tip first touches the paper (set by probing each page)
    z_clear: float = 4.0             # raised this far above contact for long travels over clamps and the spine
    z_speed: float = 10.0            # mm/s the screws manage


@dataclass
class Program:
    lines: list[str] = field(default_factory=list)
    seconds: float = 0.0
    ink_mm: float = 0.0
    bounds: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)

    def text(self) -> str:
        return "\n".join(self.lines) + "\n"


class OutOfReach(ValueError):
    pass


class _Slack:
    """Slack in a belt shows when an axis turns round. Each axis is nudged the way it is travelling."""

    def __init__(self, amount: tuple[float, float]):
        self.amount = np.array(amount, dtype=float)
        self.direction = np.zeros(2)
        self.last: np.ndarray | None = None

    def apply(self, points: np.ndarray) -> np.ndarray:
        if not self.amount.any():
            return points
        out = points.copy()
        for i in range(len(points)):
            if self.last is not None:
                step = points[i] - self.last
                moving = np.abs(step) > 1e-4
                self.direction[moving] = np.sign(step[moving])
            out[i] = points[i] + self.direction * self.amount / 2
            self.last = points[i]
        return out


def write_page(motion: Motion, placer: Placer, profile: Profile, machine: Machine, title: str = "page",
               prime: bool = True, max_z_slope: float = 0.03) -> Program:
    """G-code for one page. Raises OutOfReach if any of it lies outside the machine's travel."""
    program = Program()
    out = program.lines
    out += [f"; {title}", f"; pen profile: {profile.name}", "G90", "PEN_UP", f"G1 Z{machine.z_contact + machine.z_clear:.2f} F{machine.z_speed * 60:.0f}"]
    if prime:
        out.append("PRIME")
    z_now = machine.z_contact - profile.press_mm
    out.append(f"G1 Z{z_now:.2f} F{machine.z_speed * 60:.0f}")

    slack = _Slack((profile.backlash_x, profile.backlash_y))
    low, high = np.array([np.inf, np.inf]), np.array([-np.inf, -np.inf])
    for p in motion.passes:
        xy = placer.machine(p.points)
        low, high = np.minimum(low, xy.min(axis=0)), np.maximum(high, xy.max(axis=0))
        xy = slack.apply(xy)
        # The screws are slow, so pressure may only change gently along the path.
        steps = np.linalg.norm(np.diff(xy, axis=0), axis=1)
        z = machine.z_contact - p.press
        z_path = np.empty_like(z)
        z_path[0] = z_now + np.clip(z[0] - z_now, -0.15, 0.15)
        for i in range(1, len(z)):
            limit = max_z_slope * steps[i - 1]
            z_path[i] = z_path[i - 1] + np.clip(z[i] - z_path[i - 1], -limit, limit)

        if p.pause_before > 0.02:
            out.append(f"G4 P{p.pause_before * 1000:.0f}")
        out.append(f"G0 X{xy[0, 0]:.3f} Y{xy[0, 1]:.3f} Z{z_path[0]:.2f} F{profile.travel_speed * 60:.0f}")
        z_sent = round(float(z_path[0]), 2)
        for i in range(1, len(xy)):
            if i == max(1, p.down_at):
                out.append("PEN_DOWN")
            if i == p.up_at:
                out.append("PEN_UP")
            line = f"G1 X{xy[i, 0]:.3f} Y{xy[i, 1]:.3f}"
            z_round = round(float(z_path[i]), 2)
            if z_round != z_sent:
                line += f" Z{z_round:.2f}"
                z_sent = z_round
            out.append(line + f" F{max(p.speed[i], 1.0) * 60:.0f}")
        z_now = float(z_path[-1])

    if len(motion.passes):
        if low[0] < 0 or low[1] < 0 or high[0] > machine.x_max or high[1] > machine.y_max:
            raise OutOfReach(f"page needs X {low[0]:.1f}..{high[0]:.1f}, Y {low[1]:.1f}..{high[1]:.1f}; "
                             f"machine has X 0..{machine.x_max}, Y 0..{machine.y_max}")
        program.bounds = (float(low[0]), float(low[1]), float(high[0]), float(high[1]))
    out += ["PEN_UP", f"G1 Z{machine.z_contact + machine.z_clear:.2f} F{machine.z_speed * 60:.0f}", "M400"]
    program.seconds = motion.duration(profile)
    program.ink_mm = motion.ink_length()
    return program


def calibration_page(dots: np.ndarray, machine: Machine, profile: Profile, dot_mm: float = 1.6, key: np.ndarray | None = None) -> Program:
    """Plots filled dots at known machine positions, for the camera to find. `key` is the extra dot that
    marks the first corner."""
    if key is not None:
        dots = np.vstack([dots, key])
    program = Program()
    out = program.lines
    out += ["; calibration dots", "G90", "PEN_UP", f"G1 Z{machine.z_contact - profile.press_mm:.2f} F{machine.z_speed * 60:.0f}"]
    for x, y in dots:
        out.append(f"G0 X{x + dot_mm / 2:.3f} Y{y:.3f} F{profile.travel_speed * 60:.0f}")
        out.append("PEN_DOWN")
        out.append("G4 P120")
        # A small spiral fills the dot.
        turns, n = 3, 48
        for i in range(1, n + 1):
            angle = 2 * np.pi * turns * i / n
            r = dot_mm / 2 * (1 - i / n)
            out.append(f"G1 X{x + r * np.cos(angle):.3f} Y{y + r * np.sin(angle):.3f} F600")
        out.append("PEN_UP")
        out.append("G4 P120")
    out += [f"G1 Z{machine.z_contact + machine.z_clear:.2f} F{machine.z_speed * 60:.0f}", "M400"]
    return program


def parse(text: str) -> list[dict]:
    """Reads back the moves of a program: for tests and for drawing what a file would write."""
    moves, pen_down = [], False
    x = y = z = f = None
    for raw in text.splitlines():
        line = raw.split(";")[0].strip()
        if not line:
            continue
        if line == "PEN_DOWN":
            pen_down = True
            continue
        if line == "PEN_UP":
            pen_down = False
            continue
        words = line.split()
        if words[0] in ("G0", "G1"):
            for word in words[1:]:
                value = float(word[1:])
                if word[0] == "X": x = value
                elif word[0] == "Y": y = value
                elif word[0] == "Z": z = value
                elif word[0] == "F": f = value
            if x is not None and y is not None:
                moves.append({"x": x, "y": y, "z": z, "f": f, "pen": pen_down})
    return moves
