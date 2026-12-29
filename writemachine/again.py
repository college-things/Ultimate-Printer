"""Finds where the pen left no ink on a page it has just written, and goes over those places once more.

A gel pen skips now and then: the first millimetres of a line on bare paper, or a piece in the middle of one, although it
was pressed as everywhere else. The photo of the written page is held against the program that wrote it. What is missing is
drawn with the same moves at the same heights, begun and ended on ink that is there, where such a pen writes at once.

Where a line stands in the photo does not say where the pen has to go: paper higher or lower than it was taken for seems to
lie up to a millimetre aside. So the pen is sent where it was sent the first time, and on by as much as the ink around that
place has moved since, from one photo to a later one.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from . import legacy, station
from .registration import Camera, apply_homography

EVERY = 0.25                    # mm between two places looked at along a line
ASIDE = 0.3                     # mm across it in which its ink may lie
FAINT = 0.35                    # of the page's usual darkness: less than that is a gap
SHORTEST = 1.0                  # mm of a gap that is worth going back for
PIECE = 15.0                    # mm of a long line whose place is looked for at once
OFF = 2.4                       # mm the whole page may lie from its place in the photo, by the camera's map and the pen's
ALONE = 0.5                     # mm one line may lie further off than those around it
AROUND = 40.0                   # mm
DARKEST, LEAST_INK = 0.4, 8.0   # of the usual light: darker is the head or its shadow; grey levels that writing has at least
LEAD = 2.0                      # mm of ink before and after a gap that are gone over with it
TOO_MUCH = 0.25                 # of the page: that is no skipping pen but an empty or a closed one
BESIDE = 0.7                    # mm a short piece may lie from the rest of its line and still be there
FAR = 2.0                       # mm beside a gap in which ink that was meant for it is looked for before it is drawn again
AREA, MOVES, SAME = 9.0, 4.0, 0.7   # mm around a place that are held against a later photo, how far they may have moved, and how alike they must be
WAKE = 5.0                      # mm of ink the pen starts on after it hung in the air
ROUNDS, MOST = 2, 40            # times a page is looked at again; gaps in one round, the longest first


@dataclass
class Gap:
    path: np.ndarray            # x, y, z of the machine, as the program has them, with the ink it begins and ends on
    feed: float
    length: float               # mm without ink
    line: int                   # of the program
    place: np.ndarray           # its middle on the bed


@dataclass
class Stroke:
    path: np.ndarray
    feed: float
    line: int


def strokes(lines: list[str]) -> list[Stroke]:
    """The lines the pen draws, as the machine is sent along them."""
    out, at, path, feeds, begun = [], [None, None, None], [], [], 0
    for i, line in enumerate([*lines, "G0 X0"]):
        if not re.match(r"G[01]\b", line):
            continue
        given = dict(re.findall(r"([XYZF])(-?[\d.]+)", line))
        drawn = line.startswith("G1") and ("X" in given or "Y" in given)
        if not drawn and len(path) > 1 and np.ptp(np.array(path, float)[:, :2], axis=0).max() > 0.05:    # else a lift on the spot
            out.append(Stroke(np.array(path, float), float(np.median(feeds or [900.0])), begun))
        at = [float(given.get(axis, was)) if given.get(axis, was) is not None else None for axis, was in zip("XYZ", at)]
        if None in at:
            continue
        if not drawn:
            path, feeds, begun = [at], [], i
        else:
            path.append(at)
            feeds += [float(given["F"])] if "F" in given else []
    return out


def _along(path: np.ndarray, every: float = EVERY) -> tuple[np.ndarray, np.ndarray]:
    """The way along a line and its points at even steps."""
    way = np.r_[0, np.cumsum(np.hypot(*np.diff(path[:, :2], axis=0).T))]
    s = np.linspace(0, way[-1], max(2, int(round(way[-1] / every)) + 1))
    return s, np.c_[[np.interp(s, way, path[:, i]) for i in range(path.shape[1])]].T


class Page:
    """What became darker on a page while it was written, looked up by places on the bed."""

    def __init__(self, folder: Path, after: np.ndarray, by: np.ndarray, camera: Camera):
        from . import feel
        before = cv2.imread(str(folder / "feel-0.jpg")) if (folder / "feel-0.jpg").exists() else cv2.imread(str(folder / "bed.jpg"))
        if before is None:
            raise ValueError("there is no photo of the page before it was written")
        self.camera, self.to_photo = camera, np.linalg.inv(camera.to_bed)
        self.surface = feel.surface(feel._strokes(folder), camera)
        self.after, self.by = station.laid_over(before, after), np.asarray(by, float)
        middle = np.array(json.loads((folder / "page.json").read_text())["corners_mm"], float).mean(axis=0)[None]
        went = (self.pixels(middle + self.by) - self.pixels(middle))[0]
        grey = [cv2.GaussianBlur(cv2.cvtColor(p, cv2.COLOR_BGR2GRAY).astype(np.float32), (0, 0), 1.2) for p in (before, self.after)]
        # The printed lines went along with a sheet that slid.
        first = cv2.warpAffine(grey[0], np.float32([[1, 0, went[0]], [0, 1, went[1]]]), before.shape[1::-1], borderMode=cv2.BORDER_REPLICATE)
        self.dark = first - grey[1] + cv2.GaussianBlur(grey[1], (0, 0), 30) - cv2.GaussianBlur(first, (0, 0), 30)
        # The darkest there is close by, lines aside: beside the head nothing can be told from its edge.
        thick = cv2.morphologyEx(grey[1], cv2.MORPH_CLOSE, np.ones((21, 21), np.uint8))
        self.light = cv2.erode(thick, np.ones((61, 61), np.uint8))

    def pixels(self, bed: np.ndarray) -> np.ndarray:
        from . import feel
        height = np.zeros(len(bed))
        for _ in range(4):
            seen = feel.sight(bed, height, self.camera)
            height = self.surface(seen)
        return apply_homography(self.to_photo, seen)

    @staticmethod
    def _at(picture: np.ndarray, places: np.ndarray) -> np.ndarray:
        shape = places.shape[:-1]
        flat = places.reshape(-1, 2).astype(np.float32)
        return cv2.remap(picture, flat[None, :, 0], flat[None, :, 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)[0].reshape(shape)

    def ink(self, bed: np.ndarray, off: np.ndarray) -> np.ndarray:
        """How dark a line is at each of its points, were all of it `off` its place."""
        places = self.pixels(bed)
        scale = np.linalg.norm(self.pixels(bed[:1] + [[1.0, 0.0]]) - places[:1])
        way = np.gradient(places, axis=0)
        across = np.c_[-way[:, 1], way[:, 0]] / np.maximum(np.linalg.norm(way, axis=1), 1e-6)[:, None]
        beside = np.arange(-ASIDE, ASIDE + 0.01, 0.1) * scale
        return self._at(self.dark, places[None] + np.asarray(off) * scale + across[None] * beside[:, None, None]).max(axis=0)

    def seen(self, bed: np.ndarray) -> np.ndarray:
        return self._at(self.light, self.pixels(bed))

    def place(self, bed: np.ndarray, around: np.ndarray, room: float, step: float) -> tuple[np.ndarray, float]:
        """Where near `around` a line has the most ink, a little rather close to it than far away."""
        places = self.pixels(bed)
        scale = np.linalg.norm(self.pixels(bed[:1] + [[1.0, 0.0]]) - places[:1])
        steps = np.arange(-room, room + step / 2, step)
        offs = np.array([(x, y) for x in steps for y in steps])
        dark = np.maximum(self._at(self.dark, places[None] + (around + offs)[:, None] * scale), 0)
        best = int(np.argmax(np.sqrt(dark).mean(axis=1) - 0.6 * np.hypot(*offs.T)))     # the root, so that one blot does not decide
        return around + offs[best], float(dark[best].mean())

    def beside(self, bed: np.ndarray, off: np.ndarray, least: float, room: float = BESIDE) -> bool:
        """Whether nearly all of a short piece is there, a little further off than was thought."""
        steps = np.linspace(-room, room, 2 * int(np.ceil(room / 0.2)) + 1)
        return any((self.ink(bed, off + [x, y]) > least).mean() >= 0.8 for x in steps for y in steps)


def missing(folder: Path, after: np.ndarray, by=(0.0, 0.0), lines: list[str] | None = None, tried: list[Gap] = ()) -> tuple[list[Gap], float, Gap | None]:
    """The places of the page written from `folder` that have no ink in the photo `after`, which share of it they are, and
    a piece near the first of them that is all ink, for the pen to start on.
    `by` is how far the sheet has slid since the page was laid out. `tried` were drawn again already: where that ink stands
    beside its gap, another line would only make it worse."""
    pen, page = station.Pen.load(), Page(folder, after, np.asarray(by, float), Camera.load(station.CAMERA))
    drawn = strokes(lines if lines is not None else station.check(folder / "job.gcode"))
    parts = []                                            # of long lines the pieces: number, way, points on the bed, points of the machine
    for number, stroke in enumerate(drawn):
        way, points = _along(stroke.path)
        count = max(1, int(round(way[-1] / PIECE)))
        parts += [(number, way[i], pen.tip(points[i, :2]) + page.by) for i in np.array_split(np.arange(len(way)), count) if len(i) > 1]
    long = [p for p in parts if p[1][-1] - p[1][0] >= 3]
    if len(long) < 3:
        return [], 0.0, None
    some = long[::max(1, len(long) // 60)]
    steps = np.arange(-OFF, OFF + 0.01, 0.3)
    offs = np.array([(x, y) for x in steps for y in steps])
    whole = offs[np.argmax(sum(np.minimum(np.array([page.ink(bed, off).mean() for off in offs]), 40) for _, _, bed in some[::4] or some))]
    # Along a straight line its place can't be told, so it is looked for around what the letters say together.
    whole = np.median([page.place(bed, whole, 0.9, 0.15)[0] for _, _, bed in some], axis=0)
    found = [(number, bed.mean(axis=0), *page.place(bed, whole, 1.2, 0.15)) for number, _, bed in long]
    usual = float(np.median([dark for *_, dark in found]))
    if usual < LEAST_INK:
        return [], 1.0, None                              # hardly anything is there at all
    sure = [(number, at, off) for number, at, off, dark in found if dark > 0.6 * usual]
    numbers, places, offsets = (np.array(v) for v in zip(*sure))
    darkness: dict[int, list] = {}
    for number, way, bed in parts:
        # Where the rest of the same line lies; else the lines around it. The sheet may have slid between two of them.
        near, own = np.hypot(*(places - bed.mean(axis=0)).T) < AROUND, numbers == number
        around = np.median(offsets[own] if own.any() else offsets[near] if near.sum() >= 3 else offsets, axis=0)
        off, _ = page.place(bed, around, ALONE, 0.1)
        darkness.setdefault(number, []).append((way, page.ink(bed, off), page.seen(bed), bed, np.tile(off, (len(way), 1))))
    usual = float(np.median(np.concatenate([d for pieces in darkness.values() for _, d, *_ in pieces])))
    bright = float(np.median(np.concatenate([l for pieces in darkness.values() for _, _, l, *_ in pieces])))
    gaps, full, without, total = [], [], 0.0, 0.0
    for number, pieces in darkness.items():
        way, dark, light, bed, off = (np.concatenate(v) for v in zip(*pieces))
        length, step = way[-1], way[1] - way[0]
        _, points = _along(drawn[number].path)

        def gap(points: np.ndarray, size: float, at: np.ndarray) -> Gap:
            return Gap(points, drawn[number].feed, float(size), drawn[number].line, bed[at].mean(axis=0))

        if length >= WAKE and (dark[way <= WAKE] > 2 * FAINT * usual).all():
            full.append(gap(points[way <= WAKE], 0.0, way <= WAKE))
        empty = (dark < FAINT * usual) & (light > DARKEST * bright)
        edges = np.flatnonzero(np.diff(np.r_[0, empty.astype(int), 0])).reshape(-1, 2)
        runs = [(way[a], way[b - 1]) for a, b in edges]
        joined: list[list[float]] = []
        for a, b in runs:                                 # a speck of ink between two gaps does not part them
            if joined and a - joined[-1][1] <= 2.5 * EVERY:
                joined[-1][1] = b
            else:
                joined.append([a, b])
        total += length
        for a, b in joined:
            size = b - a + step
            if size < SHORTEST and not (length < 2 * SHORTEST and empty.all()):
                continue
            here = (way >= a) & (way <= b)
            if size < 2 * SHORTEST and here.sum() > 1 and page.beside(bed[here], np.median(off[here], axis=0), FAINT * usual):
                continue                                  # it is there, a little beside the rest
            again = any(t.line == drawn[number].line and np.hypot(*(t.place - bed[here].mean(axis=0))) < max(3.0, size) for t in tried)
            if again and page.beside(bed[here], np.median(off[here], axis=0), FAINT * usual, FAR):
                continue
            without += size
            part = points[(way >= a - LEAD) & (way <= b + LEAD)]
            if a <= LEAD and b < length - LEAD / 2:       # nothing before it: begun on the ink behind it
                part = part[::-1]
            gaps.append(gap(part, size, here))
    wet = min(full, key=lambda g: np.hypot(*(g.place - gaps[0].place))) if gaps and full else None
    return gaps, without / max(total, 1e-6), wet


class Looks:
    """Where the pen was sent for each line of the program, and how far the ink there has moved since."""

    def __init__(self, folder: Path, written: list[str], first: np.ndarray, camera: Camera):
        """`first` is the photo taken when the page was written."""
        self.camera, self.to_photo, self.count = camera, np.linalg.inv(camera.to_bed), len(written)
        try:
            self.parts = json.loads((folder / "slides.json").read_text())
        except (OSError, ValueError):
            self.parts = [{"line": 0, "mm": [0.0, 0.0]}]
        self.folder, self.first, self.photos = folder, first, {}

    def _part(self, line: int) -> int:
        """The program was sent with a line for the display at every percent, and the parts are counted with those."""
        sent = line + 100 * line // max(1, self.count) + 1
        return max(i for i, part in enumerate(self.parts) if part["line"] <= sent or i == 0)

    def _after(self, part: int) -> np.ndarray:
        """The first photo with the ink of this part."""
        if part not in self.photos:
            path = self.folder / f"look-{part + 1}.jpg"
            photo = cv2.imread(str(path)) if part + 1 < len(self.parts) and path.exists() else None
            self.photos[part] = self.first if photo is None else photo
        return self.photos[part]

    def by(self, gap: Gap, now: np.ndarray) -> np.ndarray:
        """How far from its place in the program this gap has to be drawn, in mm."""
        part = self._part(gap.line)
        return np.array(self.parts[part]["mm"], float) + self.moved(self._after(part), now, gap.place)

    def moved(self, before: np.ndarray, now: np.ndarray, place: np.ndarray) -> np.ndarray:
        if before is now:
            return np.zeros(2)
        now = station.laid_over(before, now)
        at = apply_homography(self.to_photo, np.array([place, place + [1.0, 0.0]], float))
        scale = float(np.linalg.norm(at[1] - at[0]))
        half, room = int(AREA * scale), int(MOVES * scale)
        # Beside the edge of the photo there is less to see on one side.
        x, y = (int(np.clip(v, half + room, size - half - room - 1)) for v, size in zip(at[0], before.shape[1::-1]))
        a, b = (cv2.GaussianBlur(cv2.cvtColor(p[y - half - m:y + half + m, x - half - m:x + half + m], cv2.COLOR_BGR2GRAY).astype(np.float32), (0, 0), 1.0)
                for p, m in ((before, 0), (now, room)))
        like = cv2.matchTemplate(b - cv2.GaussianBlur(b, (0, 0), 12), a - cv2.GaussianBlur(a, (0, 0), 12), cv2.TM_CCOEFF_NORMED)
        _, best, _, top = cv2.minMaxLoc(like)
        if best < SAME:
            return np.zeros(2)
        return (np.array(top) - room) / scale


def program(gaps: list[Gap], bys: list[np.ndarray], up: float, back: bool = False) -> list[str]:
    """Every gap once more, each `by` from its place in the program, and `back` again. In between the pen is `up`."""
    lines = ["G90"]
    for gap, by in zip(gaps, bys):
        path = gap.path + [*by, 0.0]
        there = [f"G1 X{x:.3f} Y{y:.3f} Z{z:.3f}" for x, y, z in path]
        way = there + there[-2::-1] * back
        lines += [way[0].replace("G1", "G0").rsplit(" Z", 1)[0] + f" Z{up:.3f} F6000", way[0].replace("G1", "G0") + " F600",
                  f"{way[0]} F{gap.feed:.0f}", *way[1:], way[-1].replace("G1", "G0").rsplit(" Z", 1)[0] + f" Z{up:.3f} F600"]
    return lines


def go_over(folder: Path, photo: np.ndarray, told=None, stopped=None) -> dict:
    """MOVES, PEN DOWN. Looks for gaps in the page just written and draws them, until none is left or ROUNDS are done.

    Returns how many there were (`found`), how many are left, whether the page is all but empty, and how it ended. The last
    photo is in written.jpg."""
    written, first, state = station.check(folder / "job.gcode"), None, "done"
    # As high as the program itself carries the pen from word to word.
    up = max(float(z) for line in written for z in re.findall(r"^G[01]\b.*Z(-?[\d.]+)", line) if float(z) < station.PARK_Z)
    looks, tried = Looks(folder, written, photo, Camera.load(station.CAMERA)), []
    for times in range(1, ROUNDS + 2):
        by = station.slid(folder, photo)
        by = np.zeros(2) if by is None else by
        gaps, share, wet = missing(folder, photo, by, written, tried)
        first = len(gaps) if first is None else first
        if share > TOO_MUCH:
            return {"found": first, "left": len(gaps), "empty": True, "state": state}
        if not gaps or times > ROUNDS or stopped is not None and stopped():
            break
        some = sorted(sorted(gaps, key=lambda g: -g.length)[:MOST], key=lambda g: g.line)
        path = folder / "again.gcode"
        draw = ([wet] if wet else []) + some
        path.write_text("\n".join(program(draw, [looks.by(gap, photo) for gap in draw], up, back=times > 1)) + "\n")
        tried += some
        lines = station._over_the_straps(station.check(path))
        if told:
            told(len(gaps))
        high = f"G1 Z{station.PARK_Z:.2f} F600"
        run = station._run(lines + [high, f"G0 X{station.PARK_X:.1f} Y0 F6000", "M400"], high, None, station.eye())
        state = run["state"]
        photo = station.photograph(folder / "written.jpg")
        cv2.imwrite(str(folder / "written.jpg"), photo)
        if state == "failed":
            raise legacy.PlotterError(run.get("error") or "the gaps could not be gone over")
        if state != "done":
            break
    return {"found": first, "left": len(gaps), "empty": False, "state": state}
