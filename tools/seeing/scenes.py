"""Made-up scenes of the bed, seen from above and already laid out in bed millimetres, with the truth about each.

The bed itself comes from photos of the empty plate (kept outside the repository); everything on it is drawn: pages of
three kinds with writing, straps, hands and other things, light, shadow, blur and noise. Used to train the network and
to measure `writemachine.seeing`. Hands are cut-outs given by the caller, or drawn when there are none.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

X0, Y0, SIZE = -24.0, -32.0, 288                       # the part of the bed the network sees, mm
PLATE = (14.0, 3.0, 234.0, 223.0)
CENTRE, LENS = np.array([116.0, 76.3]), 282.0           # the point straight under the lens and its height
BACKGROUND, BARE, PAGE, OTHER, STRAP, HAND = range(6)
UNKNOWN = 255                                           # not learnt from
SHIFT = 4                                               # drawing in sixteenths of a pixel


@dataclass
class Scene:
    image: np.ndarray                                   # bed view, SIZE * k pixels square
    labels: np.ndarray                                  # a class for each pixel
    whole: np.ndarray                                   # where the page is, also under straps and hands
    truth: dict = field(default_factory=dict)


def _smooth(rng, n: int, cells: int, low: float, high: float) -> np.ndarray:
    """A slowly changing field."""
    return cv2.resize(rng.uniform(low, high, (cells, cells)).astype(np.float32), (n, n), interpolation=cv2.INTER_CUBIC)


def _poly(shape, points, k) -> np.ndarray:
    """A filled outline in bed mm as a soft mask, 0...1."""
    mask = np.zeros(shape[:2], np.uint8)
    pixels = np.round((np.asarray(points, float) - [X0, Y0]) * k * 2 ** SHIFT).astype(np.int32)
    cv2.fillPoly(mask, [pixels.reshape(-1, 1, 2)], 255, cv2.LINE_AA, SHIFT)
    return mask.astype(np.float32) / 255


def _blend(image, colour, mask) -> None:
    mask = mask[..., None]
    image += (np.asarray(colour, np.float32) - image) * mask


def scribble(rng, sheet: np.ndarray, x: float, y: float, length: float, tall: float, colour, k: float, width: float) -> None:
    """One word: a running line of loops and stems, standing on y."""
    n = max(4, int(length / tall * 5))
    t = np.arange(n * 5) / 5.0
    peaks = np.interp(t, np.arange(n + 1), np.where(rng.random(n + 1) < 0.2, rng.uniform(1.4, 2.0), rng.uniform(0.6, 1.1, n + 1)))
    phase = 2 * np.pi * t / 2 + np.interp(t, np.arange(n + 1), rng.uniform(-0.9, 0.9, n + 1))
    dip = np.interp(t, np.arange(n + 1), (rng.random(n + 1) < 0.08) * rng.uniform(0.5, 0.9))
    px = x + length * t / t[-1] + 0.35 * tall * np.cos(phase)
    py = y - tall * (peaks * (0.5 + 0.5 * np.sin(phase)) - dip)
    line = np.round(np.stack([px, py], axis=1) * k * 2 ** SHIFT).astype(np.int32)
    cv2.polylines(sheet, [line.reshape(-1, 1, 2)], False, colour, max(1, int(round(width * k))), cv2.LINE_AA, SHIFT)


def draw_sheet(rng, wide: float, long: float, kind: str, rows_written: float, k: float, margin: str | None = None,
               mirrored_through: bool = False) -> tuple[np.ndarray, dict]:
    """The surface of one page, k pixels to the mm: paper, printed lines and writing. Returns it with the rows' truth."""
    h, w = int(round(long * k)), int(round(wide * k))
    white = np.array([rng.uniform(0.86, 1.0), rng.uniform(0.93, 1.0), rng.uniform(0.88, 1.0)]) * rng.uniform(0.93, 1.0)
    sheet = np.ones((h, w, 3), np.float32) * white.astype(np.float32)
    pitch = {"squared": 5.0, "ruled": float(rng.choice([7.0, 7.1, 8.0, 9.0])), "plain": 8.0}[kind]
    ink_rows = pitch if kind != "plain" else float(rng.uniform(6, 10))
    first = rng.uniform(0.2, 1.0) * pitch if kind == "squared" else rng.uniform(8, 22)
    tint = [np.array(c) for c in ([0.95, 0.72, 0.62], [0.85, 0.66, 0.66], [0.78, 0.76, 0.7], [0.9, 0.85, 0.6], [0.9, 0.65, 0.8])][rng.integers(5)]
    strength, thick = rng.uniform(0.35, 1.0), rng.uniform(0.12, 0.28)

    def rule(a, b, colour, strength, thick):
        # A line thinner than a pixel is drawn one pixel wide and fainter.
        layer = np.zeros((h, w), np.uint8)
        cv2.line(layer, tuple(np.round(np.array(a) * k * 16).astype(int).tolist()), tuple(np.round(np.array(b) * k * 16).astype(int).tolist()),
                 255, max(1, int(round(thick * k))), cv2.LINE_AA, SHIFT)
        share = min(1.0, thick * k) * strength
        x0, x1 = int(max(0, min(a[0], b[0]) * k - 4)), int(max(a[0], b[0]) * k + 5)
        y0, y1 = int(max(0, min(a[1], b[1]) * k - 4)), int(max(a[1], b[1]) * k + 5)
        part = sheet[y0:y1, x0:x1]
        part += (part * np.asarray(colour, np.float32) - part) * (layer[y0:y1, x0:x1, None].astype(np.float32) / 255 * share)

    if kind != "plain":
        for y in np.arange(first, long, pitch):
            rule((0, y), (wide, y), tint, strength, thick)
    if kind == "squared":
        for x in np.arange(rng.uniform(0.1, 1.0) * pitch, wide, pitch):
            rule((x, 0), (x, long), tint, strength, thick)
    edge = rng.uniform(18, 27)
    if margin:
        x = edge if margin == "left" else wide - edge
        rule((x, 0), (x, long), [0.55, 0.5, 0.95], rng.uniform(0.6, 1), rng.uniform(0.2, 0.45))

    left, right = (edge + 1 if margin == "left" else rng.uniform(5, 14)), (wide - edge - 1 if margin == "right" else wide - rng.uniform(4, 12))
    lines = np.arange(first, long - 2, ink_rows)
    written = np.zeros(len(lines), bool)
    every = 2 if kind == "squared" and rng.random() < 0.5 else 1
    start = int(rng.integers(1, 4))
    last = start + rows_written * (len(lines) - start)
    ink = np.array([(0.1, 0.09, 0.1), (0.45, 0.13, 0.1), (0.6, 0.25, 0.2), (0.4, 0.15, 0.25)][rng.integers(4)]) * rng.uniform(0.8, 1.4)
    pen, tall = rng.uniform(0.3, 0.6), rng.uniform(0.38, 0.55) * min(ink_rows, 6.5)
    layer = np.zeros((h, w), np.uint8)
    if mirrored_through:                                # the other side of the leaf, faint and the wrong way round
        for y in lines[1::every]:
            x = left
            while x < right - 8:
                long_word = rng.uniform(6, 26); scribble(rng, layer, x, y, min(long_word, right - x), tall, 255, k, pen); x += long_word + rng.uniform(2, 5)
        faint = cv2.GaussianBlur(layer[:, ::-1], (0, 0), 0.3 * k + 0.3).astype(np.float32) / 255 * rng.uniform(0.03, 0.14)
        sheet *= 1 - faint[..., None]
        layer = np.zeros((h, w), np.uint8)
    for i in range(start, len(lines), every):
        if i >= last or rows_written <= 0:
            break
        if rng.random() < 0.06:
            continue
        written[i] = True
        x = left + (rng.uniform(6, 14) if rng.random() < 0.15 else 0)
        stop = left + (right - left) * (1 if rng.random() < 0.75 else rng.uniform(0.25, 0.9))
        while x < stop - 4:
            word = min(rng.uniform(5, 28), stop - x)
            scribble(rng, layer, x, lines[i] - 0.3, word, tall, 255, k, pen)
            x += word + rng.uniform(2, 5)
    cover = layer.astype(np.float32) / 255 * min(1.0, pen * k) * rng.uniform(0.75, 0.97)
    sheet += (ink.astype(np.float32) - sheet) * cover[..., None]
    return sheet, {"kind": kind, "rows": written.tolist(), "lines_mm": lines.tolist(), "pitch": pitch}


