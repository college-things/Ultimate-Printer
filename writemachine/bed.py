"""The phone's view of the bed as it stands: photo pixels to machine millimetres, and where the paper lies.

The phone is fixed to the frame and looks down with the bed at Y 0. The bare plate is a 220 mm square whose place
under the pen was measured, so one photo of the empty plate gives the map. No dots need to be plotted.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .registration import Camera, apply_homography, fit_homography


def upright(photo: np.ndarray) -> np.ndarray:
    """The phone hangs with its top towards the front of the machine, so its photos are upside down for a reader.
    Everything here works on the photo turned round: left is the machine's left, up is the back, as on the page."""
    return cv2.rotate(photo, cv2.ROTATE_180)

PHOTO_FOCAL_35MM = 27.0       # Pixel 6a main lens, from the photo's own EXIF


@dataclass
class Plate:
    """Where the plate's edges are in machine coordinates: the X,Y at which the pen would touch them."""
    size: float = 220.0
    left_x: float = 14.0      # X homes with the pen on the plate's right edge (X 234)
    back_y: float = 3.0       # Y homes with the pen 3 mm behind the plate's back edge

    def corners(self) -> np.ndarray:
        """On the upright photo: top left, top right, bottom right, bottom left. Y grows towards the front, so a page
        reads the same way round as the machine counts."""
        l, r, b, f = self.left_x, self.left_x + self.size, self.back_y, self.back_y + self.size
        return np.array([[l, b], [r, b], [r, f], [l, f]])


