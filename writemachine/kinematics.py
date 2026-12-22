"""How fast the pen moves along each stroke, where it lands and lifts, and how long the hand rests.

A hand slows into tight turns and speeds along straights (speed grows with the cube root of the turn's
radius), lands already moving, and lifts while still moving. Those three things are most of what
separates written ink from plotted ink.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .profile import Profile
from .strokes import Stroke


@dataclass
class Pass:
    """One stroke as the machine will run it. All arrays have one entry per point."""
    points: np.ndarray            # (n, 2) page mm, including the run-in and the follow-through
    speed: np.ndarray             # (n,) mm/s on arrival at each point
    press: np.ndarray             # (n,) mm below first contact
    down_at: int                  # the pen is told to go down before the move to this index
    up_at: int                    # and to lift before the move to this index
    pause_before: float = 0.0     # seconds of rest before travelling to this stroke
    word: int = -1
    new_line: bool = False

    @property
    def duration(self) -> float:
        steps = np.linalg.norm(np.diff(self.points, axis=0), axis=1)
        mean_speed = np.maximum((self.speed[1:] + self.speed[:-1]) / 2, 1e-3)
        return float((steps / mean_speed).sum())


def resample(points: np.ndarray, values: np.ndarray, step: float) -> tuple[np.ndarray, np.ndarray]:
    """Even spacing along the line, so speed and curvature are measured the same everywhere."""
    seg = np.linalg.norm(np.diff(points, axis=0), axis=1)
    along = np.concatenate([[0.0], np.cumsum(seg)])
    total = along[-1]
    if total < 1e-9:
        return points[:1].repeat(2, axis=0), values[:1].repeat(2)
    n = max(2, int(np.ceil(total / step)) + 1)
    at = np.linspace(0, total, n)
    return (np.column_stack([np.interp(at, along, points[:, 0]), np.interp(at, along, points[:, 1])]),
            np.interp(at, along, values))


def radius(points: np.ndarray) -> np.ndarray:
    """Radius of the turn at each point, from the circle through it and its two neighbours."""
    n = len(points)
    r = np.full(n, 1e6)
    if n < 3:
        return r
    a, b, c = points[:-2], points[1:-1], points[2:]
    ab, bc, ca = np.linalg.norm(b - a, axis=1), np.linalg.norm(c - b, axis=1), np.linalg.norm(a - c, axis=1)
    cross = np.abs((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0]))
    with np.errstate(divide="ignore", invalid="ignore"):
        r[1:-1] = np.where(cross > 1e-12, ab * bc * ca / (2 * cross), 1e6)
    r[0], r[-1] = r[1], r[-2]
    return r


def speed_profile(points: np.ndarray, profile: Profile, start: float, end: float) -> np.ndarray:
    """Speed at each point: the power law in turns, then no faster than the machine can speed up or brake."""
    r = np.clip(radius(points), 1e-3, 1e6)
    # Curvature read from three close points is noisy; a hand's speed is not.
    r = np.exp(np.convolve(np.log(r), np.ones(5) / 5, mode="same")) if len(r) >= 5 else r
    v = np.clip(profile.corner_gain * np.cbrt(r), profile.min_speed, profile.draw_speed)
    v[0], v[-1] = min(v[0], start), min(v[-1], end)
    steps = np.linalg.norm(np.diff(points, axis=0), axis=1)
    for i in range(1, len(v)):                       # speeding up
        v[i] = min(v[i], np.sqrt(v[i - 1] ** 2 + 2 * profile.accel * steps[i - 1]))
    for i in range(len(v) - 2, -1, -1):              # braking
        v[i] = min(v[i], np.sqrt(v[i + 1] ** 2 + 2 * profile.accel * steps[i]))
    return v


def plan_stroke(stroke: Stroke, profile: Profile, step: float = 0.2, typical_width: float | None = None) -> Pass:
    points, width = resample(stroke.points, stroke.width, step)
    typical = typical_width or float(np.median(width))

    # Run-in: the pen comes down while already moving in the stroke's direction.
    lead = profile.land_lead_mm
    heading = points[min(len(points) - 1, 3)] - points[0]
    norm = np.linalg.norm(heading)
    heading = heading / norm if norm > 1e-9 else np.array([1.0, 0.0])
    run_in = points[0] - heading * lead if lead > 0 else None

    # Follow-through: it keeps going a little as it rises.
    leaving = points[-1] - points[max(0, len(points) - 4)]
    norm = np.linalg.norm(leaving)
    leaving = leaving / norm if norm > 1e-9 else heading
    follow = points[-1] + leaving * profile.follow_mm

    body_speed = speed_profile(points, profile, profile.land_speed, max(profile.land_speed, profile.min_speed * 2))
    # Wide lines were pressed harder. The change is kept slow: force comes from the Z screw.
    relative = np.clip(width / max(typical, 1e-6) - 1, -1, 1)
    press = profile.press_mm + profile.press_swing_mm * relative
    if len(press) >= 9:
        press = np.convolve(np.pad(press, 4, mode="edge"), np.ones(9) / 9, mode="valid")

    # The lift is ordered a little before the end, because the pen takes a moment to leave the paper.
    along_back = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(points[::-1], axis=0), axis=1))])[::-1]
    candidates = np.nonzero(along_back <= profile.lift_tail_mm)[0]
    lift_index = int(candidates[0]) if len(candidates) else len(points) - 1
    lift_index = max(1, lift_index)

    all_points, all_speed, all_press = [points], [body_speed], [press]
    down_at = 0
    if run_in is not None:
        all_points.insert(0, run_in[None, :]); all_speed.insert(0, [profile.land_speed]); all_press.insert(0, [press[0]])
        down_at, lift_index = 1, lift_index + 1
    all_points.append(follow[None, :]); all_speed.append([body_speed[-1]]); all_press.append([press[-1]])
    points_out = np.vstack(all_points)
    up_at = min(lift_index + 1, len(points_out) - 1)
    return Pass(points_out, np.concatenate(all_speed), np.concatenate(all_press), down_at=down_at, up_at=up_at, word=stroke.word)


@dataclass
class Motion:
    passes: list[Pass] = field(default_factory=list)

    def duration(self, profile: Profile) -> float:
        """Seconds for the whole page: writing, flying between strokes, lifting, resting."""
        total, position = 0.0, None
        for p in self.passes:
            if position is not None:
                gap = float(np.linalg.norm(p.points[0] - position))
                # Short hops never reach travel speed.
                total += 2 * np.sqrt(gap / profile.accel) if gap < profile.travel_speed ** 2 / profile.accel else gap / profile.travel_speed + profile.travel_speed / profile.accel
            total += p.pause_before + p.duration
            position = p.points[-1]
        return total

    def ink_length(self) -> float:
        return float(sum(np.linalg.norm(np.diff(p.points[p.down_at:p.up_at + 1], axis=0), axis=1).sum() for p in self.passes))


def plan_page(strokes: list[Stroke], profile: Profile, seed: int = 1, line_jump_mm: float = 4.0) -> Motion:
    rng = np.random.default_rng(seed)
    typical = float(np.median(np.concatenate([s.width for s in strokes]))) if strokes else None
    motion = Motion()
    previous: Stroke | None = None
    for stroke in strokes:
        planned = plan_stroke(stroke, profile, typical_width=typical)
        if previous is not None and stroke.word != previous.word:
            # A new line shows as a jump back to the left and down.
            new_line = stroke.points[0, 0] < previous.points[-1, 0] - 20 and stroke.points[0, 1] > previous.points[-1, 1] + line_jump_mm / 2
            median = profile.line_pause_s if new_line else profile.word_pause_s
            planned.pause_before = float(median * np.exp(rng.normal(0, profile.pause_spread)))
            planned.new_line = bool(new_line)
        motion.passes.append(planned)
        previous = stroke
    return motion