def _lay(image, sheet, k, corners, light, labels=None, label=None, rounded=0.0, rng=None):
    """Puts a sheet on the bed with its corners at the given bed mm, in the bed's light. Returns the soft mask."""
    h, w = sheet.shape[:2]
    source = np.array([[0, 0], [w, 0], [w, h], [0, h]], np.float32) - 0.5
    target = ((np.asarray(corners) - [X0, Y0]) * k - 0.5).astype(np.float32)
    m = cv2.getPerspectiveTransform(source, target)
    n = image.shape[0]
    laid = cv2.warpPerspective(sheet, m, (n, n), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    mask = np.full((h, w), 255, np.uint8)
    if rounded > 0:
        r = int(rounded * k)
        mask[:] = 0
        cv2.rectangle(mask, (r, 0), (w - r, h), 255, -1); cv2.rectangle(mask, (0, r), (w, h - r), 255, -1)
        for x in (r, w - r - 1):
            for y in (r, h - r - 1):
                cv2.circle(mask, (x, y), r, 255, -1)
    mask = cv2.warpPerspective(mask, m, (n, n), flags=cv2.INTER_LINEAR).astype(np.float32) / 255
    _blend(image, laid * light, mask)
    if labels is not None:
        labels[mask > 0.5] = label
    return mask


def _shadow(image, mask, k, dx, dy, soft, deep) -> None:
    move = np.float32([[1, 0, dx * k], [0, 1, dy * k]])
    dark = cv2.warpAffine(mask, move, mask.shape[::-1])
    small = cv2.resize(dark, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
    dark = cv2.resize(cv2.GaussianBlur(small, (0, 0), max(0.4, soft * k / 4)), mask.shape[::-1])
    image *= 1 - deep * dark[..., None]


def _tube(rng, n, k, a, b, ra, rb, colour, folds: float) -> tuple[np.ndarray, np.ndarray]:
    """An arm or a finger: a round, tapering rod from a to b, lit from one side. Colour picture and soft mask."""
    y, x = np.mgrid[:n, :n].astype(np.float32) / k
    x, y = x + X0, y + Y0
    a, b = np.asarray(a, float), np.asarray(b, float)
    way = b - a; length = float(np.hypot(*way)); way /= length
    along = (x - a[0]) * way[0] + (y - a[1]) * way[1]
    across = -(x - a[0]) * way[1] + (y - a[1]) * way[0]
    t = np.clip(along / length, 0, 1)
    radius = ra + (rb - ra) * t + folds * np.sin(along / 9 + across / 14)
    end = np.hypot(across, along - np.clip(along, 0, length))
    mask = np.clip((radius - end) * k + 0.5, 0, 1)
    side = np.clip(across / np.maximum(radius, 1), -1, 1)
    lean = rng.uniform(-0.5, 0.5)
    shade = 0.62 + 0.42 * np.sqrt(np.clip(1 - (side - lean) ** 2 / (1 + abs(lean)) ** 2, 0, 1))
    if folds:
        shade += 0.12 * np.sin(along / 7 + 2 * side + rng.uniform(0, 6))
    return (np.asarray(colour, np.float32) * shade[..., None]).astype(np.float32), mask.astype(np.float32)


SKIN = [(0.55, 0.66, 0.88), (0.45, 0.58, 0.82), (0.62, 0.72, 0.93), (0.25, 0.36, 0.55), (0.16, 0.22, 0.34), (0.38, 0.5, 0.75)]


def drawn_hand(rng, n, k, at, toward) -> tuple[np.ndarray, np.ndarray]:
    """A hand made of rods, for when there are no cut-outs, and beside them for variety. `toward`: way the fingers point."""
    skin = np.array(SKIN[rng.integers(len(SKIN))]) * rng.uniform(0.85, 1.1)
    size = rng.uniform(0.8, 1.35)
    picture, mask = np.zeros((n, n, 3), np.float32), np.zeros((n, n), np.float32)
    turn = np.arctan2(toward[1], toward[0])

    def add(a, b, ra, rb):
        nonlocal mask
        p, m = _tube(rng, n, k, a, b, ra * size, rb * size, skin * rng.uniform(0.94, 1.05), 0)
        picture[:] = picture * (1 - m[..., None]) + p * m[..., None]
        mask = np.maximum(mask, m)

    def there(forward, side):
        c, s = np.cos(turn), np.sin(turn)
        return np.asarray(at) + size * np.array([forward * c - side * s, forward * s + side * c])

    add(there(-40, 0), there(-5, 0), 27, 40)
    closed = rng.uniform(0.35, 1)
    spread = rng.uniform(0.2, 1.1)
    for i, long in enumerate((70, 80, 74, 58)):
        side = (i - 1.5) * 19
        out = there(22 + long * closed * rng.uniform(0.7, 1), side * (1 + 0.5 * spread))
        middle = (there(20, side) + out) / 2 + rng.uniform(-3, 3, 2)
        add(there(18, side), middle, 9.5, 9); add(middle, out, 9, 7.5)
    flip = rng.choice([-1, 1])
    add(there(-20, 28 * flip), there(rng.uniform(5, 40), rng.uniform(45, 70) * flip), 13, 9)
    return picture, mask


def _hand(rng, image, labels, k, light, hands, at, toward, moving=None) -> np.ndarray:
    """A hand with its arm coming from outside. Returns its mask. `moving`: how far it goes while the photo is taken, mm."""
    n = image.shape[0]
    toward = np.asarray(toward, float) / np.hypot(*toward)
    skin = None
    if hands and rng.random() < 0.8:
        cut = hands[rng.integers(len(hands))]
        size = rng.uniform(85, 190) * k / max(cut.shape[:2])
        turn = rng.uniform(0, 360)
        h, w = cut.shape[:2]
        m = cv2.getRotationMatrix2D((w / 2, h / 2), turn, size)
        m[:, 2] += (np.asarray(at) - [X0, Y0]) * k - [w / 2, h / 2]
        if rng.random() < 0.5:
            cut = cut[:, ::-1]
        alpha = cv2.erode(cut[..., 3], np.ones((3, 3), np.uint8))
        colours = cut[..., :3].astype(np.float32) / 255
        skin = np.median(colours[alpha > 128], axis=0)
        level = rng.uniform(0.35, 0.95) / max(0.15, float(skin.max()))
        flags = cv2.INTER_AREA if size < 0.7 else cv2.INTER_LINEAR
        picture = cv2.warpAffine(np.clip(colours * level, 0, 1.1), m, (n, n), flags=flags)
        mask = cv2.warpAffine(alpha, m, (n, n), flags=flags).astype(np.float32) / 255
        picture /= np.maximum(cv2.warpAffine((alpha > 0).astype(np.float32), m, (n, n), flags=flags), 0.3)[..., None]
        skin = skin * level
    else:
        picture, mask = drawn_hand(rng, n, k, at, toward)
        skin = np.median(picture[mask > 0.9], axis=0) if (mask > 0.9).any() else np.array(SKIN[0])
    wrist = np.asarray(at) - toward * rng.uniform(15, 45)
    far = wrist - toward * 420
    if rng.random() < 0.92:
        arm, m = _tube(rng, n, k, wrist, far, rng.uniform(22, 32), rng.uniform(60, 90), skin, 0)
        picture = picture * mask[..., None] + arm * (1 - mask[..., None]); mask = np.maximum(mask, m)
        if rng.random() < 0.65:                         # a sleeve, of any colour, white and grey among them
            cloth = rng.uniform(0.03, 0.95, 3) if rng.random() < 0.5 else np.ones(3) * rng.uniform(0.03, 0.98)
            start = wrist - toward * rng.uniform(5, 90)
            arm, m = _tube(rng, n, k, start, far, rng.uniform(32, 48), rng.uniform(70, 110), cloth, rng.uniform(0.5, 3))
            if rng.random() < 0.3:
                stripes = np.sin(np.mgrid[:n, :n][rng.integers(2)] / k / rng.uniform(1.5, 6)) > 0
                arm[stripes] *= rng.uniform(0.5, 0.9)
            picture = picture * (1 - m[..., None]) + arm * m[..., None]; mask = np.maximum(mask, m)
    if moving or rng.random() < 0.45:                   # hands move, and in a dark room the light is gathered for 0.3 s
        length = rng.uniform(2, 12) if rng.random() < 0.5 else rng.uniform(12, 70)
        length = moving or length
        a = rng.uniform(0, 2 * np.pi)
        steps = max(3, int(min(24, length * k / 2)))
        joined, spread = np.zeros_like(picture), np.zeros_like(mask)
        for t in np.linspace(-0.5, 0.5, steps):
            move = np.float32([[1, 0, t * length * k * np.cos(a)], [0, 1, t * length * k * np.sin(a)]])
            joined += cv2.warpAffine(picture * mask[..., None], move, (n, n)); spread += cv2.warpAffine(mask, move, (n, n))
        mask = spread / steps
        picture = joined / np.maximum(spread, 1e-3)[..., None]
    _shadow(image, mask, k, rng.uniform(-14, 14), rng.uniform(-14, 14), rng.uniform(1, 12), rng.uniform(0.1, 0.6))
    _blend(image, picture * np.clip(light, 0.25, 1.1), mask)
    labels[mask > 0.12] = UNKNOWN                       # a smear so thin may be called either way
    labels[mask > 0.3] = HAND
    return mask


def _thing(rng, image, labels, k, light, at) -> np.ndarray:
    """Something that does not belong: a pen, a phone, a rubber, a ruler, a cup."""
    n = image.shape[0]
    what = rng.integers(5)
    a = rng.uniform(0, np.pi)
    way = np.array([np.cos(a), np.sin(a)])
    colour = rng.uniform(0.03, 0.95, 3) if rng.random() < 0.6 else np.ones(3) * rng.uniform(0.02, 0.5)
    if what <= 1:
        half = rng.uniform(55, 80)
        picture, mask = _tube(rng, n, k, at - way * half, at + way * half, rng.uniform(3.5, 6), rng.uniform(3, 6), colour, 0)
        if rng.random() < 0.6:
            p, m = _tube(rng, n, k, at + way * half * 0.4, at + way * half, 6, 6, rng.uniform(0.03, 0.9, 3), 0)
            picture = picture * (1 - m[..., None]) + p * m[..., None]; mask = np.maximum(mask, m)
    else:
        wide, long = [(rng.uniform(65, 80), rng.uniform(130, 165)), (rng.uniform(15, 45), rng.uniform(25, 70)), (rng.uniform(60, 95),) * 2][what - 2]
        side = np.array([-way[1], way[0]])
        if what == 4:
            t = np.linspace(0, 2 * np.pi, 60)
            outline = at + np.outer(np.cos(t), way) * wide / 2 + np.outer(np.sin(t), side) * long / 2
        else:
            outline = np.array([at + sx * way * long / 2 + sy * side * wide / 2 for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))])
        mask = _poly((n, n), outline, k)
        picture = np.ones((n, n, 3), np.float32) * colour.astype(np.float32) * _smooth(rng, n, 4, 0.7, 1.2)[..., None]
        inner = _poly((n, n), at + (outline - at) * rng.uniform(0.6, 0.9), k)
        _blend(picture, rng.uniform(0.03, 0.95, 3), inner * rng.uniform(0, 1))
    _shadow(image, mask, k, rng.uniform(-4, 4), rng.uniform(-4, 4), rng.uniform(1, 4), rng.uniform(0.1, 0.5))
    _blend(image, picture * np.clip(light, 0.25, 1.1), mask)
    labels[mask > 0.5] = HAND
    return mask


