"""Finds how high the paper lies by touch, and leaves nothing to see.

A thick notebook arches beside its fold by more than the pen is lifted, and a photo tells its height only to a millimetre
or three. Test marks tell it, but they stay on the page. So the pen feels its way down on pieces of the very lines it is
about to write, spread over the page: a little lower each time, with a photo after each round, until every piece shows
ink. Then the program is bent to what was found, and the writing goes over the marks.

Where a letter stands is known from the photo; where that is on the bed depends on the paper's height there. So the
pen's place moves with every step down, along the camera's line of sight: whatever height it meets the paper at, it
meets it inside the letter.
"""
from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from . import legacy, station
from .registration import Camera

STEP = 0.8                      # mm between two rounds
LONG = 3.0                      # mm of a line that are drawn to feel the paper
SPOTS = 7
APART = 14.0                    # mm between two of them at least
ABOVE = 5.0                     # how much higher than the photo says the first round is: beside the fold a page arches
HIGHEST = 11.0                  # mm; a higher notebook does not go under the head
BELOW = 4.0                     # how much lower than the photo says the last round may be: as far as the pen's springs give way
                                # (a thick notebook lay 2.5 mm lower than its photo said)
INK = 8.0                       # grey levels a mark must be darker than the paper around it; where nothing was written it stays under 4
NEAR = 3.0                      # mm above the paper, as far as the last page tells, at which the search begins
BIAS = station.OUT / "photo-bias.json"   # how much higher than the photo says the paper was, on the last page
FLAT = 3.0                      # mm: a notebook this high lies flat enough to write on with the usual press
WHOLE = 110.0                   # mm of text down the page, from which its place is believed in full
SOFT = 0.5                      # mm deeper for every mm above that: what three pages' darkness asked for
DEEPEST = 3.6                   # mm: the holder's springs give 4
LIGHT = 0.2                     # share of the press from which a stroke gets all of that: with a share of it the light ends
                                # of strokes left no ink in a quarter of places on high paper, and an x lost its leg
LETTER = 25.0                   # mm: a longer line is part of a drawing
SLIP = 2.4                      # mm the pen may have slipped in its holder since it was calibrated
REACH = 80.0                    # mm over which the surface may bend
GIVES = np.array([10, 4, 4, 3, 3, 3.0])   # mm the photo's surface may be off by over REACH: shifted, tilted, bent
FELT = 0.3                      # mm a touch may be off by


@dataclass
class Spot:
    """A piece of a line that will be written. `seen`: its points as the camera sees them on the bare plate."""
    seen: np.ndarray
    guess: float                # height there, from the photo
    top: float = 0.0            # the first height tried
    found: float | None = None
    start: int = 0              # the round in which it is tried first

    def at(self, height: float, camera: Camera) -> np.ndarray:
        """Where on the bed it is if the paper lies this high there."""
        return under(self.seen, height, camera)


def under(seen: np.ndarray, height, camera: Camera) -> np.ndarray:
    centre = np.array(camera.centre)
    return centre + (seen - centre) * (1 - np.reshape(height, (-1, 1)) / camera.height_mm)


def sight(bed: np.ndarray, height, camera: Camera) -> np.ndarray:
    """The other way: the place on the plate that a point this high above the bed hides from the camera."""
    centre = np.array(camera.centre)
    return centre + (bed - centre) / (1 - np.reshape(height, (-1, 1)) / camera.height_mm)


def _terms(seen: np.ndarray, middle: np.ndarray) -> np.ndarray:
    u, v = ((np.atleast_2d(seen) - middle) / REACH).T
    return np.c_[np.ones(len(u)), u, v, u * u, u * v, v * v]


class Surface:
    """The paper's height over places as the camera sees them: a plane that may bend."""

    def __init__(self, terms: np.ndarray, middle: np.ndarray):
        self.terms, self.middle = terms, middle

    def __call__(self, seen: np.ndarray) -> np.ndarray:
        return _terms(seen, self.middle) @ self.terms

    @classmethod
    def of(cls, seen: np.ndarray, heights: np.ndarray) -> "Surface":
        middle = seen.mean(axis=0)
        return cls(np.linalg.lstsq(_terms(seen, middle), heights, rcond=None)[0], middle)

    def through(self, spots: list[Spot]) -> "Surface":
        """The same surface moved to where the paper was felt. It would rather shift than tilt, and rather tilt than bend."""
        places = np.array([s.seen.mean(axis=0) for s in spots])
        off = np.array([s.found for s in spots]) - self(places)
        a = np.r_[_terms(places, self.middle) / FELT, np.diag(1 / GIVES)]
        return Surface(self.terms + np.linalg.lstsq(a, np.r_[off / FELT, np.zeros(6)], rcond=None)[0], self.middle)


