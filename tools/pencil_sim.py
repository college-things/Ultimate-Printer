#!/usr/bin/env python3
"""Shows what a job would look like in pencil, from its G-code alone.

    tools/pencil_sim.py job.gcode --out page.png                 # page.json and settings.json are taken from beside it
    tools/pencil_sim.py job.gcode --crop 60,10,60,30 --out a.png # x, y, width, height on the bed, mm
    tools/pencil_sim.py job.gcode --stats                        # numbers only, as JSON

The program goes through the same steps as the machine: the board's planner (acceleration, joined moves, stops at
lifts), the pencil floating on its springs with some friction, the point that wears flat and slowly turns, and paper
with a tooth that takes graphite where it is pressed. Nothing is read from the plan but the paper's height and squares.
The constants marked "looked at" were set by eye, not measured: compare two renders with each other, and do not
take one for a promise.
"""
from __future__ import annotations

import argparse
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

# firmware/src/config.h
STEPS = np.array([160.0, 160.0, 800.0])
TOP_SPEED, ACCELERATION, JUNCTION = 100.0, 1000.0, 0.05
Z_ACCELERATION_AT_5 = 250.0
WINDOW = 15                         # moves the board can look ahead


@dataclass
class Pencil:
    stiffness: float = 0.85         # N per mm below the first touch: 0.8 to 0.9 were measured at 1 mm
    friction: float = 0.06          # N the holder keeps back, whichever way the pencil slides in it. Looked at.
    play: float = 0.04              # mm the point may lag behind the holder sideways. Looked at.
    flat: float = 0.13              # mm, radius of the point's flat when the page begins
    wear: float = 2.0e-5            # mm^3 of lead lost per N and mm. Looked at: a flat of 0.25 mm after a page of 4.5 m.
    turn: float = 0.9               # radians the pencil turns in its holder per metre. Looked at.
    lead: float = 0.72              # the darkest that HB gets, as a share of black
    softness: float = 1.0


@dataclass
class Job:
    points: np.ndarray              # machine x, y, z at the end of each move
    feeds: np.ndarray               # mm/s
    pauses: dict = field(default_factory=dict)  # seconds waited before a move
    lines: int = 0
    longest: int = 0


def read(path: Path) -> Job:
    at, points, feeds, pauses, feed, lines, longest = [0.0, 0.0, 60.0], [], [], {}, 10.0, 0, 0
    for line in path.read_text().splitlines():
        if line.startswith("; pause"):
            pauses[len(points)] = pauses.get(len(points), 0) + float(line.split()[-1])
            continue
        lines += 1
        longest = max(longest, len(line))
        if not line.startswith(("G0", "G1")):
            continue
        for axis, value in re.findall(r"([XYZF])(-?[\d.]+)", line):
            if axis == "F":
                feed = float(value) / 60
            else:
                at["XYZ".index(axis)] = float(value)
        points.append(list(at))
        feeds.append(feed)
    return Job(np.array(points), np.array(feeds), pauses, lines, longest)


# --- the board -------------------------------------------------------------------------------------------------------

@dataclass
class Motion:
    start: np.ndarray
    end: np.ndarray
    entry: np.ndarray
    exit: np.ndarray
    top: np.ndarray
    accel: np.ndarray
    length: np.ndarray
    seconds: np.ndarray
    lifts: np.ndarray


