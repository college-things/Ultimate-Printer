"""A photo as a pen drawing: outlines of what stands against something else, and hatching that is closer where it is darker.

A pen knows no grey. Every tone is made of lines of one width, so a photo is taken apart into a few layers of parallel
lines; each layer is drawn only where the picture is darker than its own step. The lines follow the shape they lie on:
level in the sky, along the slope on the ground."""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
from scipy import ndimage

from . import station

PX = 8.0                        # picture points per mm of paper
SPACING = 0.62                  # mm between neighbouring lines where every layer is drawn; a gel pen's line is about 0.4
SHORTEST = 1.2                  # mm; shorter bits look like dirt
DRAW_FEED, TRAVEL_FEED = 2100, 6000


def tones(image: np.ndarray, width_mm: float) -> tuple[np.ndarray, np.ndarray]:
    """How dark the picture is, 0 to 1 over its own range, and which of it is sky: what is bluer than it is green."""
    size = int(width_mm * PX), int(width_mm * PX * image.shape[0] / image.shape[1])
    image = cv2.resize(image, size, interpolation=cv2.INTER_CUBIC).astype(np.float32)
    b, g, r = (cv2.GaussianBlur(image[..., i], (0, 0), 0.22 * PX) for i in range(3))
    # The first clearly green point from above is the ground; a white cloud is not green.
    top = np.array([np.argmax(np.r_[(g[:, x] > b[:, x] + 25) & (np.arange(size[1]) > size[1] * 0.3), True]) for x in range(size[0])], float)
    top = ndimage.gaussian_filter1d(ndimage.median_filter(top, int(3 * PX)), 0.8 * PX)
    sky = np.arange(size[1])[:, None] < top[None, :]
    light = 0.15 * b + 0.55 * g + 0.30 * r
    dark = np.zeros_like(light)
    for part in (sky, ~sky):                              # each has its own range, or a bright field would stay white
        if part.sum() > 100:
            low, high = np.percentile(light[part], (3, 97))
            dark[part] = np.clip((high - light[part]) / max(high - low, 1), 0, 1)
    # A cloud is told by its colour: it is whiter than the clear sky beside it at the same height, however bright that is.
    white = (r + 1) / (b + 1)
    clear = np.array([np.percentile(row[on], 25) if on.sum() > 20 else np.nan for row, on in zip(white, sky)])
    known = np.flatnonzero(~np.isnan(clear))
    if len(known):
        clear = ndimage.gaussian_filter1d(np.interp(np.arange(size[1]), known, clear[known]), 4 * PX)
        cloud = np.clip((white - clear[:, None] - 0.07) / 0.33, 0, 1)
        dark = np.where(sky, np.clip(0.3 + 0.55 * dark, 0, 1) * (1 - cloud) ** 1.3, dark)
    return dark, top


def _runs(points: np.ndarray, on: np.ndarray, rng) -> list[np.ndarray]:
    """The pieces of a line where it is to be drawn, their ends a little uneven, as a hand leaves them."""
    on = ndimage.binary_opening(ndimage.binary_closing(on, iterations=int(0.5 * PX)), iterations=max(1, int(0.3 * PX)))
    label, count = ndimage.label(on)
    out = []
    for i in range(1, count + 1):
        at = np.flatnonzero(label == i)
        a, b = at[0] + int(rng.uniform(0, 0.6) * PX), at[-1] - int(rng.uniform(0, 0.6) * PX)
        if b - a >= SHORTEST * PX:
            out.append(points[a:b + 1])
    return out


def strokes(image: np.ndarray, width_mm: float, seed: int = 1) -> tuple[list[np.ndarray], tuple[float, float]]:
    """The drawing as lines in mm from the picture's upper left corner, and its size."""
    rng = np.random.default_rng(seed)
    dark, top = tones(image, width_mm)
    high, wide = dark.shape
    x = np.arange(wide, dtype=float)
    dark[int(0.86 * high):] = np.minimum(dark[int(0.86 * high):], 0.55)            # room for the blades of grass
    lines: list[np.ndarray] = []

    def hatch(rows: np.ndarray, shape, inside, steps: tuple) -> None:
        for n, start in enumerate(rows):
            # Lines 0, 4, 8 are the first layer, 2 and 6 the second, the odd ones the last two.
            step = steps[{0: 0, 2: 1, 1: 2, 3: 3}[n % 4]]
            wave = ndimage.gaussian_filter1d(rng.normal(0, 1, wide), 6 * PX) * PX * 0.9
            y = shape(start) + wave
            ok = (y >= 0) & (y <= high - 1) & inside(y)
            tone = ndimage.map_coordinates(dark, [np.clip(y, 0, high - 1), x], order=1)
            lines.extend(_runs(np.c_[x, y], ok & (tone > step), rng))

    pitch = SPACING * PX
    hatch(np.arange(pitch / 2, top.max(), pitch), lambda s: np.full(wide, s), lambda y: y < top - 0.5 * PX, (0.2, 0.36, 0.62, 0.8))
    # On the ground the lines start along the crest and lie flatter and flatter towards the lower edge.
    flat = high - 1.0
    def ground(s):
        t = s ** 0.9
        return top * (1 - t) + flat * t
    count = int((flat - top.min()) / pitch)
    hatch(np.linspace(0.012, 1, count), ground, lambda y: y > top + 0.4 * PX, (0.1, 0.36, 0.6, 0.8))
    lines.append(np.c_[x, top])                           # the crest
    # Clouds have soft edges: only the clear ones are outlined.
    soft = cv2.GaussianBlur(dark, (0, 0), 0.4 * PX)
    slope = np.hypot(*np.gradient(soft))
    sky = np.where(np.arange(high)[:, None] < top[None, :] - 0.6 * PX, soft, 1.0)
    for contour in cv2.findContours((sky < 0.17).astype(np.uint8), cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)[0]:
        c = contour[:, 0].astype(float)
        if len(c) < 4 * PX:
            continue
        c = ndimage.gaussian_filter1d(c, 0.25 * PX, axis=0, mode="wrap")
        edge = (c > 2).all(axis=1) & (c[:, 0] < wide - 3) & (c[:, 1] < np.interp(c[:, 0], x, top) - 1.2 * PX)
        firm = ndimage.map_coordinates(slope, [c[:, 1], c[:, 0]], order=1) > 0.018
        lines.extend(_runs(c, edge & firm, rng))
    # Blades of grass in front, where the eye is near enough to see them.
    for _ in range(int(wide / PX * 2.6)):
        a = np.array([rng.uniform(2, wide - 6), high * rng.uniform(0.87, 0.995)])
        tall, lean = rng.uniform(1.0, 2.2) * PX, rng.normal(0.15, 0.25)
        t = np.linspace(0, 1, 6)
        blade = np.c_[a[0] + lean * tall * t ** 2, a[1] - tall * t]
        if (blade > 0).all() and (blade[:, 0] < wide - 1).all():
            lines.append(blade)
    thin = [cv2.approxPolyDP(line.astype(np.float32)[:, None], 0.05 * PX, False)[:, 0] / PX for line in lines]
    return in_order([t for t in thin if len(t) > 1]), (wide / PX, high / PX)


