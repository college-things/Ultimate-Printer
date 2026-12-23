"""What lies on the bed: nothing, a page, a hand or something that cannot be told.

`look` answers for one photo from the phone over the bed. A small network (models/seeing.onnx, run by OpenCV on the
processor) says what each square millimetre of the bed is. Everything that has to be measured is measured on the photo
itself: the page's sides, the printed lines, the rows with writing. The two check each other, and where they disagree the
answer is `unsure`: a page wrongly doubted costs a second, a hand taken for a page may cost a finger.

The network was trained on made-up scenes only, pages and hands laid on photos of the empty bed; tools/seeing has the
scripts.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from .bed import Plate
from .registration import Camera, apply_homography

MODEL = Path(__file__).resolve().parent.parent / "models" / "seeing.onnx"
X0, Y0, SIZE = -24.0, -32.0, 288           # the part of the bed that is looked at, mm; the network knows no other
FINE = 4                                   # px/mm of the view on which things are measured
BACKGROUND, BARE, PAGE, OTHER, STRAP, HAND = range(6)
SQUARE = 5.0                               # squared paper, mm

DARK = 14                                  # brightest tenth of the plate, 0...255, below which nothing can be told
DIM = 50                                   # below this only a hand or a bare plate is believed; anything else is called dark
HAND_AREA, HAND_HINT = 90.0, 18.0          # mm2 over the plate: a hand for sure, and too much to call a page
HAND_BESIDE = 200.0                        # mm2 at the plate's edge or beside it
COVERED = 40.0                             # mm2 of the plate that may be hidden by neither paper nor strap
SMALLEST_SIDE = 90.0
PATCH, ROOM = 48, 28                       # half millimetres: patches of old writing, and how far each is looked for
SQUARER = 0.8                              # a side held square must keep this share of the edge under it
LEAD = 0.065                               # how much better the best place must fit than any other, for the same page
INK_AREA = 1.3                             # mm2 of ink that make a row a written one


class Seen(dict):
    """The answer as the contract has it, with what `draw` and a later comparison need kept beside it."""
    detail: "Detail | None" = None


@dataclass
class Detail:
    camera: Camera
    outline: np.ndarray | None = None      # the page's corners where they appear, on the plate's plane, mm
    masks: dict = field(default_factory=dict)   # hand, strap: pictures of the view, 1 px/mm
    ink: np.ndarray | None = None          # ink on the page, 2 px/mm, in the page's own frame
    hidden: np.ndarray | None = None       # parts of the page under straps, same frame
    pitch: float | None = None             # printed lines, as they appear
    height: float | None = None            # of the paper above the plate; only squared paper tells
    rows: np.ndarray | None = None         # rows with writing, from the top
    why: str = ""                          # why it is unsure


_net = None
_lock = threading.Lock()


def _classes(view: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """For each square millimetre: how likely each class is, and how likely the page reaches there under what covers it."""
    global _net
    x = view.astype(np.float32) / 255
    x *= min(12.0, 0.45 / max(1e-3, float(x.mean())))
    down, across = np.mgrid[:SIZE, :SIZE].astype(np.float32) / SIZE - 0.5
    x = np.concatenate([np.clip(x, 0, 3) - 0.45, across[..., None], down[..., None]], axis=-1)
    with _lock:
        if _net is None:
            _net = cv2.dnn.readNetFromONNX(str(MODEL))
        _net.setInput(x.transpose(2, 0, 1)[None])
        out = _net.forward()[0].astype(np.float32)
    odds = np.exp(out[:6] - out[:6].max(axis=0))
    return odds / odds.sum(axis=0), 1 / (1 + np.exp(-np.clip(out[6], -30, 30)))


def _view(photo: np.ndarray, camera: Camera) -> tuple[np.ndarray, np.ndarray]:
    """The bed from above at FINE px/mm, and which of it the photo shows."""
    per_mm = float(np.sqrt(abs(np.linalg.det(np.linalg.inv(camera.to_bed)[:2, :2]))))
    shrink = 1
    while per_mm / shrink > 1.6 * FINE:
        shrink *= 2
    small = photo if shrink == 1 else cv2.resize(photo, None, fx=1 / shrink, fy=1 / shrink, interpolation=cv2.INTER_AREA)
    back = np.array([[shrink, 0, (shrink - 1) / 2], [0, shrink, (shrink - 1) / 2], [0, 0, 1.0]])
    to_view = np.array([[FINE, 0, -X0 * FINE - 0.5], [0, FINE, -Y0 * FINE - 0.5], [0, 0, 1.0]])
    m, size = to_view @ camera.to_bed @ back, (SIZE * FINE, SIZE * FINE)
    fine = cv2.warpPerspective(small, m, size, flags=cv2.INTER_LINEAR)
    shown = cv2.warpPerspective(np.full(small.shape[:2], 255, np.uint8), m, size, flags=cv2.INTER_NEAREST) > 0
    return fine, cv2.erode(shown.astype(np.uint8), np.ones((5, 5))).astype(bool)


def _bed(pixels, scale: float) -> np.ndarray:
    return (np.asarray(pixels, float) + 0.5) / scale + [X0, Y0]


def _pixels(bed, scale: float) -> np.ndarray:
    return (np.asarray(bed, float) - [X0, Y0]) * scale - 0.5


def _biggest(mask: np.ndarray) -> tuple[np.ndarray, float]:
    count, marks, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    if count < 2:
        return np.zeros_like(mask, bool), 0.0
    best = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    return marks == best, float(stats[best, cv2.CC_STAT_AREA])


def _sheet(whole: np.ndarray, mask: np.ndarray) -> np.ndarray | None:
    """The rectangle that holds the most of the page and the least of the rest, corners in bed mm, clockwise from the back left.
    A dent or a bulge in what the network says moves it little."""
    points = cv2.findNonZero(mask.astype(np.uint8))
    if points is None:
        return None
    (cx, cy), _, first = cv2.minAreaRect(points)
    first = (first + 45) % 90 - 45
    votes = (whole - 0.5).astype(np.float32)
    n, middle = SIZE + 120, (SIZE + 119) / 2

    def fit(angle: float):
        m = cv2.getRotationMatrix2D((cx, cy), angle, 1)
        m[:, 2] += [middle - cx, middle - cy]
        laid = cv2.warpAffine(votes, m, (n, n), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=-0.5)
        shape = cv2.warpAffine(mask.astype(np.uint8), m, (n, n), flags=cv2.INTER_NEAREST).any(axis=1)
        top, bottom = int(shape.argmax()), n - int(shape[::-1].argmax())
        left = right = 0
        for _ in range(12):
            before = top, bottom, left, right
            left, right, _ = _stretch(laid[top:bottom].sum(axis=0))
            top, bottom, score = _stretch(laid[:, left:right].sum(axis=1))
            if before == (top, bottom, left, right):
                break
        return score, angle, (left, top, right, bottom), m

    best = max((fit(first + a) for a in np.arange(-12, 12.1, 2)), key=lambda f: f[0])
    for step in (1.0, 0.5, 0.25):
        best = max([best, fit(best[1] - step), fit(best[1] + step)], key=lambda f: f[0])
    _, _, (left, top, right, bottom), m = best
    if right - left < 20 or bottom - top < 20:
        return None
    corners = np.array([[left, top], [right, top], [right, bottom], [left, bottom]], float) - 0.5
    corners = _bed((corners - m[:, 2]) @ np.linalg.inv(m[:, :2]).T, 1)
    return corners


def _stretch(votes: np.ndarray) -> tuple[int, int, float]:
    """Where the unbroken run with the greatest sum begins and ends."""
    total = np.concatenate([[0.0], np.cumsum(votes, dtype=np.float64)])
    gain = total - np.minimum.accumulate(total)
    end = int(gain.argmax())
    return int(total[:end + 1].argmin()), end, float(gain[end])


def _sharpen(gray: np.ndarray, corners: np.ndarray, covered: np.ndarray) -> np.ndarray:
    """The network's sides are good to about a millimetre. The paper's own edge on the photo is better, where there is one."""
    sides, seen, found = [], [], []
    for i in range(4):
        a, b = corners[i], corners[(i + 1) % 4]
        long = float(np.linalg.norm(b - a))
        way = (b - a) / long
        out = np.array([way[1], -way[0]])                                    # corners run clockwise, so this points away
        along, across = np.linspace(0.08, 0.92, 90) * long, np.arange(-3, 3.01, 0.25)
        places = a + along[:, None, None] * way + across[None, :, None] * out
        at = _pixels(places, FINE).astype(np.float32)
        strip = cv2.remap(gray, at[..., 0], at[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        hidden = cv2.remap(covered, *_pixels(places, 1).astype(np.float32).transpose(2, 0, 1), cv2.INTER_NEAREST).any(axis=1)
        step = np.abs(np.gradient(cv2.GaussianBlur(strip, (0, 0), 1.0), axis=1)) * np.exp(-0.5 * (across / 1.3) ** 2)
        best = step.argmax(axis=1)
        clear = (step.max(axis=1) > 2.5 * np.median(step, axis=1) + 0.4) & ~hidden
        sides.append((a, way)); seen.append(False); found.append(None)
        if clear.sum() < 25:
            continue
        x, y = along[clear], across[best[clear]]
        found[-1] = x, y
        fit = np.polyfit(x, y, 1)
        near = np.ones(len(x), bool)
        for reach in (1.2, 0.7, 0.45):
            near = np.abs(y - np.polyval(fit, x)) < reach
            if near.sum() < 20:
                break
            fit = np.polyfit(x[near], y[near], 1)
        if near.sum() >= max(20, 0.5 * clear.sum()) and np.abs(np.polyval(fit, [0, long])).max() < 3:
            p, q = a + np.polyval(fit, 0) * out, b + np.polyval(fit, long) * out
            sides[-1] = (p, (q - p) / np.linalg.norm(q - p)); seen[-1] = True
    if 2 <= sum(seen) < 4:                                                   # a side with no edge to be seen is laid square to the others
        ways = np.array([np.linalg.matrix_power(np.array([[0, 1], [-1, 0]]), i) @ sides[i][1] for i in range(4) if seen[i]])
        if np.linalg.norm(ways.std(axis=0)) < 0.03:
            way = ways.mean(axis=0)
            for i in range(4):
                if not seen[i]:
                    sides[i] = ((corners[i] + corners[(i + 1) % 4]) / 2, np.linalg.matrix_power(np.array([[0, -1], [1, 0]]), i) @ way / np.linalg.norm(way))
    # A sheet is square, near enough. A side that runs otherwise than the rest and has no clear edge under it followed
    # something else: it is found again, held square. A page that bows keeps its slightly slanting sides.
    quarter = np.array([[0, 1], [-1, 0]])
    turn = np.array([np.linalg.matrix_power(quarter, i) @ sides[i][1] for i in range(4)])
    turn = np.arctan2(turn[:, 1], turn[:, 0])
    usual = float(np.median(turn))
    for i, marks in enumerate(found):
        if marks is None or abs(turn[i] - usual) < 0.01 or (np.abs(turn - usual) < 0.01).sum() < 2:
            continue
        x, y = marks                                                         # the marks lie along the side as it was
        a, b = corners[i], corners[(i + 1) % 4]
        long = float(np.linalg.norm(b - a))
        was = np.linalg.matrix_power(quarter, i) @ (b - a)
        level = y - (x - long / 2) * np.tan(usual - np.arctan2(was[1], was[0]))
        near = np.abs(level[:, None] - level[None]) < 0.45
        best = int(near.sum(axis=1).argmax())
        out = np.array([sides[i][1][1], -sides[i][1][0]])
        way = (b - a) / long
        kept = np.abs((a + x[:, None] * way + y[:, None] * np.array([way[1], -way[0]]) - sides[i][0]) @ out) < 0.45
        if near[best].sum() >= max(20, SQUARER * kept.sum()):
            way = np.linalg.matrix_power(quarter.T, i) @ [np.cos(usual), np.sin(usual)]
            sides[i] = ((a + b) / 2 + float(level[near[best]].mean()) * np.array([way[1], -way[0]]), way)
    fixed = []
    for i in range(4):
        (p, d), (q, e) = sides[i - 1], sides[i]
        fixed.append(p + d * np.linalg.solve(np.column_stack([d, -e]), q - p)[0])
    return np.array(fixed)


def _turned(corners: np.ndarray) -> float:
    """Degrees the page is turned from square, -45...45, clockwise as seen on the photo."""
    ways = np.roll(corners, -1, axis=0) - corners
    ways[1::2] = np.stack([ways[1::2, 1], -ways[1::2, 0]], axis=1)           # the upright sides, laid down
    ways[2:] *= -1
    total = ways.sum(axis=0)
    return float(np.degrees(np.arctan2(total[1], total[0])))


def _flat(fine: np.ndarray, corners: np.ndarray, scale: int, bright: bool = False) -> np.ndarray:
    """The page by itself, square, `scale` px to the mm of the bed."""
    wide = np.linalg.norm(corners[1] - corners[0]) / 2 + np.linalg.norm(corners[2] - corners[3]) / 2
    long = np.linalg.norm(corners[3] - corners[0]) / 2 + np.linalg.norm(corners[2] - corners[1]) / 2
    w, h = int(round(wide * scale)), int(round(long * scale))
    grid = np.array([[0, 0], [w, 0], [w, h], [0, h]], np.float32) - 0.5
    m = cv2.getPerspectiveTransform(_pixels(corners, FINE if not bright else 1).astype(np.float32), grid)
    return cv2.warpPerspective(fine, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def _period(strips: np.ndarray, scale: float, low: float, high: float) -> tuple[float, float]:
    """The step, mm, at which profiles taken side by side repeat, and how well they agree on it, 0...1. Writing also
    has a rhythm, but in each strip another; printed lines run on from one strip to the next, straight or a little askew."""
    if len(strips) < 4:
        return 0.0, 0.0
    n = strips.shape[1]
    waves = strips - cv2.blur(strips.astype(np.float32), (int(9 * scale) | 1, 1))
    bound = np.percentile(np.abs(waves), 98, axis=1, keepdims=True)
    waves = np.clip(waves, -bound, bound) * np.hanning(n)
    steps = np.geomspace(low, high, max(8, int(np.log(high / low) * n / scale / low * 12)))
    at = (np.arange(n) + 0.5) / scale
    parts = waves @ np.exp(-2j * np.pi * at[:, None] / steps)                # strips x steps
    aligned = np.abs(np.fft.fft(parts, 8 * len(strips), axis=0))             # any slant of the lines
    slants = np.abs(np.fft.fftfreq(8 * len(strips))) < 0.3
    joint = aligned[slants].max(axis=0)
    best = int(np.argmax(joint))
    fine = steps[best]
    if 0 < best < len(steps) - 1:                                            # the top of the peak between two samples
        l, m, r = joint[best - 1:best + 2]
        fine = float(np.exp(np.log(steps[best]) + 0.5 * (l - r) / min(-1e-9, l - 2 * m + r) * np.log(steps[1] / steps[0])))
    return float(fine), float(joint[best] / max(1e-9, np.abs(parts[:, best]).sum()))


def _phase(profile: np.ndarray, scale: float, step: float) -> float:
    """Where the first line of a set `step` apart lies, mm. The profile is high on the lines."""
    at = (np.arange(len(profile)) + 0.5) / scale
    turn = (profile - profile.mean()) @ np.exp(-2j * np.pi * at / step)
    return float((-np.angle(turn) / (2 * np.pi) * step) % step)


def _lined(faint: np.ndarray, step: float) -> float:
    """Whether lines `step` apart are printed: the share of places free of writing where a line can be seen. Rows of
    writing on plain paper keep the same distance, but between their words and beside them there is nothing."""
    h, w = faint.shape
    known = np.isfinite(faint).astype(np.float32)
    clean = np.where(known > 0, faint, 0).astype(np.float32)
    beside, wide, folds = int(1.75 * FINE), int(3 * FINE), int(round(step * FINE))
    hits, tries = [], []
    for x in range(int(3 * FINE), w - wide - int(3 * FINE) + 1, wide):
        weight = known[:, x:x + wide].sum(axis=1)
        row = np.where(weight > 0.6 * wide, clean[:, x:x + wide].sum(axis=1) / np.maximum(weight, 1), np.nan)
        row = np.convolve(row, np.ones(3) / 3, "same")
        centre, above, below = row[beside:-beside], row[:-2 * beside], row[2 * beside:]      # a line is thin, a row of writing is not
        good = np.isfinite(centre) & np.isfinite(above) & np.isfinite(below)
        line = good & (centre > above) & (centre > below)
        phase = np.floor(((np.arange(h - 2 * beside) / FINE) % step) / step * folds).astype(int).clip(0, folds - 1)
        hits.append(np.bincount(phase, line, folds)); tries.append(np.bincount(phase, good, folds))
    if not hits:
        return 0.0
    hits, tries = np.array(hits), np.array(tries)
    best, place = 0.0, np.arange(len(hits))
    for slant in np.linspace(-0.03, 0.03, 13):                               # the lines may run a little askew or shift
        shift = np.round(place * slant * wide).astype(int)
        columns = (np.arange(folds)[None] + shift[:, None]) % folds
        seen, asked = np.take_along_axis(hits, columns, 1).sum(axis=0), np.take_along_axis(tries, columns, 1).sum(axis=0)
        enough = asked > max(12, 0.35 * np.median(asked))
        if enough.any():
            best = max(best, float((seen[enough] / asked[enough]).max()))
    return best


def _paper(fine: np.ndarray, corners: np.ndarray, strap: np.ndarray) -> dict:
    """Printed lines and ink of the page."""
    flat = _flat(fine, corners, FINE)
    hidden = _flat(strap.astype(np.float32), corners, FINE, bright=True) > 0.3
    hidden = cv2.dilate((hidden | ~flat.any(axis=2)).astype(np.uint8), np.ones((5, 5))).astype(bool)
    gray = cv2.GaussianBlur(flat.max(axis=2) if flat.mean(axis=(0, 1)).min() * 2.5 < flat.mean(axis=(0, 1)).max() else cv2.cvtColor(flat, cv2.COLOR_BGR2GRAY), (0, 0), 0.6).astype(np.float32)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (int(2.4 * FINE) | 1,) * 2)
    ground = cv2.GaussianBlur(cv2.morphologyEx(gray, cv2.MORPH_CLOSE, kernel), (0, 0), FINE)
    dark = np.clip(1 - gray / np.maximum(ground, 4), 0, 1)
    h, w = dark.shape
    edge = int(3 * FINE)
    inside = np.zeros((h, w), bool); inside[edge:h - edge, edge:w - edge] = True
    noise = float(np.median(np.abs(dark[inside] - np.median(dark[inside]))))
    # Writing on the other side of the leaf shows through, much fainter than the ink of this side.
    level = max(0.2, 6 * noise)
    strong = dark[inside & ~hidden & (dark > level)]
    if len(strong) > 30 * FINE ** 2:
        level = max(level, 0.5 * float(np.median(strong)))
    ink = (dark > level) & inside & ~hidden

    # Printed lines are straight, long and thin; what remains of them is not writing.
    long, thin, wider = np.zeros((h, w), np.uint8), np.zeros((h, w), np.uint8), cv2.dilate(ink.astype(np.uint8), np.ones((2, 2)))
    slim = wider & ~cv2.morphologyEx(wider, cv2.MORPH_OPEN, np.ones((int(1.75 * FINE),) * 2, np.uint8))
    for shape in ((int(9 * FINE), 1), (1, int(9 * FINE))):
        long |= cv2.morphologyEx(wider, cv2.MORPH_OPEN, np.ones(shape, np.uint8))
        thin |= cv2.morphologyEx(slim, cv2.MORPH_OPEN, np.ones(shape, np.uint8))

    def without(lines: np.ndarray, speck: float, slim: int = 0) -> np.ndarray:
        _, marks, stats, _ = cv2.connectedComponentsWithStats((ink & ~cv2.dilate(lines, np.ones((3, 3))).astype(bool)).astype(np.uint8))
        big = stats[:, cv2.CC_STAT_AREA] >= speck * FINE ** 2; big[0] = False
        big &= stats[:, [cv2.CC_STAT_WIDTH, cv2.CC_STAT_HEIGHT]].min(axis=1) > slim
        return big[marks]

    writing = without(thin, 0.5, 3)                                          # not the crossings of squares, nor bits of a margin line

    # Lines are looked for beside the writing, and through it where they are long, in strips narrow enough for a page
    # that is a little curved.
    faint = np.where(cv2.dilate(without(long, 0.12).astype(np.uint8), np.ones((5, 5))).astype(bool) | hidden, np.nan, np.minimum(dark, 0.35))
    faint[~inside] = np.nan
    body = faint[edge:h - edge, edge:w - edge]

    def strips(field: np.ndarray, wide: int) -> np.ndarray:
        parts = [field[:, i:i + wide] for i in range(0, field.shape[1] - wide + 1, wide)]
        out = []
        for part in parts:
            known = np.isfinite(part)
            enough = known.sum(axis=1) > 0.2 * wide
            if enough.mean() < 0.55:
                continue
            row = np.where(known, part, 0).sum(axis=1) / np.maximum(known.sum(axis=1), 1)
            out.append(np.where(enough, row, row[enough].mean()))
        return np.array(out)

    down, across = strips(body, 10 * FINE), strips(body.T, 10 * FINE)
    result = {"kind": "plain", "pitch": None, "height": None, "writing": writing, "hidden": hidden, "flat": flat}
    step_down, clear_down = _period(down, FINE, 4.85, 5.5)
    step_across, clear_across = _period(across, FINE, 4.85, 5.5)
    result["clear"] = (round(step_down, 3), round(clear_down, 3), round(step_across, 3), round(clear_across, 3))
    if clear_down > 0.94 and clear_across > 0.58 and abs(step_down / step_across - 1) < 0.025 and 4.93 < step_down < 5.34:
        result.update(kind="squared", pitch=(step_down, step_across if clear_across > 0.9 else step_down))
    else:
        step, clear = _period(down, FINE, 5.6, 11.0)
        lined = _lined(faint, step) if clear > 0.7 else 0.0
        result["clear"] += (round(step, 2), round(clear, 2), round(lined, 2))
        if lined > 0.83:
            result.update(kind="ruled", pitch=(step, None))
    step = result["pitch"][0] if result["pitch"] else 8.0 if result["kind"] == "plain" else SQUARE
    first = (_phase(down.mean(axis=0), FINE, step) + 3) % step if result["pitch"] else 0.0
    # A row stands on its printed line; tails hang below it, so the row is taken a little lower than the line.
    tops = np.arange(first - step if first > 0.35 * step else first, h / FINE - 0.4 * step, step)
    amount = []
    for top in tops:
        a, b = int(max(0, (top + 0.12 * step) * FINE)), int(min(h, (top + 1.12 * step) * FINE))
        amount.append(writing[a:b].sum() / FINE ** 2 if b > a else 0.0)
    amount = np.array(amount)
    usual = np.median(amount[amount > INK_AREA]) if (amount > INK_AREA).any() else 0
    result["amount"], result["rows"] = amount, amount > max(INK_AREA, 0.1 * usual)
    return result


def written_share(rows: np.ndarray) -> float:
    """Share of the page's rows in use. One empty row between two lines of writing is their spacing, so it counts too."""
    rows = np.asarray(rows, bool)
    if not len(rows):
        return 0.0
    used = rows.copy()
    used[1:-1] |= rows[:-2] & rows[2:]
    return float(used.mean())