def plan(job: Job, lift_speed: float) -> Motion:
    """firmware/src/motion/planner.cpp, with the queue always full."""
    points = np.round(job.points * STEPS) / STEPS
    start, end, feed = points[:-1], points[1:], job.feeds[1:]
    d = end - start
    length = np.linalg.norm(d, axis=1)
    keep = length > 0
    start, end, d, length, feed = start[keep], end[keep], d[keep], length[keep], feed[keep].copy()
    unit = d / length[:, None]
    share = np.maximum(np.abs(unit), 1e-9)
    speeds = np.array([TOP_SPEED, TOP_SPEED, lift_speed])
    accels = np.array([ACCELERATION, ACCELERATION, Z_ACCELERATION_AT_5 * max(1, lift_speed / 5)])
    nominal = np.minimum(np.maximum(feed, 0.1), (speeds / share).min(axis=1))
    accel = (accels / share).min(axis=1)
    lifts = np.abs(unit[:, 2]) > 0.5
    n = len(length)
    corner = np.zeros(n + 1)
    for i in range(1, n):
        if lifts[i] or lifts[i - 1]:
            continue
        cosine = -float(unit[i - 1] @ unit[i])
        limit = min(nominal[i - 1], nominal[i])
        if cosine > 0.9999:
            continue
        if cosine < -0.9999:
            corner[i] = limit
            continue
        half_sine = math.sqrt(0.5 * (1 - cosine))
        a = min(accel[i - 1], accel[i])
        speed = math.sqrt(a * JUNCTION * half_sine / (1 - half_sine))
        if cosine < -0.5:
            speed = min(speed, math.sqrt(a * min(length[i - 1], length[i]) / (2 * math.sqrt(0.5 * (1 + cosine)))))
        corner[i] = min(speed, limit)
    # The board must always be able to stop within the moves it knows of.
    for i in range(n - 1, 0, -1):
        corner[i] = min(corner[i], math.sqrt(corner[i + 1] ** 2 + 2 * accel[i] * length[i]))
    run = np.concatenate([[0], np.cumsum(accel * length)])
    ahead = np.minimum(np.arange(n + 1) + WINDOW, n)
    corner = np.minimum(corner, np.sqrt(2 * np.maximum(run[ahead] - run, 0)))
    for i in range(n):
        corner[i + 1] = min(corner[i + 1], math.sqrt(corner[i] ** 2 + 2 * accel[i] * length[i]))
    entry, exit_ = corner[:-1], corner[1:]
    top = np.minimum(nominal, np.sqrt(accel * length + (entry ** 2 + exit_ ** 2) / 2))
    ramps = (2 * top ** 2 - entry ** 2 - exit_ ** 2) / (2 * accel)
    seconds = (2 * top - entry - exit_) / accel + np.maximum(0, length - ramps) / top
    return Motion(start, end, entry, exit_, top, accel, length, seconds, lifts)


# --- paper -----------------------------------------------------------------------------------------------------------

class Paper:
    """Height and squares of the page, from page.json; without it, flat at `flat` mm with squares along the axes."""

    def __init__(self, page: dict | None, flat: float = 0.0):
        self.nodes = None if page is None else np.array(page["nodes_mm"], float)
        self.terms = np.array([flat, 0, 0, 0, 0, 0.0])
        self.middle = np.zeros(2)
        if self.nodes is not None:
            p = self.nodes.reshape(-1, 3)
            self.middle = p[:, :2].mean(0)
            self.terms = np.linalg.lstsq(self._basis(p[:, :2]), p[:, 2], rcond=None)[0]
        self.corners = None if page is None else np.array(page["corners_mm"], float)
        self.margin = None if page is None or not page.get("margin_mm") else np.array(page["margin_mm"], float)

    def _basis(self, p: np.ndarray) -> np.ndarray:
        x, y = (p[:, 0] - self.middle[0]) / 100, (p[:, 1] - self.middle[1]) / 100
        return np.stack([np.ones_like(x), x, y, x * x, x * y, y * y], axis=1)

    def height(self, p: np.ndarray) -> np.ndarray:
        height = self._basis(p) @ self.terms
        if self.corners is not None:            # beside the page there is nothing to touch
            low, high = self.corners.min(0) - 3, self.corners.max(0) + 3
            height[((p < low) | (p > high)).any(axis=1)] = -50
        return height