def in_order(lines: list[np.ndarray]) -> list[np.ndarray]:
    """The nearest end comes next, so the pen flies little."""
    left, at, out = list(lines), np.zeros(2), []
    while left:
        ends = np.array([[line[0], line[-1]] for line in left])
        i, end = np.unravel_index(np.hypot(*(ends - at).transpose(2, 0, 1)).argmin(), (len(left), 2))
        line = left.pop(int(i))
        out.append(line[::-1] if end else line)
        at = out[-1][-1]
    return out


def program(lines: list[np.ndarray], corners_mm: np.ndarray, at: tuple[float, float], heights: np.ndarray, pen: station.Pen) -> list[str]:
    """G-code for a drawing with its corner `at` mm right of and below the page's, turned as the page is. `heights` are
    x, y, mm of the paper."""
    corners = np.asarray(corners_mm, float)
    right = (corners[1] - corners[0]) / np.linalg.norm(corners[1] - corners[0])
    turn = np.array([right, [-right[1], right[0]]])
    plane = np.linalg.lstsq(np.c_[heights[:, :2], np.ones(len(heights))], heights[:, 2], rcond=None)[0]
    paper = lambda p: np.c_[p, np.ones(len(p))] @ plane
    out = ["G90", f"G1 Z{pen.up(float(heights[:, 2].max())) + 1:.2f} F600"]
    last = None
    for line in lines:
        there = corners[0] + (line + at) @ turn
        sent, high = station._to_machine(there, pen), paper(there)
        near = last is not None and np.hypot(*(there[0] - last)) < 12
        up = pen.touch(float(high.max())) + (pen.hop_mm if near else pen.lift_mm)
        if last is not None:
            out.append(f"G1 Z{up:.2f} F600")
        out += [f"G0 X{sent[0][0]:.2f} Y{sent[0][1]:.2f} F{TRAVEL_FEED}", f"G1 Z{pen.down(high[0]):.2f} F600"]
        out += [f"G1 X{p[0]:.2f} Y{p[1]:.2f} Z{pen.down(h):.2f}" + (f" F{DRAW_FEED}" if i == 0 else "") for i, (p, h) in enumerate(zip(sent[1:], high[1:]))]
        last = there[-1]
    return out + [f"G1 Z{pen.up(float(heights[:, 2].max())) + 1:.2f} F600", "M400"]


def picture(lines: list[np.ndarray], size: tuple[float, float], line_mm: float = 0.4, scale: float = 12) -> np.ndarray:
    """What the paper will look like."""
    page = np.full((int(size[1] * scale) + 20, int(size[0] * scale) + 20, 3), 250, np.uint8)
    for line in lines:
        cv2.polylines(page, [((line * scale + 10) * 8).round().astype(np.int32)], False, (70, 62, 60), max(1, round(line_mm * scale)), cv2.LINE_AA, 3)
    return page


def prepare(image_path: Path, folder: Path, width_mm: float = 118.0, at: tuple[float, float] = (6.0, 12.0), seed: int = 1,
            photo_path: Path | None = None, touches: list | None = None) -> dict:
    """MOVES unless a photo is given. A picture to checked G-code for the page on the bed, with a preview."""
    image = cv2.imread(str(image_path))
    if image is None:
        raise ValueError(f"{image_path} is not a picture")
    folder.mkdir(parents=True, exist_ok=True)
    pen = station.Pen.load()
    page = station.find_page(folder, photo_path)
    heights = station.level(page["corners_mm"], touches or [(0, 0, pen.touched_mm if pen.touched_mm is not None else page["height_mm"])])
    lines, size = strokes(image, width_mm, seed)
    code = program(lines, page["corners_mm"], at, heights, pen)
    (folder / "job.gcode").write_text("\n".join(code) + "\n")
    station.check(folder / "job.gcode")
    cv2.imwrite(str(folder / "preview.jpg"), picture(lines, size))
    drawn = float(sum(np.hypot(*np.diff(line, axis=0).T).sum() for line in lines))
    report = {"lines": len(lines), "drawn_m": round(drawn / 1000, 1), "size_mm": [round(v) for v in size],
              "minutes": round((drawn / (DRAW_FEED / 60) + len(lines) * 0.75) / 60, 1)}
    (folder / "report.json").write_text(json.dumps(report))
    return report