def _strange(flat: np.ndarray, aside: np.ndarray) -> float:
    """The biggest patch of the page, mm2, whose colour is not the paper's. A shadow changes the light and not the
    colour, a coloured lamp at one side changes the colour slowly; a finger does neither. `aside`: writing and straps."""
    small = cv2.resize(cv2.morphologyEx(flat, cv2.MORPH_CLOSE, np.ones((2 * FINE + 3,) * 2, np.uint8)), None, fx=1 / FINE, fy=1 / FINE, interpolation=cv2.INTER_AREA).astype(np.float32)
    away = cv2.resize(aside.astype(np.uint8), small.shape[1::-1], interpolation=cv2.INTER_NEAREST).astype(bool)
    small = cv2.GaussianBlur(small, (0, 0), 1.5) + 2
    away |= (small.sum(axis=2) < 45) | (small.min(axis=2) > 250)             # too dark or too bright to have a colour
    away[:4], away[-4:], away[:, :4], away[:, -4:] = True, True, True, True
    known = ~away
    if known.sum() < 100:
        return 0.0
    colour = small / small.sum(axis=2, keepdims=True)
    y, x = np.mgrid[:small.shape[0], :small.shape[1]]
    x, y = x / small.shape[1] - 0.5, y / small.shape[0] - 0.5
    terms = np.stack([np.ones_like(x), x, y, x * x, x * y, y * y], axis=-1)
    kept = known.copy()
    for _ in range(4):                                                       # the paper's own colour, and how it drifts
        fit = np.linalg.lstsq(terms[kept][::7], colour[kept][::7], rcond=None)[0]
        off = np.linalg.norm(colour - terms @ fit, axis=2)
        kept = known & (off < max(0.012, 1.5 * float(np.median(off[known]))))
        if kept.sum() < 0.3 * known.sum():
            break
    return _biggest((off > 0.045) & known)[1]