def _strap(rng, image, labels, k, light, x: float, loose: bool) -> None:
    """A translucent white band, 8 mm wide, from the front of the bed to its back."""
    n = image.shape[0]
    t = np.linspace(0, 1, 40)
    slant = rng.uniform(-60, 60) if loose else rng.normal(0, 3)
    bow = rng.uniform(-30, 30) if loose else rng.normal(0, 0.4)
    top, bottom = rng.uniform(-8, 3), rng.uniform(220, 232)
    if loose and rng.random() < 0.4:
        top, bottom = sorted(rng.uniform(-10, 235, 2))
        bottom = max(bottom, top + 60)
    middle = np.stack([x + slant * (t - 0.5) + bow * np.sin(np.pi * t), top + (bottom - top) * t], axis=1)
    way = np.gradient(middle, axis=0); way /= np.linalg.norm(way, axis=1, keepdims=True)
    side = np.stack([-way[:, 1], way[:, 0]], axis=1) * rng.uniform(3.6, 4.4)
    mask = _poly((n, n), np.vstack([middle + side, (middle - side)[::-1]]), k)
    _shadow(image, mask, k, rng.uniform(-2, 2), rng.uniform(-1, 1), rng.uniform(0.4, 1.5), rng.uniform(0.05, 0.3))
    thick, white = rng.uniform(0.3, 0.85), np.array([1.0, rng.uniform(0.93, 1), rng.uniform(0.92, 1)]) * rng.uniform(0.7, 1.05)
    glint = 1 + 0.12 * _smooth(rng, n, 12, -1, 1)[..., None]
    image += (white.astype(np.float32) * light * glint - image) * (mask * thick)[..., None]
    rim = np.clip(mask - cv2.erode(mask, np.ones((3, 3), np.uint8), iterations=max(1, int(0.35 * k))), 0, 1)
    image *= 1 - rng.uniform(-0.05, 0.25) * rim[..., None]
    labels[mask > 0.5] = STRAP


