"""How high the head is, told from a photo.

Z cannot find its switch with a long pen in the holder, and after a power cut nobody knows how high the pen was. But the
phone looks down from above, so a head that is higher stands farther from the middle of the photo: by 3 to 7 pixels for
every millimetre. A photo of the parked head from when its height was known tells the rest: three tries on the machine, from
7.5, 12 and 22 mm, were off by 0.1 mm at most.
"""
from __future__ import annotations

from typing import Callable

import cv2
import numpy as np

from .bed import shift_of_plate
from .registration import Camera, apply_homography

# Parts of the parked head in the upright photo: x, y, width, height as shares of its size. No pen in them, nor its shadow.
PARTS = {"holder": (0.784, 0.238, 0.168, 0.109), "screw": (0.946, 0.330, 0.038, 0.064), "rail": (0.873, 0.074, 0.106, 0.139)}
PLATE = (0.083, 0.856, 0.089, 0.062)            # its near corner: the same at every height, unless the phone has moved
ASIDE = 8.0                                     # pixels: by about so much more than the plate the head moves then
FAR = 0.05                                      # of the photo's height: as far as a part is looked for from its place
TALL = 4032                                     # pixels: the phone's photos
STEP = 3.0                                      # mm down between the first two photos
ALIKE = 0.6                                     # the least likeness of a part that is far off, and of one in its place
SAME = 0.93
HEAD = 60.0                                     # mm above the plate: about where those parts are when the head is parked
MOST = 21.0                                     # mm the head may be brought down in all
LEAST = 7.0                                     # and up


def _cut(photo: np.ndarray, part) -> tuple[slice, slice]:
    h, w = photo.shape[:2]
    x, y, wide, high = part
    return slice(int(y * h), int((y + high) * h)), slice(int(x * w), int((x + wide) * w))


def _peak(v: np.ndarray, i: int) -> float:
    if not 0 < i < len(v) - 1:
        return float(i)
    low, top, high = (float(a) for a in v[i - 1:i + 2])
    return i + (low - high) / (2 * (low - 2 * top + high) - 1e-9)


def _off(known: np.ndarray, now: np.ndarray, part, far: int) -> tuple[np.ndarray, float]:
    """How many pixels right and down a part went, and how much it looks like itself: 0 if it may have left the picture."""
    rows, columns = _cut(known, part)
    top, left = max(0, rows.start - far), max(0, columns.start - far)
    likeness = cv2.matchTemplate(now[top:rows.stop + far, left:columns.stop + far], known[rows, columns], cv2.TM_CCOEFF_NORMED)
    _, best, _, (x, y) = cv2.minMaxLoc(likeness)
    if x in (0, likeness.shape[1] - 1) or y in (0, likeness.shape[0] - 1):
        best = 0.0
    return np.array([_peak(likeness[y], x) + left - columns.start, _peak(likeness[:, x], y) + top - rows.start]), best


def over_a_slip(known: np.ndarray, now: np.ndarray, camera: Camera) -> tuple[float, float, int]:
    """How many mm higher than in the known photo the head is, though the phone has slipped a little since; and by how many
    pixels its parts miss that, and how many of them were seen. `camera` is the map from the time of the known photo, or near it.

    What is seen of the plate tells how the photo lies over the known one there. The head is nearer the lens and moves by
    more, nobody knows by how much; but its parts then all move alike, while a head that is higher spreads them apart."""
    h, w = known.shape[:2]
    known, now = (cv2.cvtColor(p, cv2.COLOR_BGR2GRAY) for p in (known, now))
    middle = lambda part: np.array([(part[0] + part[2] / 2) * w, (part[1] + part[3] / 2) * h])
    turned = shift_of_plate(known, now)
    lens = apply_homography(np.linalg.inv(camera.to_bed), np.array([camera.centre], float))[0]
    rows, right = [], []
    for part in PARTS.values():
        off, alike = _off(known, now, part, int(FAR * h))
        if alike < 0.75:
            continue                                      # out of the picture: it comes back when the head is lower
        at = middle(part)
        out, rest = (at - lens) / (camera.height_mm - HEAD), off - (apply_homography(turned, at[None])[0] - at)
        rows += [[out[0], 1, 0], [out[1], 0, 1]]
        right += list(rest)
    if not rows:
        raise ValueError("the head is not seen well enough to tell its height")
    rows, right = np.array(rows), np.array(right)
    # The phone did not go far, which is all there is to go by while the head is so high that one part of it is seen.
    little = np.array([[0, 1, 0], [0, 0, 1]]) / (ASIDE * h / TALL)
    found = np.linalg.lstsq(np.r_[rows, little], np.r_[right, 0, 0], rcond=None)[0]
    return float(found[0]), float(np.abs(rows @ found - right).max() * TALL / h), len(rows) // 2