def _study(photo: np.ndarray, camera: Camera) -> Seen:
    fine, shown = _view(photo, camera)
    view = cv2.resize(fine, (SIZE, SIZE), interpolation=cv2.INTER_AREA)
    seen = cv2.resize(shown.astype(np.uint8), (SIZE, SIZE), interpolation=cv2.INTER_NEAREST).astype(bool)
    detail = Detail(camera)
    answer = Seen(sees="unsure", sure=0.0, kind=None, corners=None, written=0.0, turned=0.0, same_as_before=False)
    answer.detail = detail
    plate = Plate()
    y, x = np.mgrid[:SIZE, :SIZE] + 0.5
    x, y = x + X0, y + Y0
    right, front = plate.left_x + plate.size, plate.back_y + plate.size
    over = (x > plate.left_x) & (x < right) & (y > plate.back_y) & (y < front)

    light = float(np.percentile(view.max(axis=2)[over & seen], 90)) if (over & seen).any() else 0.0
    if light < DARK:
        answer.update(sees="dark", sure=round(float(np.clip(1.3 - 0.8 * light / DARK, 0.5, 1)), 2))
        return answer
    chance, whole = _classes(view)
    chance, whole = chance * seen, whole * seen
    hand = chance[HAND]
    near = (x > plate.left_x - 12) & (x < right + 12) & (y > plate.back_y) & (y < front + 14)
    detail.masks = {"hand": hand > 0.5, "strap": chance[STRAP] > 0.5}

    def doubt(why: str, sure: float = 0.5) -> Seen:
        detail.why = why
        answer.update(sees="dark" if light < DIM else "unsure", sure=round(float(sure), 2))
        return answer

    # Over the plate a fingertip counts. Beside it stand lamps and screens, so there it takes the size of a hand.
    above = over & (y < front - 2)
    blob, area = _biggest((hand > 0.5) & above)
    if area <= HAND_AREA:
        blob, beside = _biggest((hand > 0.5) & near)
        area = beside if beside > HAND_BESIDE else 0.0
    if area > HAND_AREA:
        answer.update(sees="hand", sure=round(float(hand[blob].mean()), 2))
        return answer
    hint = _biggest((hand > 0.2) & above)[1]
    if _biggest((hand > 0.2) & near)[1] > HAND_BESIDE:
        hint = HAND_AREA

    # The plate stays where it is. What hides a part of it and is no paper may be an arm the network has no name for. The
    # strip at the back is left out, the head is parked over it.
    foreign = ((chance[BACKGROUND] + hand > 0.5) & over & seen & (y > plate.back_y + 21)).astype(np.uint8)
    foreign = _biggest(cv2.morphologyEx(foreign, cv2.MORPH_OPEN, np.ones((7, 7), np.uint8)))[1]

    mask, size = _biggest(whole > 0.5)
    if size < 2500:
        bare = float(((chance[BARE] + chance[STRAP] > 0.5) & over).sum() / max(1, (over & seen).sum()))
        if hint > HAND_HINT:
            return doubt("something small lies on the plate")
        if foreign > COVERED:
            return doubt("something covers a part of the plate")
        if bare > 0.93 and _biggest((chance[OTHER] + chance[PAGE] > 0.5) & over)[1] < 600:
            answer.update(sees="empty", sure=round(min(bare, float(chance[BARE][over & seen & (chance[STRAP] < 0.5)].mean())), 2))
            return answer
        return doubt("neither a bare plate nor a page")

    corners = _sheet(whole, mask)
    if corners is None:
        return doubt("the page has no four sides")
    gray = cv2.cvtColor(fine, cv2.COLOR_BGR2GRAY).astype(np.float32)
    covered = ((chance[STRAP] > 0.3) | (hand > 0.2) | ~seen).astype(np.float32)
    corners = _sharpen(gray, _sharpen(gray, corners, covered), covered)
    detail.outline = corners
    paper = _paper(fine, corners, detail.masks["strap"])
    kind, height = paper["kind"], None
    lens = np.array(camera.centre)
    if kind == "squared":                                                    # squares seem bigger the higher they lie
        height = float(np.clip(camera.height_mm * (1 - SQUARE / np.mean(paper["pitch"])), 0, 15))
        detail.height = height
    detail.pitch, detail.rows = paper["pitch"] and paper["pitch"][0], paper["rows"]
    detail.ink, detail.hidden = _half(paper["writing"]), _half(paper["hidden"])
    page = lens + (corners - lens) * (1 - (height or 0) / camera.height_mm)
    answer.update(kind=kind, corners=[[round(float(v), 2) for v in p] for p in page], turned=round(_turned(corners), 2),
                  written=round(written_share(paper["rows"]), 3))

    inside = np.zeros((SIZE, SIZE), np.uint8)
    cv2.fillPoly(inside, [np.round(_pixels(corners, 1)).astype(np.int32)], 1)
    inside = inside.astype(bool)
    ways = np.roll(corners, -1, axis=0) - corners
    sides = np.linalg.norm(ways, axis=1)
    square = [abs(np.degrees(np.arcsin(np.clip(np.dot(ways[i - 1], ways[i]) / sides[i - 1] / sides[i], -1, 1)))) for i in range(4)]
    known = _pixels(corners, 1).round().astype(int)
    held = all(0 <= a < SIZE and 0 <= b < SIZE and seen[max(0, b - 1):b + 2, max(0, a - 1):a + 2].any() for a, b in known)
    fills = float((mask & inside).sum() / max(1, inside.sum())), float((mask & ~inside).sum() / max(1, mask.sum()))
    paperlike = float(np.maximum(chance[PAGE] + chance[STRAP], 0)[inside].mean())
    strange = _strange(paper["flat"], paper["hidden"] | cv2.dilate(paper["writing"].astype(np.uint8), np.ones((5, 5))).astype(bool))
    sure = paperlike * float(np.clip(1.15 - hint / 40, 0.3, 1)) * float(np.clip(whole[inside].mean() + 0.03, 0, 1))
    for wrong, why in ((light < DIM, "too dark to be sure that no hand is there"),
                       (hint > HAND_HINT, "perhaps a finger is on the page"),
                       (foreign > COVERED, "something covers a part of the plate"),
                       (strange > 150, "a patch of the page has another colour"),
                       (not held, "a corner is out of sight"),
                       (sides.min() < SMALLEST_SIDE, "too small for a page"),
                       (max(abs(sides[0] - sides[2]), abs(sides[1] - sides[3])) > 5 or max(square) > 2.5, "not flat, or not a page: its sides do not fit together"),
                       (fills[0] < 0.94 or fills[1] > 0.05, "its outline is broken"),
                       (paperlike < 0.8, "it hardly looks like paper")):
        if wrong:
            return doubt(why, min(0.6, max(0.3, 1 - sure)))
    answer.update(sees="page", sure=round(sure, 2))
    return answer