def _holders(rng, image, labels, k, light, corners) -> None:
    """Flat corner pieces that hold a page, as the machine had before the straps."""
    colour = [np.ones(3) * rng.uniform(0.02, 0.15), np.ones(3) * rng.uniform(0.75, 1), np.array([0.8, 0.45, 0.1]) * rng.uniform(0.7, 1.1)][rng.integers(3)]
    centre = corners.mean(axis=0)
    for i in range(4):
        c = corners[i]; a = (corners[i - 1] - c); b = (corners[(i + 1) % 4] - c)
        a, b = a / np.linalg.norm(a), b / np.linalg.norm(b)
        out = -(a + b) * rng.uniform(4, 8); reach = rng.uniform(14, 24)
        mask = _poly(image.shape, [c + out, c + out + a * (reach + 8), c + a * reach, c + b * reach, c + out + b * (reach + 8)], k)
        _blend(image, colour * light.mean(axis=(0, 1)) if light.ndim == 3 else colour, mask)
        labels[mask > 0.5] = STRAP


def expose(rng, image, k, dark: bool, plain: bool) -> np.ndarray:
    """Light of the room and what the phone makes of it. Takes and returns 0...1."""
    n = image.shape[0]
    if rng.random() < 0.55:                             # light from a side
        gradient = _smooth(rng, n, 2 if rng.random() < 0.6 else 3, 0.55, 1.15)
        image = image * gradient[..., None]
    if rng.random() < 0.35:                             # a window's patch, or a shadow with an edge
        centre, a = rng.uniform(0, n, 2), rng.uniform(0, np.pi)
        y, x = np.mgrid[:n, :n].astype(np.float32)
        away = (x - centre[0]) * np.cos(a) + (y - centre[1]) * np.sin(a)
        soft = rng.uniform(0.5, 25) * k
        step = 1 / (1 + np.exp(-np.clip(away / soft, -30, 30)))
        if rng.random() < 0.4:
            step = step * (1 / (1 + np.exp(np.clip((away - rng.uniform(30, 120) * k) / soft, -30, 30))))
        image = image * (1 + rng.uniform(-0.6, 0.35) * step)[..., None].astype(np.float32)
    for _ in range(int(rng.choice([0, 1, 2], p=[0.65, 0.22, 0.13]))):     # coloured lamps or screens beside the bed
        side = rng.uniform(0, 2 * np.pi)
        y, x = np.mgrid[:n, :n].astype(np.float32) / n - 0.5
        near = np.clip(x * np.cos(side) + y * np.sin(side) + rng.uniform(-0.3, 0.3), 0, 1) ** rng.uniform(0.8, 2)
        lamp = np.array([(1.0, 0.25, 0.2), (0.2, 0.2, 1.0), (1.0, 0.3, 0.8), (0.3, 1.0, 0.4), (1.0, 0.8, 0.2)][rng.integers(5)])
        image = image * (1 + near[..., None] * lamp * rng.uniform(0.3, 3)).astype(np.float32)
    if rng.random() < 0.06:                             # too much light: the bright parts run into white
        y, x = np.mgrid[:n, :n].astype(np.float32) / n - rng.uniform(0.2, 0.8)
        image = image * (1.1 + rng.uniform(0.3, 1.5) * np.exp(-(x ** 2 + y ** 2) / rng.uniform(0.05, 0.3)))[..., None].astype(np.float32)
    if rng.random() < 0.5:
        warm = rng.uniform(0, 1) ** 1.5                 # from daylight to an orange lamp
        cast = np.array([1 - 0.92 * warm, 1 - 0.5 * warm, 1.0]) if rng.random() < 0.7 else np.array([1.0, rng.uniform(0.85, 1), rng.uniform(0.75, 1)])
        image = image * cast.astype(np.float32)
    bright = rng.uniform(0.012, 0.035) if dark else (rng.uniform(0.8, 1.25) if plain or rng.random() < 0.55 else rng.uniform(0.22, 0.9))
    image = image * bright
    if rng.random() < 0.5:
        image = np.clip(image, 0, None) ** rng.uniform(0.8, 1.25)
    if rng.random() < 0.6:
        image = cv2.GaussianBlur(image, (0, 0), max(0.3, rng.uniform(0.05, 0.6) * k))
    grain = rng.uniform(0.002, 0.012) if bright > 0.6 else rng.uniform(0.005, 0.03)
    noise = rng.normal(0, 1, (n, n, 3)).astype(np.float32)
    if k > 2:
        noise = cv2.GaussianBlur(noise, (0, 0), 0.7) * 2
    image = image + noise * grain * np.sqrt(np.clip(image, 0.02, 1))
    out = np.clip(image * 255, 0, 255).astype(np.uint8)
    if rng.random() < 0.5:
        out = cv2.imdecode(cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, int(rng.integers(45, 95))])[1], 1)
    return out