def lower_over_a_slip(known: np.ndarray, camera: Camera, look: Callable[[], np.ndarray], down: Callable[[float], None]) -> float:
    """MOVES. `lower_to_known` for a phone that has slipped: the nearer the head is, the surer is the next look."""
    moved = 0.0
    for _ in range(6):
        higher, miss, parts = over_a_slip(known, look(), camera)
        if miss > 4 + abs(higher) or not -LEAST <= moved + higher <= MOST:
            break
        if abs(higher) < 0.15 and parts == len(PARTS):
            return moved
        down(higher)
        moved += higher
    raise ValueError("the head's height cannot be told from the photo")


def shifts(known: np.ndarray, now: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """How far each part stands from where it stood in the known photo: [part, x y] in pixels of a photo TALL high; and how
    much each looks like itself."""
    known, now = (cv2.cvtColor(p, cv2.COLOR_BGR2GRAY) for p in (known, now))
    if known.shape != now.shape:
        raise ValueError("the photos are not of one size")
    still, sure = _off(known, now, PLATE, int(0.01 * known.shape[0]))
    if sure < 0.8 or np.hypot(*still) * TALL > 6 * known.shape[0]:
        raise ValueError("the phone or the bed is not where it was")
    seen = [_off(known, now, part, int(FAR * known.shape[0])) for part in PARTS.values()]
    return np.array([off - still for off, _ in seen]) * (TALL / known.shape[0]), np.array([alike for _, alike in seen])


def lower_to_known(known: np.ndarray, look: Callable[[], np.ndarray], down: Callable[[float], None]) -> float:
    """MOVES. Brings a parked head down to the height it has in the photo `known`: from as much as MOST above it, or a few
    millimetres below.

    `look` takes a photo, `down` lowers the head by so many millimetres (raises it, if negative). Returns how much it was
    lowered in all."""
    off, alike = shifts(known, look())
    if alike.max() < ALIKE:
        raise ValueError("the head is not seen well enough to tell its height")
    first = {i: (0.0, off[i]) for i in range(len(off)) if alike[i] >= ALIKE}    # by part: the photo in which it was first seen
    slope: dict[int, np.ndarray] = {}                       # pixels for each millimetre, by part
    down(STEP)
    moved = STEP
    for _ in range(7):
        off, alike = shifts(known, look())
        for i in np.flatnonzero(alike >= ALIKE):
            at, was = first.setdefault(int(i), (moved, off[i]))
            if moved - at >= STEP - 0.01:                   # surest over a long way
                slope[int(i)] = (was - off[i]) / (moved - at)
        use = [i for i in slope if alike[i] >= ALIKE]
        size = sum(float((slope[i] ** 2).sum()) for i in use)
        if size < 10:                                       # nothing in the photo went the way a head that goes down does
            break
        left = sum(float((slope[i] * off[i]).sum()) for i in use) / size
        rest = max(float(np.abs(off[i] - slope[i] * left).max()) for i in use)  # what no height explains: a head moved aside
        if abs(left) < 0.15 and alike.min() > SAME and np.abs(off).max() < 4:
            return moved
        if moved + left > MOST or moved + left < -LEAST or rest > 12:
            break
        down(left)
        moved += left
    raise ValueError("the head's height cannot be told from the photo")