def _strokes(folder: Path) -> list[np.ndarray]:
    words = json.loads((folder / "strokes.json").read_text())["words"]
    return [np.array(stroke, float) for word in words for stroke in word["strokes"] if len(stroke) > 1]


def surface(strokes: list[np.ndarray], camera: Camera) -> Surface:
    """The one the program was planned on."""
    points = np.vstack(strokes)
    return Surface.of(sight(points[:, :2], points[:, 2], camera), points[:, 2])


def pieces(strokes: list[np.ndarray], camera: Camera) -> list[Spot]:
    """Every fairly straight piece of the lines that is long enough to feel the paper with."""
    out = []
    for stroke in strokes:
        way = np.r_[0, np.cumsum(np.hypot(*np.diff(stroke[:, :2], axis=0).T))]
        for start in np.arange(0, way[-1] - LONG + 1e-6, LONG):
            s = start + np.linspace(0, LONG, 13)
            piece = np.c_[[np.interp(s, way, stroke[:, i]) for i in range(3)]].T
            if np.hypot(*(piece[-1, :2] - piece[0, :2])) > 0.75 * LONG:
                out.append(Spot(sight(piece[:, :2], piece[:, 2], camera), float(piece[:, 2].mean())))
    return out


def hiding(strokes: list[np.ndarray], camera: Camera) -> list[Spot]:
    """The pieces in which a mark does not show. Among letters a line that is double for 3 mm is lost; on a graph or an axis
    it stands out, so those are touched only where no letter is near."""
    lengths = [np.hypot(*np.diff(stroke[:, :2], axis=0).T).sum() for stroke in strokes]
    letters = pieces([s for s, long in zip(strokes, lengths) if long <= LETTER], camera)
    lines = pieces([s for s, long in zip(strokes, lengths) if long > LETTER], camera)
    if not letters:
        return lines
    places = np.array([s.seen.mean(axis=0) for s in letters])
    return letters + [s for s in lines if np.hypot(*(places - s.seen.mean(axis=0)).T).min() > 2 * APART]


def choose(all_: list[Spot], count: int = SPOTS) -> list[Spot]:
    """Always the piece whose height would be known worst from the ones taken: what lies outside of all touches is worse than
    guessed. Taken by distance alone, the date over a page was left out, and the pen passed a millimetre above the paper."""
    if not all_:
        return []
    places = np.array([s.seen.mean(axis=0) for s in all_])
    terms, taken = _terms(places, places.mean(axis=0)), []
    known = np.diag(1 / GIVES ** 2)
    allowed = np.ones(len(all_), bool)
    while len(taken) < count and allowed.any():
        unsure = np.einsum("ij,jk,ik->i", terms, np.linalg.inv(known), terms)
        best = int(np.argmax(np.where(allowed, unsure, -1.0)))
        taken.append(best)
        known += np.outer(terms[best], terms[best]) / FELT ** 2
        allowed &= np.hypot(*(places - places[best]).T) >= APART
    return [all_[i] for i in taken]


STEPS = np.arange(-SLIP, SLIP + 0.01, 0.15)


def _darker(before: np.ndarray, after: np.ndarray, path: np.ndarray, height: float, camera: Camera) -> np.ndarray:
    """How much darker the paper became along `path` (on the bed, mm), were it drawn STEPS away from its place: [y, x]."""
    scale, room = 12.0, SLIP + 2.0
    low, size = path.min(axis=0) - room, np.ptp(path, axis=0) + 2 * room
    marks = station._new_marks(before, after, camera, height, *low, *size, scale)

    def dark(dx: float, dy: float) -> float:
        x, y = ((path - low + np.array([dx, dy])) * scale).astype(np.float32).T
        return float(cv2.remap(marks, x[None], y[None], cv2.INTER_LINEAR).mean())

    return np.array([[dark(x, y) for x in STEPS] for y in STEPS])


def ink(before: np.ndarray, after: np.ndarray, spot: Spot, height: float, camera: Camera) -> tuple[float, float]:
    """How much darker than the paper around it the piece became, and how uneven that paper is. A pen that was taken in
    the hand sits a little differently in its holder afterwards, so the mark may lie up to SLIP from its place."""
    seen = _darker(before, after, spot.at(height, camera), height, camera)
    middle = float(np.median(seen))
    return float(seen.max()) - middle, 1.48 * float(np.median(np.abs(seen - middle)))