def drawn_bed(rng) -> dict:
    """A bed made from nothing, for tests and for variety: carpet, dark rails at the back, a stained grey plate."""
    n = SIZE * 3
    carpet = np.array([0.42, 0.5, 0.58]) * rng.uniform(0.5, 1.2) * (1 + 0.12 * _smooth(rng, n, 90, -1, 1) + 0.05 * _smooth(rng, n, 288, -1, 1))[..., None]
    image = carpet.astype(np.float32)
    back = int((3 - Y0) * 3)
    image[:back] = 0.1 * image[:back]
    for y in rng.uniform(0, back - 14, 2):
        cv2.rectangle(image, (0, int(y)), (n, int(y) + int(rng.integers(6, 14))), (0.45, 0.47, 0.5), -1)
    for _ in range(int(rng.integers(1, 4))):
        x = int(rng.uniform(0, n - 90)); colour = rng.uniform(0.05, 0.8, 3).tolist()
        cv2.rectangle(image, (x, 0), (x + int(rng.integers(30, 160)), int(rng.uniform(0.3, 1) * back)), colour, -1)
    labels = np.zeros((n, n), np.uint8)
    a, b = int((PLATE[0] - X0) * 3), int((PLATE[2] - X0) * 3)
    labels[back:back + 660, a:b] = BARE
    metal = np.array([0.62, 0.65, 0.66]) * (1 + 0.05 * _smooth(rng, n, 200, -1, 1) + 0.06 * _smooth(rng, n, 40, -1, 1) + 0.12 * _smooth(rng, n, 5, -1, 1))[..., None]
    for _ in range(int(rng.integers(2, 6))):            # old glue and stains
        stain = np.zeros((n, n), np.float32)
        cv2.ellipse(stain, tuple(int(v) for v in rng.uniform(a, b, 2)), (int(rng.uniform(30, 260)), int(rng.uniform(10, 60))), rng.uniform(-10, 10), 0, 360, 1, -1)
        metal *= 1 - cv2.GaussianBlur(stain, (0, 0), rng.uniform(1, 8))[..., None] * np.array([0.25, 0.08, 0.06]) * rng.uniform(0, 1)
    for _ in range(int(rng.integers(30, 120))):         # scratches and specks
        p = rng.uniform(a, b, 2); q = p + rng.normal(0, 1, 2) * [rng.uniform(1, 60), 2]
        cv2.line(metal, tuple(int(v) for v in p), tuple(int(v) for v in q), (rng.uniform(0.2, 0.8),) * 3, 1, cv2.LINE_AA)
    image[labels == BARE] = metal[labels == BARE]
    for x in (a + 15, b - 15):
        for y in (back + 15, back + 645):
            cv2.circle(image, (x, y), 9, (0.3, 0.3, 0.3), -1, cv2.LINE_AA); cv2.circle(image, (x, y), 5, (0.75, 0.75, 0.75), -1, cv2.LINE_AA)
    return {"image": np.clip(image * 255, 0, 255).astype(np.uint8), "labels": labels}