def tooth(width: int, height: int, scale: float, seed: int = 4) -> np.ndarray:
    """The paper's surface as heights spread evenly from 0 to 1: grain of about a tenth of a millimetre, a little fibre."""
    rng = np.random.default_rng(seed)
    size = 1024
    noise = rng.standard_normal((size, size)).astype(np.float32)
    wrap = cv2.BORDER_WRAP
    def blurred(sx, sy):
        pad = 64
        big = cv2.copyMakeBorder(noise, pad, pad, pad, pad, wrap)
        out = cv2.GaussianBlur(big, (0, 0), sigmaX=max(0.3, sx * scale), sigmaY=max(0.3, sy * scale))[pad:-pad, pad:-pad]
        return out / out.std()
    grain = blurred(0.022, 0.022) + 0.5 * blurred(0.07, 0.014) + 0.45 * blurred(0.016, 0.06) + 0.45 * blurred(0.13, 0.13)
    order = np.empty(grain.size, np.float32)
    order[np.argsort(grain, axis=None)] = np.linspace(0, 1, grain.size, dtype=np.float32)
    tile = order.reshape(size, size)
    return np.tile(tile, (height // size + 1, width // size + 1))[:height, :width]


# --- the pencil ------------------------------------------------------------------------------------------------------

@dataclass
class Track:
    """The point on the paper, a few hundredths of a millimetre at a time."""
    at: np.ndarray
    force: np.ndarray
    step: np.ndarray                # mm slid since the sample before
    speed: np.ndarray
    clear: np.ndarray               # mm of air under the point, for travels
    move: np.ndarray
    flat: np.ndarray                # radius of the worn point
    turned: np.ndarray


def follow(motion: Motion, paper: Paper, offset: np.ndarray, z_offset: float, pencil: Pencil, spacing: float = 0.03) -> Track:
    counts = np.maximum(1, np.ceil(motion.length / spacing)).astype(int)
    move = np.repeat(np.arange(len(counts)), counts)
    first = np.repeat(np.cumsum(counts) - counts, counts)
    share = (np.arange(len(move)) - first + 1) / counts[move]
    at = motion.start[move] + (motion.end - motion.start)[move] * share[:, None]
    gone = share * motion.length[move]
    a = motion.accel[move]
    speed = np.sqrt(np.minimum(np.minimum(motion.entry[move] ** 2 + 2 * a * gone, motion.exit[move] ** 2 + 2 * a * (motion.length[move] - gone)),
                               motion.top[move] ** 2))
    tip = at[:, :2] + offset
    deep = paper.height(tip) + z_offset - at[:, 2]
    # The springs' force, less or more what friction holds: it lags when the pen is pressed and when it is let go.
    force, held = np.zeros(len(deep)), 0.0
    raw = pencil.stiffness * deep
    k = pencil.friction
    place, dragged = tip.copy(), tip[0].copy()
    for i in range(len(raw)):
        if deep[i] <= 0:
            held, dragged = 0.0, tip[i]
            continue
        held = min(max(held, raw[i] - k), raw[i] + k)
        force[i] = max(0.0, held)
        away = tip[i] - dragged
        far = math.hypot(away[0], away[1])
        if far > pencil.play:
            dragged = tip[i] - away * (pencil.play / far)
        place[i] = dragged
    place[deep <= 0] = tip[deep <= 0]
    step = np.concatenate([[0], np.linalg.norm(np.diff(place, axis=0), axis=1)])
    step[force <= 0] = 0
    lost = np.cumsum(force * step) * pencil.wear
    slope = math.tan(math.radians(11))
    flat = np.cbrt(pencil.flat ** 3 + 3 * lost * slope / math.pi)
    turned = np.cumsum(step) / 1000 * pencil.turn
    return Track(place, force, step, speed, -deep, move, flat, turned)


def draw(track: Track, box: tuple[float, float, float, float], scale: float, pencil: Pencil) -> np.ndarray:
    """Graphite on the paper in `box` (x, y, width, height in mm) as a share of the darkest, `scale` pixels to the mm."""
    width, height = int(round(box[2] * scale)), int(round(box[3] * scale))
    surface = tooth(width, height, scale)
    laid = np.zeros((height, width), np.float32)
    room = 1.2
    on = (track.force > 0) & (track.at[:, 0] > box[0] - room) & (track.at[:, 0] < box[0] + box[2] + room) \
        & (track.at[:, 1] > box[1] - room) & (track.at[:, 1] < box[1] + box[3] + room)
    index = np.flatnonzero(on)
    # A point set down without moving still leaves a mark.
    pressed = np.concatenate([[0], np.maximum(0, np.diff(track.force))])
    for i in index:
        force = track.force[i]
        # The harder it is pressed, the more of the point's rounded edge touches.
        reach = track.flat[i] * 0.72 + 0.085 * math.sqrt(force)
        long, short = reach * 1.12, reach * 0.9
        cx, cy = (track.at[i, 0] - box[0]) * scale - 0.5, (track.at[i, 1] - box[1]) * scale - 0.5
        r = int(math.ceil((long + 0.03) * scale)) + 1
        x0, x1, y0, y1 = max(0, int(cx) - r), min(width, int(cx) + r + 2), max(0, int(cy) - r), min(height, int(cy) + r + 2)
        if x0 >= x1 or y0 >= y1:
            continue
        x, y = (np.arange(x0, x1) - cx) / scale, (np.arange(y0, y1) - cy)[:, None] / scale
        c, s = math.cos(track.turned[i]), math.sin(track.turned[i])
        far = np.sqrt(((x * c + y * s) / long) ** 2 + ((y * c - x * s) / short) ** 2)
        press = np.clip((1 - far) / 0.35, 0, 1)
        # Only what stands higher than the lead sinks is touched; hills take more than the slopes beside them.
        sinks = 0.34 + 0.72 * (1 - math.exp(-1.5 * force))
        touch = np.clip((surface[y0:y1, x0:x1] - (1 - sinks * press)) / 0.62, 0, 1) * (press > 0)
        amount = (track.step[i] + 0.35 * pressed[i]) / (2 * reach) * (0.5 + 2.4 * force) * pencil.softness
        laid[y0:y1, x0:x1] += (touch * amount).astype(np.float32)
    return 1 - np.exp(-laid)


PAPER, LINE, RED, GRAPHITE = (np.array(c, np.float32) for c in ((238, 243, 244), (214, 186, 170), (150, 140, 226), (62, 58, 57)))


def picture(graphite: np.ndarray, box, scale: float, paper: Paper, pencil: Pencil) -> np.ndarray:
    height, width = graphite.shape
    image = np.empty((height, width, 3), np.float32)
    image[:] = PAPER
    image += cv2.GaussianBlur(np.random.default_rng(9).standard_normal((height, width)).astype(np.float32), (0, 0), 0.05 * scale)[..., None] * 0.05 * scale * 4
    def lines(paths, colour, thick):
        mask = np.zeros((height, width), np.uint8)
        for path in paths:
            p = ((np.asarray(path)[:, :2] - [box[0], box[1]]) * scale * 16).round().astype(np.int32)
            cv2.polylines(mask, [p.reshape(-1, 1, 2)], False, 255, max(1, int(round(thick * scale))), cv2.LINE_AA, 4)
        share = cv2.GaussianBlur(mask.astype(np.float32) / 255, (0, 0), 0.03 * scale)[..., None] * 0.85
        image[:] = image * (1 - share) + colour * share
    if paper.nodes is not None:
        lines(list(paper.nodes) + list(paper.nodes.transpose(1, 0, 2)), LINE, 0.16)
        if paper.margin is not None:
            up = paper.nodes[-1, 0, :2] - paper.nodes[0, 0, :2]
            lines([[paper.margin - up, paper.margin + up]], RED, 0.22)
    else:
        x, y = np.arange(0, 260, 5.0), np.arange(0, 260, 5.0)
        lines([[(a, 0), (a, 255)] for a in x] + [[(0, b), (255, b)] for b in y], LINE, 0.16)
    share = (graphite * pencil.lead / 0.76)[..., None]
    image = image * (1 - share) + GRAPHITE * share
    return np.clip(image, 0, 255).astype(np.uint8)


# --- numbers ---------------------------------------------------------------------------------------------------------

def statistics(job: Job, motion: Motion, track: Track, planned: list[np.ndarray] | None, lift_speed: float) -> dict:
    down = track.force > 0
    landings = int(np.count_nonzero(down[1:] & ~down[:-1]))
    seconds = float(motion.seconds.sum() + sum(job.pauses.values()))
    travel = ~down & (np.abs(motion.end - motion.start)[track.move, :2].sum(axis=1) > 0)
    # Lines the board needs in the busiest tenth of a second: each takes about 3 ms on the wire at 115200 baud.
    ends = np.cumsum(motion.seconds)
    busiest = int((np.searchsorted(ends, ends + 0.1) - np.arange(len(ends))).max())
    slopes = (motion.end - motion.start)[:, 2] / motion.length * motion.top
    jumps = np.abs(np.diff(slopes))[~(motion.lifts[1:] | motion.lifts[:-1])]
    out = {"minutes": round(seconds / 60, 2), "lines": job.lines, "longest_line": job.longest, "touches": landings,
           "written_mm": round(float(track.step.sum())), "force_N": [round(float(v), 2) for v in np.percentile(track.force[down & (track.step > 0)], [1, 10, 50, 90, 99])],
           "deepest_mm": round(float(-track.clear.min()), 2), "busiest_100ms_lines": busiest,
           "z_speed_jump_mm_s": round(float(jumps.max(initial=0)), 2), "flat_at_end_mm": round(float(track.flat[-1]), 3),
           "writing_speed_mm_s": [round(float(v)) for v in np.percentile(track.speed[down & (track.step > 0)], [10, 50, 90])]}
    out["seconds_in"] = {"lifts": round(float(motion.seconds[motion.lifts].sum())), "pauses": round(sum(job.pauses.values())),
                         "writing": round(float(motion.seconds[~motion.lifts & (np.bincount(track.move, down) > 0)].sum()))}
    out["seconds_in"]["travel"] = round(seconds - sum(out["seconds_in"].values()))
    if travel.any():
        # Between two marks the point has to clear the paper: the highest point of each way over.
        ways = np.cumsum(down[1:] & ~down[:-1])
        ways = np.concatenate([[0], ways])[~down]
        tops = np.zeros(ways.max() + 1)
        np.maximum.at(tops, ways, track.clear[~down])
        out["lowest_hop_mm"] = round(float(tops[1:-1].min()), 2) if len(tops) > 2 else None
    if planned:
        from scipy.spatial import cKDTree
        def dense(p):
            d = np.linalg.norm(np.diff(p, axis=0), axis=1)
            s = np.concatenate([[0], np.cumsum(d)])
            t = np.arange(0, s[-1] + 0.05, 0.05)
            return np.stack([np.interp(t, s, p[:, 0]), np.interp(t, s, p[:, 1])], axis=1)
        ink = np.concatenate([dense(p) for p in planned])
        marks = track.at[down]
        there, back = cKDTree(ink).query(marks)[0], cKDTree(marks).query(ink)[0]
        out["off_ink_mm"] = {"mean": round(float(there.mean()), 3), "p95": round(float(np.percentile(there, 95)), 3), "max": round(float(there.max()), 2),
                             "left_out_p95": round(float(np.percentile(back, 95)), 3), "left_out_max": round(float(back.max()), 2)}
    return out


def load(path: Path | None, beside: Path) -> dict | None:
    path = path or beside
    return json.loads(path.read_text()) if path.exists() else None


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("gcode", type=Path)
    p.add_argument("--page", type=Path, help="page.json of the job")
    p.add_argument("--settings", type=Path, help="settings.json: offsets of the pen")
    p.add_argument("--out", type=Path)
    p.add_argument("--crop", help="x,y,width,height on the bed in mm")
    p.add_argument("--dpi", type=float, default=600)
    p.add_argument("--photo", type=float, metavar="PX_PER_MM", help="soften to what a camera with that many pixels to the mm would see")
    p.add_argument("--higher", type=float, default=0, metavar="MM", help="the paper is that much higher than the job believes")
    p.add_argument("--z-speed", type=float, help="top speed of Z, mm/s; by default lift_speed of the settings")
    p.add_argument("--flat", type=float, help="radius of the point's flat at the start, mm")
    p.add_argument("--stats", action="store_true")
    a = p.parse_args()
    folder = a.gcode.parent
    settings = load(a.settings, folder / "settings.json") or {}
    paper = Paper(load(a.page, folder / "page.json"))
    paper.terms[0] += a.higher
    pencil = Pencil()
    if a.flat:
        pencil.flat = a.flat
    job = read(a.gcode)
    speed = a.z_speed or settings.get("lift_speed", 5.0)
    motion = plan(job, speed)
    offset = np.array([settings.get("pen_offset_x", 0.0), settings.get("pen_offset_y", 0.0)])
    track = follow(motion, paper, offset, settings.get("z_offset", 0.0), pencil)
    planned = load(None, folder / "strokes.json")
    if planned:
        planned = [np.array(s, float)[:, :2] for w in planned["words"] for s in w["strokes"] if len(s) > 1]
    print(json.dumps(statistics(job, motion, track, planned, speed)))
    if a.out is None:
        return
    scale = a.dpi / 25.4
    if a.crop:
        box = tuple(float(v) for v in a.crop.split(","))
    else:
        marks = track.at[track.force > 0]
        low, high = marks.min(0) - 6, marks.max(0) + 6
        box = (low[0], low[1], high[0] - low[0], high[1] - low[1])
    image = picture(draw(track, box, scale, pencil), box, scale, paper, pencil)
    if a.photo:
        soft = cv2.GaussianBlur(image, (0, 0), 0.45 * scale / a.photo)
        image = cv2.resize(soft, None, fx=a.photo / scale, fy=a.photo / scale, interpolation=cv2.INTER_AREA)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(a.out), image)


if __name__ == "__main__":
    main()
