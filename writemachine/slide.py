"""How far a sheet has slid on the plate since a photo of it, told by the paper itself, and when to look.

The straps hold a notebook, but its top sheet can creep under them by a millimetre while the first lines are written. The
letters then stand beside the marks the paper was felt with, and a line beside its rule. What is printed on the sheet, its
edges and the grain of its paper say where it is now; paper the pen has written on since is not looked at.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import cv2
import numpy as np

from .registration import Camera, apply_homography

HALF, REACH, STRIDE = 48, 40, 60    # px of a photo 4032 high: half a piece of paper, how far from its place it is looked for (3.6 mm), and the way to the next
PEN = 14                        # px beside a written line that may be ink
ALIKE, LEAST, AGREE = 0.45, 25, 2.5 # what a piece must score, how many must say the same, and what is the same, in px
STILL = 0.1                     # mm that are not worth following
CREEPS = 0.15                   # mm between two looks after which the next one comes sooner
LOOSE = 3.0                     # mm after which the sheet is not held at all
WAKE = 5.0                      # mm of its own ink the pen goes over after it was away
SOON, SELDOM = 150.0, 800.0     # mm of writing between two looks: about a line at first, four lines in the end


def _grain(photo: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """What tells a place from the next one along the rows, and one row from another. Ruled lines look the same all along,
    so they are taken out of the first."""
    grey = cv2.cvtColor(photo, cv2.COLOR_BGR2GRAY).astype(np.float32)
    even = np.clip(cv2.GaussianBlur(grey - cv2.GaussianBlur(grey, (0, 0), 14), (0, 0), 1.0), -25, 25)
    return even - cv2.blur(even, (61, 1)), even


def _found(piece: np.ndarray, around: np.ndarray) -> tuple[float, float] | None:
    if piece.std() < 0.6:
        return None
    like = cv2.matchTemplate(around, piece, cv2.TM_CCOEFF_NORMED)
    _, best, _, (x, y) = cv2.minMaxLoc(like)
    if best < ALIKE or not (0 < x < like.shape[1] - 1 and 0 < y < like.shape[0] - 1):
        return None

    def top(a: float, b: float, c: float) -> float:       # between the pixels
        return 0.5 * (a - c) / (a - 2 * b + c) if a - 2 * b + c < 0 else 0.0

    return x + top(*like[y, x - 1:x + 2]) - REACH, y + top(*like[y - 1:y + 2, x]) - REACH


def measure(before: np.ndarray, after: np.ndarray, corners: np.ndarray, height: float, camera: Camera, written=()) -> np.ndarray | None:
    """The sheet's way between two photos laid over each other by the plate, in mm on the bed; None if the paper can't tell.
    `corners` are the sheet's and `written` the lines written since the first photo, on the bed; `height` is the paper's."""
    from .feel import sight, under
    to_photo = np.linalg.inv(camera.to_bed)

    def pixels(points) -> np.ndarray:
        return np.round(apply_homography(to_photo, sight(np.asarray(points, float)[:, :2], height, camera))).astype(np.int32)

    h, w = before.shape[:2]
    paper, ink = np.zeros((h, w), np.uint8), np.zeros((h, w), np.uint8)
    cv2.fillConvexPoly(paper, pixels(corners), 255)
    for line in written:
        cv2.polylines(ink, [pixels(line)[:, None]], False, 255, 2 * PEN)
    (along, rows), (along_now, rows_now) = _grain(before), _grain(after)
    left, top, wide, tall = cv2.boundingRect(paper)
    room, went, places = HALF + REACH, [], []
    for y in range(max(top, room), min(top + tall, h - room), STRIDE):
        for x in range(max(left, room), min(left + wide, w - room), STRIDE):
            small, large = np.s_[y - HALF:y + HALF, x - HALF:x + HALF], np.s_[y - room:y + room, x - room:x + room]
            if not paper[y, x] or ink[small].any():
                continue
            sideways = _found(along[small], along_now[large])
            down = _found(rows[small], rows_now[large]) if sideways else None
            if down:
                went.append((sideways[0], down[1]))
                places.append((x, y))
    if len(went) < LEAST:
        return None
    went, places = np.array(went), np.array(places, float)
    # Most pieces say the same; the rest took one fibre for another. The sheet goes where the crowd is, not where the middle is.
    crowd = np.linalg.norm(went[:, None] - went[None], axis=2) < AGREE
    same = crowd[crowd.sum(axis=1).argmax()]
    if same.sum() < max(LEAST, 0.3 * len(went)):
        return None
    ends = [under(apply_homography(camera.to_bed, p), height, camera) for p in (places[same], places[same] + went[same])]
    return np.median(ends[1] - ends[0], axis=0)


def pause(lines: list[str], start: int, budget: float) -> int | None:
    """Where after `start` to lift the pen for a look, once `budget` mm are written: on the way to a new line if there is one
    soon, else between two words. None if so little is left that it is not worth it."""
    at, ink, found = None, 0.0, None
    for i in range(start, len(lines)):
        move = re.match(r"(G[01]) X(-?[\d.]+) Y(-?[\d.]+)", lines[i])
        if not move:
            continue
        to = np.array([float(move[2]), float(move[3])])
        way = 0.0 if at is None else float(np.linalg.norm(to - at))
        at = to
        if move[1] == "G1":
            ink += way
        elif found is None and "F6000" in lines[i] and (ink >= budget and way >= 20 or ink >= 1.5 * budget and way >= 2):
            found, ink = i, 0.0
    return found if found is not None and ink >= SOON / 2 else None


def once_more(lines: list[str], end: int) -> list[str]:
    """The last WAKE mm written before `end`, from the middle of a word if need be. A gel pen that hung in the air during a
    photo leaves nothing at first: it goes over ink that is there already, and what comes next begins dark."""
    ink, at = 0.0, None
    for i in range(end - 1, -1, -1):
        move = re.match(r"(G[01]) X(-?[\d.]+) Y(-?[\d.]+)(?: Z(-?[\d.]+))?", lines[i])
        if not move:
            continue
        to = np.array([float(move[2]), float(move[3])])
        ink += float(np.linalg.norm(to - at)) if at is not None and drawn else 0.0
        at, drawn = to, move[1] == "G1"                   # the way to a point belongs to the line that names the point
        if ink >= WAKE and drawn and move[4]:
            up = max(float(z) for line in lines[i:end + 1] for z in re.findall(r"^G0 .*Z(-?[\d.]+)", line))
            pace = next((f for line in lines[i::-1] for f in re.findall(r"^G1 .*F([\d.]+)", line)), "900")
            there = f"X{move[2]} Y{move[3]}"
            return [f"G0 {there} Z{up:.3f} F6000", f"G0 {there} Z{move[4]} F600", f"G1 {there} Z{move[4]} F{pace}",
                    *(line for line in lines[i + 1:end] if not line.startswith("M73"))]
    return []


def shifted(lines: list[str], by: np.ndarray) -> list[str]:
    def put(match: re.Match) -> str:
        return f"{match[1]}{float(match[2]) + by['XY'.index(match[1])]:.3f}"
    return [re.sub(r"([XY])(-?[\d.]+)", put, line) if line.startswith(("G0", "G1")) else line for line in lines]


class Watch:
    """The sheet of one page, from the photo its text was laid out on until the last line."""

    def __init__(self, folder: Path, camera: Camera):
        page = json.loads((folder / "page.json").read_text())
        self.corners, self.height, self.camera = np.array(page["corners_mm"], float), float(page["height_mm"]), camera
        self.before = cv2.imread(str(folder / "bed.jpg"))
        self.by = np.zeros(2)                             # how far it lies from where it was, as far as is known
        self.seen, self.lines, self.budget = True, [], SOON

    @classmethod
    def of(cls, folder: Path, camera: Camera) -> "Watch | None":
        try:
            watch = cls(folder, camera)
        except (OSError, ValueError, KeyError, TypeError):
            return None                                   # a page laid out some other way
        return watch if watch.before is not None else None

    def wrote(self, lines: list[str], pen) -> None:
        """`lines` of the program, already where they were sent, are ink now."""
        at, line = None, []
        for text in lines:
            move = re.match(r"(G[01]) X(-?[\d.]+) Y(-?[\d.]+)", text)
            if not move:
                continue
            to = [float(move[2]), float(move[3])]
            if move[1] == "G1":
                line = line or [at or to]
                line.append(to)
            elif line:
                self.lines.append(pen.tip(np.array(line)))
                line = []
            at = to
        if line:
            self.lines.append(pen.tip(np.array(line)))

    def look(self, photo: np.ndarray) -> np.ndarray:
        """How far the sheet lies from its place now. What can't be told stays as it was."""
        from . import station
        found = measure(self.before, station.laid_over(self.before, photo), self.corners, self.height, self.camera, self.lines)
        self.seen = found is not None
        if found is None:
            return self.by
        self.budget = SOON if np.linalg.norm(found - self.by) > CREEPS else min(SELDOM, 2 * self.budget)
        self.by = found if np.linalg.norm(found) > STILL else np.zeros(2)
        return self.by