def make(rng, beds: list[dict], hands: list[np.ndarray], k: float = 2.0, want: str | None = None, easy: bool = False, raw: bool = False, **fixed) -> Scene:
    """One scene. `beds`: {"image": bed view at 3 px/mm, "labels": same size}. `want`: empty, page, hand, dark or cover.
    `raw` leaves the picture as it is before `expose`. `fixed` may settle kind, rows (share written), turned, straps, facing, size, margin,
    `moving` (mm a hand is smeared over) and `leaf`: a number that stands for one certain page, so that it can be photographed
    again, with more rows written."""
    n = int(SIZE * k)
    bed = beds[rng.integers(len(beds))]
    image = cv2.resize(bed["image"], (n, n), interpolation=cv2.INTER_AREA if k < 3 else cv2.INTER_LINEAR).astype(np.float32) / 255
    labels = cv2.resize(bed["labels"], (n, n), interpolation=cv2.INTER_NEAREST).copy()
    if rng.random() < 0.3:
        image, labels = image[:, ::-1].copy(), labels[:, ::-1].copy()
        shift = np.float32([[1, 0, (14 + 234 + 2 * -X0 - SIZE) * k], [0, 1, 0]])     # the plate is not in the middle of the view
        image = cv2.warpAffine(image, shift, (n, n)); labels = cv2.warpAffine(labels, shift, (n, n), flags=cv2.INTER_NEAREST)
    want = want or str(rng.choice(["empty", "page", "hand", "dark", "cover"], p=[0.13, 0.4, 0.38, 0.03, 0.06]))
    bare = labels == BARE
    if not easy and rng.random() < 0.25:                # another plate: other colour, cleaner or dirtier
        tone = _smooth(rng, n, int(rng.integers(3, 30)), 0.5, 1.2)[..., None] * rng.uniform(0.2, 1.1) * np.array([rng.uniform(0.8, 1.1), 1, rng.uniform(0.8, 1.1)])
        mix = rng.uniform(0.3, 1) * bare[..., None]
        image = (image * (1 - mix) + tone * image[bare].mean() * mix).astype(np.float32) if bare.any() else image

    # The bed's own light, taken from the plate, falls on what is laid there too.
    small = cv2.resize(image, (72, 72), interpolation=cv2.INTER_AREA)
    seen = cv2.resize(bare.astype(np.uint8), (72, 72), interpolation=cv2.INTER_NEAREST).astype(np.float32)
    weight = cv2.GaussianBlur(seen, (0, 0), 7) + 1e-3
    light = np.stack([cv2.GaussianBlur(small[..., c] * seen, (0, 0), 7) / weight for c in range(3)], axis=-1)
    level = light[seen > 0].mean(axis=0) if seen.any() else np.ones(3) * 0.6
    light = np.where(seen[..., None] > 0, light, level)
    light = cv2.resize(cv2.GaussianBlur(light, (0, 0), 3), (n, n)).astype(np.float32)
    # Paper has no glare, so it can be as dark as the plate beside it, or darker.
    share = rng.uniform(0, 1) if rng.random() < 0.6 else 0.0
    light = (light * share + level * (1 - share)) * (rng.uniform(1.05, 1.7) if rng.random() < 0.6 else rng.uniform(0.82, 1.15))
    light = light.astype(np.float32) * (0.93 / max(0.93, float(light.max()) * 0.95))

    if not easy and rng.random() < 0.4:                 # things on the floor beside the bed do not matter
        for _ in range(int(rng.integers(1, 4))):
            x, y = [(rng.uniform(-24, 264), rng.uniform(232, 256)), (rng.uniform(-24, 4), rng.uniform(30, 250)), (rng.uniform(244, 264), rng.uniform(30, 250))][rng.integers(3)]
            a, size = rng.uniform(0, np.pi), rng.uniform(4, 22, 2)
            corner = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]]) * size @ np.array([[np.cos(a), np.sin(a)], [-np.sin(a), np.cos(a)]]) + [x, y]
            blot = _poly((n, n), corner, k) * (labels == BACKGROUND)
            _blend(image, rng.uniform(0.02, 0.9, 3) if rng.random() < 0.5 else np.ones(3) * rng.uniform(0.01, 0.2), blot)
            if rng.random() < 0.4:                      # a screen or a lamp: it shines by itself, and on what is near it
                tone = np.array([(1.0, 0.25, 0.3), (0.1, 0.15, 1.0), (0.1, 0.6, 1.0), (1.0, 0.3, 0.9), (0.9, 1.0, 1.0)][rng.integers(5)]) * rng.uniform(0.4, 1.3)
                _blend(image, tone, blot)
                glow = cv2.GaussianBlur(cv2.resize(blot.astype(np.float32), (144, 144), interpolation=cv2.INTER_AREA), (0, 0), rng.uniform(3, 14))
                image += cv2.resize(glow, (n, n))[..., None] * (tone * rng.uniform(0.1, 0.8)).astype(np.float32)

    truth: dict = {"sees": want if want in ("empty", "hand", "dark") else ("unsure" if want == "cover" else "page"),
                   "kind": None, "corners": None, "apparent": None, "written": 0.0, "turned": 0.0, "height": 0.0, "rows": [], "facing": None}
    whole = np.zeros((n, n), np.float32)
    has_page = want == "page" or (want in ("hand", "dark") and rng.random() < 0.8)
    if want == "cover" or has_page:
        wide, long = [(165.0, 205.0), (148.0, 210.0), (170.0, 203.0), (140.0, 200.0), (120.0, 170.0), (105.0, 148.0), (176.0, 206.0)][rng.choice(7, p=[0.4, 0.2, 0.12, 0.08, 0.08, 0.04, 0.08])]
        wide += rng.uniform(-4, 4); long += rng.uniform(-3, 3)
        wide, long = fixed.get("size", (wide, long))
        height = float(rng.choice([0.1, rng.uniform(0.5, 9)], p=[0.25, 0.75]))
        turned = fixed.get("turned", float(rng.normal(0, 2.2) if rng.random() < 0.8 else rng.uniform(-40, 40)))
        facing = fixed.get("facing", rng.choice(["left", "right", None], p=[0.45, 0.2, 0.35]))
        a = np.radians(turned)
        spin = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
        spare = max(0.0, 220 - wide)
        middle = np.array([PLATE[0] + wide / 2 + rng.uniform(-6, spare + 6) if facing is None else
                           (PLATE[2] - wide / 2 - rng.uniform(-6, min(45, spare + 6)) if facing == "left" else PLATE[0] + wide / 2 + rng.uniform(-6, min(45, spare + 6))),
                           PLATE[1] + long / 2 + rng.uniform(-4, max(4, 224 - long))])
        flat = (np.array([[0, 0], [wide, 0], [wide, long], [0, long]]) - [wide / 2, long / 2]) @ spin.T + middle
        grow = 1 / (1 - height / LENS)
        apparent = CENTRE + (flat - CENTRE) * grow
        kind = fixed.get("kind", str(rng.choice(["squared", "ruled", "plain"], p=[0.6, 0.2, 0.2])))
        filled = fixed.get("rows", float(rng.choice([0, rng.uniform(0.05, 1), 1], p=[0.35, 0.45, 0.2])))
        paper = lambda: _smooth(rng, n, int(rng.integers(2, 5)), 0.93, 1.05)[..., None]

        def beside(sign, near, reach, drop):
            """Corners of a leaf joined to one side of the page."""
            unit = spin @ np.array([1.0, 0]); down = spin @ np.array([0, 1.0])
            i, j = (0, 3) if sign < 0 else (1, 2)
            a_, b_ = apparent[i] + down * near, apparent[j] + down * near
            outer = [a_ + sign * unit * reach + down * drop, b_ + sign * unit * reach - down * drop * 0.3]
            return np.array([outer[0], a_, b_, outer[1]]) if sign < 0 else np.array([a_, outer[0], outer[1], b_])

        body = _poly((n, n), apparent, k)
        _shadow(image, body, k, rng.uniform(-3, 3), rng.uniform(-3, 3), rng.uniform(0.8, 5), rng.uniform(0.1, 0.55))
        if want == "cover":                             # a closed notebook: paper-sized, but nothing to write on
            colour = np.array([rng.uniform(0.05, 0.9) for _ in range(3)])
            colour[rng.integers(3)] *= 0.4
            sheet = np.ones((int(long * k), int(wide * k), 3), np.float32) * colour.astype(np.float32)
            for _ in range(int(rng.integers(0, 7))):
                p = [tuple(int(v) for v in rng.uniform(0, wide * k, 2)) for _ in range(2)]
                cv2.ellipse(sheet, p[0], (int(rng.uniform(5, 60) * k), int(rng.uniform(5, 60) * k)), rng.uniform(0, 180), 0, 360, rng.uniform(0, 1, 3).tolist(), -1)
            if rng.random() < 0.5:
                cv2.rectangle(sheet, (int(wide * 0.25 * k), int(long * 0.2 * k)), (int(wide * 0.75 * k), int(long * 0.42 * k)), (0.95, 0.95, 0.95), -1)
            _lay(image, sheet, k, apparent, light, labels, OTHER, rng.uniform(0, 6))
        else:
            margin = fixed.get("margin", rng.choice(["left", "right", None], p=[0.35, 0.35, 0.3]) if kind != "plain" else None)
            if height > 1 and rng.random() < 0.7:       # leaves and cover under this one show at the rims
                for _ in range(int(rng.integers(1, 4))):
                    rim = apparent + rng.uniform(-0.8, 3, 2) * [rng.choice([-1, 1]), 1]
                    shade = np.ones((8, 8, 3), np.float32) * (rng.uniform(0.6, 1) if rng.random() < 0.7 else rng.uniform(0.1, 0.9, 3)).__mul__(1.0)
                    _lay(image, shade.astype(np.float32), k, rim, light, labels, OTHER, rng.uniform(0, 4))
            if facing:
                sign = -1 if facing == "left" else 1
                blank = rng.random() < 0.35             # the inside of the cover
                reach = wide * rng.uniform(0.6, 1.02) if rng.random() < 0.85 else rng.uniform(8, 60)
                sheet, _ = draw_sheet(rng, wide, long, "plain" if blank else kind, 0 if blank else float(rng.uniform(0, 1)), min(k, 3), margin)
                if rng.random() < 0.5:                  # it does not lie flat: light and shade run along the bend
                    at = np.linspace(0, 1, sheet.shape[1]) * rng.uniform(2, 7) + rng.uniform(0, 6)
                    sheet = sheet * (1 - rng.uniform(0.05, 0.3) * (1 + np.sin(at)))[None, :, None].astype(np.float32)
                _lay(image, sheet, k, beside(sign, rng.uniform(-1, 3), reach, rng.uniform(-2, 9)), light * paper() * rng.uniform(0.8, 1.04), labels, OTHER, rng.uniform(0, 8))
            page = np.random.default_rng(fixed.get("leaf", int(rng.integers(2 ** 31))))
            sheet, rows = draw_sheet(page, wide, long, kind, filled, k, margin, mirrored_through=page.random() < 0.4)
            if facing:                                  # the leaf rises to the binding, and the light changes there
                across = np.arange(sheet.shape[1]) / k
                across = across if facing == "left" else across[::-1]
                sheet *= (1 - rng.uniform(0.05, 0.35) * np.exp(-across / rng.uniform(1.0, 14)))[None, :, None].astype(np.float32)
            soft = _lay(image, sheet, k, apparent, light * paper(), labels, PAGE, rng.uniform(0, 5) if facing is None or rng.random() < 0.4 else 0)
            whole = np.maximum(whole, soft)
            truth.update(kind=kind, corners=flat.tolist(), apparent=apparent.tolist(), turned=turned, height=height, facing=facing,
                         rows=rows["rows"], lines_mm=rows["lines_mm"], pitch=rows["pitch"])
            truth["written"] = share_written(rows["rows"])
            straps = fixed.get("straps", rng.choice(["two", "one", "none", "holders"], p=[0.6, 0.1, 0.24, 0.06]))
            if straps == "holders":
                _holders(rng, image, labels, k, light, apparent)
            elif straps != "none":
                places = [middle[0] - wide / 2 + rng.uniform(2, 18), middle[0] + wide / 2 - rng.uniform(2, 18)]
                for x in places[: 2 if straps == "two" else 1] if rng.random() < 0.5 else places[-(2 if straps == "two" else 1):]:
                    _strap(rng, image, labels, k, light, x, loose=want == "hand" and rng.random() < 0.3)
    elif rng.random() < 0.45:
        for _ in range(int(rng.integers(1, 3))):
            _strap(rng, image, labels, k, light, rng.uniform(20, 228), loose=rng.random() < 0.4)
    if want == "hand":
        things = rng.random() < (0.22 if hands else 0.15)
        n_hands = 1 if things or rng.random() < 0.65 else 2
        area, tries = 0.0, 0
        saved = image.copy(), labels.copy()
        while area < 150 and tries < 6:                 # a square centimetre and a half at least is in view and over the plate
            image[:], labels[:] = saved
            tries += 1
            for _ in range(n_hands):
                if things:
                    _thing(rng, image, labels, k, light, np.array([rng.uniform(25, 225), rng.uniform(15, 215)]))
                    continue
                side = rng.choice(["front", "left", "right"], p=[0.5, 0.25, 0.25])
                deep = rng.uniform(-45, 110)
                at, toward = {"front": ([rng.uniform(5, 245), 223 - deep], [rng.normal(0, 0.5), -1]), "left": ([14 + deep, rng.uniform(20, 230)], [1, rng.normal(-0.3, 0.5)]),
                              "right": ([234 - deep, rng.uniform(20, 230)], [-1, rng.normal(-0.3, 0.5)])}[side]
                _hand(rng, image, labels, k, light, hands, np.array(at, float), toward, fixed.get("moving"))
            over = labels == HAND
            j, i = int((PLATE[1] - Y0) * k), int((PLATE[0] - X0) * k)
            area = over[j:j + int(220 * k), i:i + int(220 * k)].sum() / k ** 2
        truth["hand_mm2"] = float(area)
        if area < 150:
            truth["sees"] = "unsure"
    if not raw:
        image = expose(rng, image, k, want == "dark", easy)
    return Scene(image, labels, (whole > 0.5).astype(np.uint8), truth)


def share_written(rows) -> float:
    """Share of the rows in use. A single empty row between two lines of writing is line spacing and counts as used."""
    rows = np.asarray(rows, bool)
    if not len(rows):
        return 0.0
    used = rows.copy()
    used[1:-1] |= rows[:-2] & rows[2:]
    return float(used.mean())