def settle(folder: Path, after: np.ndarray, slid=(0.0, 0.0)) -> tuple[float, float] | None:
    """Once a page that was felt is written: how far from its place all of it stands, in mm. The pen's place is put right
    by that for the next pages. This page kept the old one, so that its letters went over the marks.
    A sheet that slid took its letters along by `slid`: that says nothing about the pen."""
    pen, camera, strokes = station.Pen.load(), Camera.load(station.CAMERA), _strokes(folder)
    before, touches = cv2.imread(str(folder / "feel-0.jpg")), json.loads((folder / "touches.json").read_text())
    height, places = float(np.median([t[2] for t in touches])), pieces(strokes, camera)
    places = places[::max(1, len(places) // 60)]
    if before is None or len(places) < 8:
        return None
    after = station.laid_over(before, after)
    all_ = np.mean([_darker(before, after, spot.at(height, camera), height, camera) for spot in places], axis=0)
    row, column = np.unravel_index(all_.argmax(), all_.shape)
    slip = float(STEPS[column]), float(STEPS[row])
    if all_.max() - np.median(all_) < INK / 2 or 0 in (row, column) or len(STEPS) - 1 in (row, column):
        return None
    slip = slip[0] - float(slid[0]), slip[1] - float(slid[1])
    # The paper gives way a little differently from place to place: three short texts on one sheet stood 1.3 mm apart at most.
    # A few lines therefore tell less about the pen than a full page.
    share = float(np.clip(np.ptp(np.vstack([s.seen for s in places])[:, 1]) / WHOLE, 0.3, 1.0))
    if np.hypot(*slip) > 0.3:
        station.Pen(**{**vars(pen), "dx": round(pen.dx + share * slip[0], 2), "dy": round(pen.dy + share * slip[1], 2)}).save()
    return slip


def _bias() -> float | None:
    try:
        return float(json.loads(BIAS.read_text()))
    except (OSError, ValueError, TypeError):
        return None


def _round(spots: list[tuple[Spot, float]], wet: Spot | None, pen: station.Pen, camera: Camera) -> list[str]:
    """One round: each piece there and back twice at its height, above the highest page in between."""
    over = pen.touch(HIGHEST + 2.5)                       # all pieces lie between the straps, which are higher
    lines = ["G90", f"G1 Z{station.PARK_Z:.2f} F600"]
    # A gel pen that hung in the air for a while leaves nothing at first; it starts on a mark that is there already.
    for spot, height in ([(wet, wet.found - STEP / 2)] if wet else []) + spots:
        path = station._to_machine(spot.at(height + STEP / 2, camera), pen)
        there = [f"G1 X{x:.2f} Y{y:.2f} F900" for x, y in path]
        lines += [f"G0 X{path[0][0]:.2f} Y{path[0][1]:.2f} F6000", f"G1 Z{pen.touch(height):.2f} F480",
                  *there, *there[-2::-1], *there[1:], *there[-2::-1], f"G1 Z{over:.2f} F600"]
    return lines + [f"G1 Z{station.PARK_Z:.2f} F600", "M400"]


def feel(folder: Path, told=None) -> list[tuple[float, float, float]]:
    """MOVES, PEN DOWN. Feels the paper on the lines of the program in `folder` and bends that program to it.

    Returns the places that were touched: x, y and the paper's height, in millimetres."""
    station._need_home()
    pen, camera, strokes = station.Pen.load(), Camera.load(station.CAMERA), _strokes(folder)
    spare = hiding(strokes, camera)
    spots = choose(spare)
    spare = [s for s in spare if not any(s is t for t in spots)]
    if not spots:
        raise ValueError("there is no line on this page that is long enough to feel the paper with")
    # The photo is off by much the same from page to page. Once that is known the search begins nearer to the paper.
    known = _bias()
    for spot in spots:
        spot.top = min(HIGHEST, max(spot.guess + ABOVE, 6.0) if known is None else max(spot.guess + known + NEAR, 2.0))
    before = station.photograph(folder / "feel-0.jpg")
    planned = cv2.imread(str(folder / "bed.jpg")) if (folder / "bed.jpg").exists() else None
    if planned is not None:
        if station.moved(planned, before, camera) > 0.5:
            raise ValueError("the notebook has moved since the text was laid out: lay it out again")
        before = station.laid_over(planned, before)       # the camera's map is that of the photo the text was laid out on
        cv2.imwrite(str(folder / "feel-0.jpg"), before, [cv2.IMWRITE_JPEG_QUALITY, 95])
    lowest = max(BELOW, NEAR - (known or 0) - STEP)
    rounds = int(np.ceil(max(s.top - s.guess + lowest for s in spots) / STEP)) + 1
    wet: Spot | None = None
    number = -1
    while True:
        number += 1
        # Where the paper was met it lay lower than the photo said: elsewhere it is looked for as low and a little lower.
        below = max([lowest, *(s.guess - s.found + 2 * STEP for s in spots if s.found is not None)])
        now = [(s, h) for s in spots if s.found is None and (h := s.top - (number - s.start) * STEP) > max(-1.0, s.guess - below)]
        if not now:
            break
        if told:
            told(number, max(rounds, number + 1), sum(s.found is not None for s in spots), len(spots))
        state = station._run(_round(now, wet, pen, camera), f"G1 Z{station.PARK_Z:.2f} F600", None, station.eye())
        if state["state"] == "stopped":
            raise legacy.Stopped("stopped while feeling the paper")
        if state["state"] != "done":
            raise legacy.PlotterError(state.get("error") or "the paper could not be felt")
        after = station.laid_over(before, station.photograph(folder / "feel-1.jpg"))
        for spot, height in now:
            strength, uneven = ink(before, after, spot, height + STEP / 2, camera)
            if strength > max(INK, 2.5 * uneven):
                spot.found = height           # where it left ink, not where it may first have grazed: writing was too faint so
                wet = wet or spot
                if number == spot.start and spot.top < HIGHEST and spare:
                    # It touched at once: the paper is as high as this or higher. A piece close by is tried from further up.
                    middle = spot.seen.mean(axis=0)
                    near = min(spare, key=lambda s: abs(np.hypot(*(s.seen.mean(axis=0) - middle)) - 7))
                    if np.hypot(*(near.seen.mean(axis=0) - middle)) < 2 * APART:
                        near.top, near.start = min(HIGHEST, spot.top + ABOVE), number + 1
                        spare = [s for s in spare if s is not near]
                        spots = [s for s in spots if s is not spot] + [near]
    found = [s for s in spots if s.found is not None]
    if len(found) < min(3, len(spots)):
        raise ValueError(f"the pen left ink in only {len(found)} of {len(spots)} places: is it open, and is the notebook under it?")
    bend(folder, surface(strokes, camera), surface(strokes, camera).through(found), pen, camera)
    touches = [(*s.at(s.found, camera).mean(axis=0).round(2).tolist(), round(s.found, 2)) for s in found]
    (folder / "touches.json").write_text(json.dumps(touches))
    # A mark in the very first round says only that the paper is not lower: nothing to learn from.
    sure = [s.found - s.guess for s in found if s.found < s.top]
    if len(sure) >= 3:
        BIAS.write_text(json.dumps(round(float(np.clip(np.median(sure), -3.0, 1.0)), 2)))
    elif BIAS.exists():
        BIAS.unlink()                                     # it began too low: the next page is looked for from high up again
    return touches


def _deeper(height: float, pen: station.Pen) -> float:
    """How much further the pen goes down where the paper stands this high. High paper is an arch with air under it: it
    gives way under the pen, and the writing on it was half as dark as where the notebook lies flat."""
    return min(SOFT * max(0.0, height - FLAT), max(0.0, DEEPEST - pen.press_mm))


def bend(folder: Path, old: Surface, new: Surface, pen: station.Pen, camera: Camera) -> None:
    """The same writing on another surface: every point stays where the camera sees it, and the pen keeps its distance."""
    path, out = folder / "job.gcode", []
    x = y = z = None
    for line in station.check(path):
        given = dict((axis, float(value)) for axis, value in re.findall(r"([XYZ])(-?\d+(?:\.\d+)?)", line))
        if not re.match(r"G[01]\b", line) or not given:
            out.append(line)
            continue
        x, y, z = given.get("X", x), given.get("Y", y), given.get("Z", z)
        feed = re.search(r"\bF[\d.]+", line)
        if x is None:                                     # straight up, before the first place is known: high enough for any
            out.append(f"G1 Z{station.PARK_Z:.3f} F600")
            continue
        bed = pen.tip(np.array([[x, y]]))
        height = 0.0
        for _ in range(4):                                # the height is known by what the camera sees, and that by the height
            seen = sight(bed, height, camera)
            height = float(old(seen)[0])
        now = float(new(seen)[0])
        to = station._to_machine(under(seen, now, camera), pen)[0]
        pressed = min(1.0, max(0.0, pen.touch(height) - z) / pen.press_mm)
        z_now = z + now - height - min(1.0, pressed / LIGHT) * _deeper(now, pen)
        out.append(f"{line[:2]} X{to[0]:.3f} Y{to[1]:.3f} Z{max(0.0, z_now):.3f}" + (f" {feed[0]}" if feed else ""))
    flat = folder / "job-as-planned.gcode"
    shutil.copy(path, flat)
    path.write_text("\n".join(out) + "\n")
    try:
        station.check(path)
    except ValueError:
        shutil.copy(flat, path)
        raise