def _half(mask: np.ndarray) -> np.ndarray:
    """At 2 px/mm, for keeping."""
    return cv2.resize(mask.astype(np.float32), None, fx=2 / FINE, fy=2 / FINE, interpolation=cv2.INTER_AREA) > 0.2


def _same(now: Detail, then: Detail, moved: float) -> bool:
    """Whether this is the page that lay there before, with writing added or not: its old ink must still be on it.

    The old writing is cut into patches, and each is looked for on the new photo. Rows of any two pages can be laid over
    each other, but one row lower they fit as well; only on the same page do all patches agree on one place."""
    if now.ink is None or then.ink is None:
        return False
    (h, w), (tall, wide) = then.ink.shape, now.ink.shape
    if max(abs(tall - h), abs(wide - w)) > 48:
        return False                                                         # a page of another size
    if then.ink.sum() < 4 * 12:                                              # nothing was written: only its place can tell
        return moved < 1.5
    down, across, around = (tall - h) // 2, (wide - w) // 2, ROOM + 24
    new = cv2.copyMakeBorder(cv2.GaussianBlur(now.ink.astype(np.float32), (0, 0), 0.8), *[around] * 4, cv2.BORDER_CONSTANT)
    covered = cv2.copyMakeBorder(now.hidden.astype(np.uint8), *[around] * 4, cv2.BORDER_CONSTANT)
    most = 0
    for turn in (1, -1):                                                     # the same page may come back the other way round
        old, away = cv2.GaussianBlur(then.ink[::turn, ::turn].astype(np.float32), (0, 0), 0.8), then.hidden[::turn, ::turn]
        total, patches = np.zeros((2 * ROOM + 1,) * 2, np.float32), 0
        for y in range(0, h - PATCH // 2, PATCH):
            for x in range(0, w - PATCH // 2, PATCH):
                part = old[y:y + PATCH, x:x + PATCH]
                high, broad = part.shape
                top, left = y + around + down, x + around + across
                if part.sum() < 24 or away[y:y + high, x:x + broad].mean() > 0.4 or covered[top:top + high, left:left + broad].mean() > 0.4:
                    continue
                field, patches = new[top - ROOM:top + high + ROOM, left - ROOM:left + broad + ROOM], patches + 1
                if field.any():
                    fit = np.nan_to_num(cv2.matchTemplate(field, part, cv2.TM_CCOEFF_NORMED), nan=0, posinf=0, neginf=0)
                    total += cv2.dilate(np.clip(fit, 0, 1), np.ones((5, 5)))  # a page is never quite flat: 1 mm to spare
        most = max(most, patches)
        if patches >= 4:
            total /= patches
            _, peak, _, (x, y) = cv2.minMaxLoc(total)
            total[max(0, y - 6):y + 7, max(0, x - 6):x + 7] = 0
            if peak - total.max() > LEAD:
                return True
    if most >= 4 or moved >= 1.5:
        return False
    old = np.zeros_like(now.ink)                                             # a word or two: they must be where they were
    old[:h, :w] = then.ink[:tall, :wide]
    old &= ~now.hidden
    return bool((old & (cv2.dilate(now.ink.astype(np.uint8), np.ones((5, 5))) > 0)).sum() > 0.6 * old.sum())


def look(photo: np.ndarray, camera: Camera, before: np.ndarray | Seen | None = None) -> Seen:
    """What lies on the bed. `photo` is upright (`bed.upright`), as `camera` expects it.

    `before` is the photo of the page as it was when its writing ended, or the answer `look` gave for it, which saves
    half the time. A blank page says nothing about itself, so against a blank `before` only its place counts."""
    answer = _study(photo, camera)
    if before is not None and answer["corners"] is not None:
        then = before if isinstance(before, Seen) else _study(before, camera)
        if then.detail is not None and then.detail.outline is not None and then["corners"] is not None:
            moved = float(np.linalg.norm(np.array(then.detail.outline) - answer.detail.outline, axis=1).max())
            answer["same_as_before"] = _same(answer.detail, then.detail, moved)
    return answer


COLOURS = {"page": (90, 200, 60), "hand": (60, 60, 235), "empty": (200, 200, 200), "dark": (150, 110, 60), "unsure": (30, 170, 250)}


def draw(photo: np.ndarray, seen: dict, camera: Camera | None = None) -> np.ndarray:
    """A copy of the photo with the page's outline, its rows, straps and hands drawn on it, and the answer in words.
    A plain dict, such as one that went through JSON, needs the camera too."""
    picture = photo.copy()
    detail = getattr(seen, "detail", None)
    camera = camera or (detail.camera if detail else None)
    size = max(photo.shape[:2])
    thick, colour = max(1, size // 700), COLOURS.get(seen["sees"], (30, 170, 250))
    if camera is not None:
        to_photo = np.linalg.inv(camera.to_bed)

        def line(points, colour, closed=True, thick=thick):
            at = np.round(apply_homography(to_photo, np.asarray(points, float)) * 16).astype(np.int32)
            cv2.polylines(picture, [at.reshape(-1, 1, 2)], closed, colour, thick, cv2.LINE_AA, 4)

        for name, tone in (("strap", (230, 190, 60)), ("hand", COLOURS["hand"])):
            mask = detail.masks.get(name) if detail else None
            if mask is not None:
                for outline in cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
                    if cv2.contourArea(outline) > 20:
                        line(_bed(outline.reshape(-1, 2), 1), tone)
        outline = detail.outline if detail and detail.outline is not None else seen.get("corners")
        if outline is not None:
            outline = np.asarray(outline, float)
            line(outline, colour, thick=2 * thick)
            if detail and detail.rows is not None and len(detail.rows):
                n = len(detail.rows)
                for i in np.flatnonzero(detail.rows):                         # a tick at the side of each written row
                    a = outline[0] + (outline[3] - outline[0]) * (i + 0.5) / n
                    line([a, a + (outline[1] - outline[0]) * 0.02], colour, closed=False, thick=2 * thick)
    words = [f"{seen['sees']} {seen['sure']:.2f}"]
    if seen.get("corners") is not None:
        words.append(f"{seen['kind']}, {round(100 * seen['written'])}% written, turned {seen['turned']:+.1f}")
        if seen.get("same_as_before"):
            words.append("the same page as before")
    if detail and detail.why:
        words.append(detail.why)
    scale = size / 1700
    for i, text in enumerate(words):
        at = (int(size * 0.012), int(size * 0.03 * (i + 1.1)))
        cv2.putText(picture, text, at, cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), 5 * thick, cv2.LINE_AA)
        cv2.putText(picture, text, at, cv2.FONT_HERSHEY_SIMPLEX, scale, colour, 2 * thick, cv2.LINE_AA)
    return picture