def _line(points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """A straight line through edge points, ignoring strays."""
    vx, vy, x, y = cv2.fitLine(points.astype(np.float32), cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
    point, way = np.array([x, y]), np.array([vx, vy])
    away = np.abs((points - point) @ np.array([-vy, vx]))
    kept = points[away <= max(1.5, 2 * np.median(away))]
    vx, vy, x, y = cv2.fitLine(kept.astype(np.float32), cv2.DIST_L2, 0, 0.01, 0.01).ravel()
    return np.array([x, y]), np.array([vx, vy])


def _cross(a, b) -> np.ndarray:
    (p, d), (q, e) = a, b
    t = np.linalg.solve(np.column_stack([d, -e]), q - p)[0]
    return p + t * d


def quad_corners(mask: np.ndarray) -> np.ndarray | None:
    """Corners of the biggest four-sided patch of a mask: top left, top right, bottom right, bottom left.
    Rounded or covered corners do not matter: each side is fitted along its middle and the sides are crossed."""
    contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        return None
    contour = max(contours, key=cv2.contourArea)
    if cv2.contourArea(contour) < 0.02 * mask.size:
        return None
    box = cv2.boxPoints(cv2.minAreaRect(contour))
    centre = box.mean(axis=0)
    box = np.array(sorted(box, key=lambda p: np.arctan2(p[1] - centre[1], p[0] - centre[0])))   # from top left, clockwise
    points = contour.reshape(-1, 2).astype(float)
    sides = []
    for i in range(4):
        a, b = box[i], box[(i + 1) % 4]
        length = np.linalg.norm(b - a)
        way = (b - a) / length
        along = (points - a) @ way / length
        away = np.abs((points - a) @ np.array([-way[1], way[0]]))
        near = points[(along > 0.15) & (along < 0.85) & (away < 0.08 * length)]
        if len(near) < 20:
            return None
        sides.append(_line(near))
    return np.array([_cross(sides[i - 1], sides[i]) for i in range(4)])


def _grab(photo: np.ndarray, sure: np.ndarray, sure_not: np.ndarray) -> np.ndarray:
    mask = np.full(photo.shape[:2], cv2.GC_PR_BGD, np.uint8)
    mask[sure], mask[sure_not] = cv2.GC_FGD, cv2.GC_BGD
    cv2.grabCut(photo, mask, None, np.zeros((1, 65)), np.zeros((1, 65)), 4, cv2.GC_INIT_WITH_MASK)
    return (mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD)


def find_plate(photo: np.ndarray, small: int = 1000) -> np.ndarray:
    """The bare plate's corners on a photo, in photo pixels."""
    scale = small / max(photo.shape[:2])
    view = cv2.resize(photo, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    h, w = view.shape[:2]
    y, x = np.mgrid[:h, :w]
    inside = (np.abs(x - w * 0.51) < w * 0.34) & (np.abs(y - h * 0.59) < h * 0.25)
    outside = (np.abs(x - w * 0.51) > w * 0.46) | (y > h * 0.95) | (y < h * 0.22)
    found = _grab(view, inside, outside)
    found = cv2.morphologyEx(found.astype(np.uint8), cv2.MORPH_OPEN, np.ones((9, 9)))
    corners = quad_corners(found)
    if corners is None:
        raise ValueError("the bed plate was not found: photograph it empty, with the bed at Y 0")
    sides = np.linalg.norm(np.roll(corners, -1, axis=0) - corners, axis=1)
    if sides.max() / sides.min() > 1.12:
        raise ValueError(f"what was found is not the square plate (sides {np.round(sides / scale)} px)")
    return (corners + 0.5) / scale - 0.5


def calibrate_from_plate(photo: np.ndarray, plate: Plate = Plate()) -> tuple[Camera, float]:
    """The camera's map from one photo of the bare plate, and how far from square the plate came out, in mm."""
    return _camera_from(find_plate(photo), photo.shape, plate)


def _camera_from(corners: np.ndarray, shape: tuple, plate: Plate) -> tuple[Camera, float]:
    to_bed = fit_homography(corners, plate.corners())
    pixels_per_mm = float(np.mean(np.linalg.norm(np.roll(corners, -1, axis=0) - corners, axis=1))) / plate.size
    focal = float(np.hypot(*shape[:2])) * PHOTO_FOCAL_35MM / 43.27
    middle = np.array([[shape[1] / 2, shape[0] / 2]])
    centre = apply_homography(to_bed, middle)[0]
    # Four points always fit a homography, so the check is the plate's diagonals in a plain scaled view.
    diagonals = np.linalg.norm(corners[[0, 1]] - corners[[2, 3]], axis=1) / pixels_per_mm
    return Camera(to_bed, height_mm=focal / pixels_per_mm, centre=(float(centre[0]), float(centre[1])), bed_y_at_photo=0.0), \
        float(abs(diagonals[0] - diagonals[1]))


def _nearby_pairs(here, here_signs, there, there_signs, pairs: list) -> list:
    """More and surer pairs once it is known roughly how the phone was turned and shifted: each old place is looked for
    only close to where it should be now, so scratches that look alike elsewhere no longer spoil the match."""
    if len(pairs) < 8:
        return []
    a, b = there[[p[1] for p in pairs]].astype(np.float32), here[[p[0] for p in pairs]].astype(np.float32)
    rough, kept = cv2.estimateAffinePartial2D(a, b, ransacReprojThreshold=25, maxIters=20000)
    if rough is None or kept.sum() < 8:
        return []
    to_here = np.vstack([rough, [0, 0, 1]])
    for reach, off in ((45, 18), (30, 10), (20, 6)):
        at, cells = apply_homography(to_here, there), {}
        for i, cell in enumerate(map(tuple, (here // reach).astype(int))):
            cells.setdefault(cell, []).append(i)
        found = {}
        for j, place in enumerate(at):
            x, y = (place // reach).astype(int)
            near = [i for dx in (-1, 0, 1) for dy in (-1, 0, 1) for i in cells.get((x + dx, y + dy), ())]
            near = [i for i in near if np.hypot(*(here[i] - place)) < reach]
            if len(near) < 2:
                continue
            unlike = np.linalg.norm(here_signs[near] - there_signs[j], axis=1)
            first, second = np.argpartition(unlike, 1)[:2]
            if unlike[first] < 0.9 * unlike[second] and unlike[first] < found.get(near[first], (np.inf,))[0]:
                found[near[first]] = float(unlike[first]), j
        pairs = [(i, j) for i, (_, j) in found.items()]
        if len(pairs) < 30:
            return []
        to_here, kept = cv2.findHomography(there[[p[1] for p in pairs]], here[[p[0] for p in pairs]], cv2.RANSAC, off,
                                           maxIters=20000, confidence=0.999)
        if to_here is None:
            return []
        pairs = [p for p, k in zip(pairs, kept.ravel()) if k]
    return pairs


def calibrate_from_known(photo: np.ndarray, known: np.ndarray, known_camera: Camera, plate: Plate = Plate(),
                         small: int = 2000) -> tuple[Camera, float]:
    """The camera's map while something lies on the plate, by the scratches and stains that still show around it. `known`
    is a photo of the empty plate with its map. Also says by how many mm the matched places miss each other."""
    def places(picture, camera):
        scale = small / max(picture.shape[:2])
        grey = cv2.cvtColor(cv2.resize(picture, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        grey = cv2.createCLAHE(4, (12, 12)).apply(grey)   # the light may be quite another one
        mask = None
        if camera is not None:                            # only the plate: the frame around it stands higher or lower
            y, x = np.mgrid[:grey.shape[0], :grey.shape[1]]
            at = camera.machine(np.stack([(x + 0.5) / scale, (y + 0.5) / scale], axis=-1))
            (l, b), (r, f) = plate.corners()[0], plate.corners()[2]
            mask = ((at[..., 0] > l + 1) & (at[..., 0] < r - 1) & (at[..., 1] > b + 1) & (at[..., 1] < f - 1)).astype(np.uint8)
        points, signs = cv2.SIFT_create(12000, contrastThreshold=0.02).detectAndCompute(grey, mask)
        return (np.array([p.pt for p in points]) + 0.5) / scale, signs

    here, here_signs = places(photo, None)
    there, there_signs = places(known, known_camera)
    # The squares of a page are all alike and match anything. A knock moves the phone by a few mm: what lies further from
    # its old place on the photo is no match, and one place answers to one only.
    nearest = {}
    for first, second in cv2.BFMatcher().knnMatch(here_signs, there_signs, k=2):
        apart = np.linalg.norm(here[first.queryIdx] - there[first.trainIdx])
        if first.distance < 0.85 * second.distance and apart < 0.04 * max(photo.shape[:2]):
            if first.trainIdx not in nearest or first.distance < nearest[first.trainIdx].distance:
                nearest[first.trainIdx] = first
    pairs = [(p.queryIdx, p.trainIdx) for p in nearest.values()]
    pairs = _nearby_pairs(here, here_signs, there, there_signs, pairs) or pairs
    if len(pairs) < 30:
        raise ValueError("too little of the bed plate can be seen: take everything off it and calibrate again")
    a = here[[p[0] for p in pairs]]
    b = known_camera.machine(there[[p[1] for p in pairs]])
    to_bed, good = cv2.findHomography(a, b, cv2.RANSAC, 0.5, maxIters=20000, confidence=0.999)
    good = good.ravel().astype(bool) if to_bed is not None else np.zeros(len(a), bool)
    spread = np.ptp(b[good], axis=0) if good.any() else np.zeros(2)
    if good.sum() < 25 or spread.min() < 0.7 * plate.size:
        raise ValueError("too little of the bed plate can be seen: take everything off it and calibrate again")
    miss = float(np.sqrt(np.mean(np.sum((apply_homography(to_bed, a[good]) - b[good]) ** 2, axis=1))))
    corners = apply_homography(np.linalg.inv(to_bed), plate.corners())
    return _camera_from(corners, photo.shape, plate)[0], miss


def shift_of_plate(known: np.ndarray, now: np.ndarray, most: float = 0.025) -> np.ndarray:
    """How a photo of the plate lies over an earlier one, as a homography from its pixels, though a notebook covers most of it
    and the phone has slipped a little: by up to `most` of the photo's height. The bed must stand where it stood."""
    try:                                              # it mostly goes a little, and a short look finds fewer false places
        return _shift_of_plate(known, now, min(most, 0.011))
    except ValueError:
        if most <= 0.011:
            raise
    return _shift_of_plate(known, now, most)


def _shift_of_plate(known: np.ndarray, now: np.ndarray, most: float) -> np.ndarray:
    known, now = (cv2.cvtColor(p, cv2.COLOR_BGR2GRAY) if p.ndim == 3 else p for p in (known, now))
    if known.shape != now.shape:
        raise ValueError("the photos are not of one size")
    h, w = known.shape
    half, far, step = round(0.0174 * h), round(most * h), round(0.015 * h)
    here, there = [], []
    for y in range(int(0.24 * h), h - half - far, step):
        for x in range(int(0.08 * w) + half, w - half - far, step):
            # Around the notebook; what does not look the same in both, a match elsewhere among them, is left out below.
            if 0.22 * w < x < 0.83 * w and not 0.845 * h < y < 0.905 * h:
                continue
            piece = known[y - half:y + half, x - half:x + half]
            if y - half - far < 0 or x - half - far < 0 or piece.std() < 6:
                continue
            likeness = cv2.matchTemplate(now[y - half - far:y + half + far, x - half - far:x + half + far], piece, cv2.TM_CCOEFF_NORMED)
            _, best, _, (i, j) = cv2.minMaxLoc(likeness)
            if best < 0.93 or not (0 < i < 2 * far and 0 < j < 2 * far):
                continue
            fine = lambda low, top, high: (low - high) / (2 * (low - 2 * top + high) - 1e-9)
            here.append((x, y))
            there.append((x + i - far + fine(*(float(v) for v in likeness[j, i - 1:i + 2])), y + j - far + fine(*(float(v) for v in likeness[j - 1:j + 2, i]))))
    here, there = np.float64(here).reshape(-1, 2), np.float64(there).reshape(-1, 2)
    unknown = "the phone or the bed is not where it was"
    if len(here):                                     # a phone that slips takes the whole plate along: matches elsewhere are false
        went = there - here
        alike = np.linalg.norm(went - np.median(went, axis=0), axis=1) < 0.005 * h
        here, there = here[alike], there[alike]
        slip = float(np.hypot(*np.median(went, axis=0)))  # the lens bends the picture a little otherwise in another place
    if len(here) < 30:
        raise ValueError(unknown)
    shift, good = cv2.findHomography(here, there, cv2.RANSAC, 1.5 * h / 4032 + 0.03 * slip)
    good = np.zeros(len(here), bool) if good is None else good.ravel() > 0
    if good.sum() < 30 or good.mean() < 0.6 or np.ptp(here[good, 0]) < 0.6 * w or np.ptp(here[good, 1]) < 0.35 * h:
        raise ValueError(unknown)
    return shift


def follow(known: np.ndarray, now: np.ndarray, camera: Camera) -> tuple[Camera, float]:
    """The camera's map after the phone has slipped, from a photo of the time when `camera` was right; and by how many
    pixels the plate moved in the photo. The lens itself went aside by a millimetre or two, which paper a few millimetres
    above the plate does not show."""
    shift = shift_of_plate(known, now)
    h, w = known.shape[:2]
    places = np.float64([[[0.1 * w, 0.25 * h], [0.9 * w, 0.25 * h], [0.9 * w, 0.88 * h], [0.1 * w, 0.88 * h]]])
    went = float(np.linalg.norm(cv2.perspectiveTransform(places, shift) - places, axis=2).max())
    to_bed = camera.to_bed @ np.linalg.inv(shift)
    return Camera(to_bed / to_bed[2, 2], camera.height_mm, camera.centre, camera.bed_y_at_photo), went


def find_paper(photo: np.ndarray, camera: Camera, plate: Plate = Plate(), small: int = 1400) -> np.ndarray | None:
    """Corners of a sheet on the plate, in machine mm: top left of the page as read from the front, then clockwise.
    None when the plate looks empty. White paper is evenly bright once its printed lines are closed over; the plate
    is stained and scratched."""
    scale = small / max(photo.shape[:2])
    view = cv2.resize(photo, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    # Printed lines and writing are thin and dark: closing covers them with the paper's own colour.
    clean = cv2.medianBlur(cv2.morphologyEx(view, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))), 5)
    light = cv2.cvtColor(clean, cv2.COLOR_BGR2LAB)[..., 0].astype(float)
    rough = cv2.GaussianBlur(np.abs(light - cv2.GaussianBlur(light, (0, 0), 4)), (0, 0), 5)
    h, w = light.shape
    y, x = np.mgrid[:h, :w]
    machine = camera.machine(np.stack([(x + 0.5) / scale, (y + 0.5) / scale], axis=-1))
    over = (machine[..., 0] > plate.left_x - 60) & (machine[..., 0] < plate.left_x + plate.size + 60) & (machine[..., 1] > plate.back_y - 1)
    # A big sheet is more than half of the view, so the middle brightness may already be the paper's own.
    middle, bright = np.percentile(light[over], [60, 95])
    smooth = over & (rough < 1.2) & (light > min(middle, bright * 0.75))
    smooth = cv2.morphologyEx(smooth.astype(np.uint8), cv2.MORPH_OPEN, np.ones((31, 31)))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(smooth)
    if count < 2:
        return None
    biggest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    pixels_per_mm = float(np.sqrt(abs(np.linalg.det(np.linalg.inv(camera.to_bed)[:2, :2])))) * scale
    if stats[biggest, cv2.CC_STAT_AREA] < 60 * 60 * pixels_per_mm ** 2:
        return None
    sure = cv2.erode((labels == biggest).astype(np.uint8), np.ones((15, 15))).astype(bool)
    found = _grab(clean, sure, ~over)
    found = cv2.morphologyEx(found.astype(np.uint8), cv2.MORPH_OPEN, np.ones((21, 21)))
    corners = quad_corners(found)
    if corners is None:
        return None
    # A real sheet fills its own four sides; stains on the plate do not.
    filled = found.sum() / max(1.0, cv2.contourArea(corners.astype(np.float32)))
    page = camera.machine((corners + 0.5) / scale - 0.5)
    sides = np.linalg.norm(np.roll(page, -1, axis=0) - page, axis=1)
    if not 0.93 < filled < 1.07 or sides.min() < 80 or max(abs(sides[0] - sides[2]), abs(sides[1] - sides[3])) > 6:
        return None
    return page
