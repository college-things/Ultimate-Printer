"""A sheet the machine writes to find its own pen settings.

Eight rows of the same test line, each written with a different setting. Photograph the sheet; every row is
then followed over the ink the way a page is checked, and the row that is whole with the least force wins.
One sheet replaces an afternoon of trying values by hand, and works from a phone photo of paper laid down
by eye.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from . import simulate, verify
from .plan import PagePlan, Word
from .strokes import Stroke

ROW_PITCH = 15.0      # mm between rows: three cells, so rows sit on grid lines
ROW_TOP = 16.0        # baseline of the first row
SHEET_WIDTH = 112.0   # narrow enough to fit beside the red margin of a school notebook page
PIXELS_PER_MM = 12.0


def row_strokes(index: int, line_mm: float = 0.42) -> list[Stroke]:
    """One row: a run of joined loops like cursive, six short dashes (the first millimetre of each is what a
    late pen misses), a zigzag with sharp corners, and three dots. `index` shifts it down the sheet."""
    y = ROW_TOP + index * ROW_PITCH
    out = []

    def add(points, mark=False):
        points = np.asarray(points, dtype=float)
        out.append(Stroke(points, np.full(len(points), line_mm), word=index, is_mark=mark))

    # Row marker: as many ticks as the row's number, so a row can be named when looking at the paper.
    for k in range(index + 1):
        x = 2.0 + (k % 4) * 1.2
        add([[x, y - 4.0 + (k // 4) * 2.5], [x, y - 2.2 + (k // 4) * 2.5]])
    t = np.linspace(0, 5 * 2 * np.pi, 300)                      # five loops leaning right, like «еее»
    add(np.column_stack([12 + t * 0.9 + 2.2 * np.sin(t), y - 2.0 * (1 - np.cos(t))]))
    for k in range(6):                                          # dashes
        add([[46 + k * 5.0, y - 1.0 - (k % 2) * 2.0], [46 + k * 5.0 + 3.5, y - 1.0 - (k % 2) * 2.0]])
    add([[80 + i * 2.5, y - (i % 2) * 4.0] for i in range(7)])  # zigzag
    for k in range(3):                                          # dots
        add([[100 + k * 2.5, y - 2.0], [100 + k * 2.5 + 0.1, y - 1.95]], mark=True)
    return out


def anchor_strokes(rows: int, line_mm: float = 0.42) -> list[Stroke]:
    """Three marks unlike anything in the rows: a crossed square top right, a triangle bottom left, an hourglass bottom right.
    Every row looks like every other, so a sheet whose first rows left no ink could be read one row out; the marks,
    always written at the firmest setting, fix where the sheet is and how it is turned."""
    bottom = ROW_TOP + (rows - 1) * ROW_PITCH + 5.0
    shapes = [
        [[102, 1], [108, 1], [108, 7], [102, 7], [102, 1], [108, 7]],
        [[2, bottom], [8, bottom + 6], [2, bottom + 6], [2, bottom]],
        # A third, at the bottom right: an hourglass. With three marks the reader can take out stretch that differs
        # between across and down, which Inkwell's fit of the grid shows from one picture to the next.
        [[102, bottom], [108, bottom], [102, bottom + 6], [108, bottom + 6], [102, bottom]],
    ]
    return [Stroke(np.asarray(points, dtype=float), np.full(len(points), line_mm), word=-1) for points in shapes]


@dataclass
class Sheet:
    variants: list[dict]                       # one setting per row, e.g. {"press_mm": 0.4, "land_lead_mm": 0.6}
    rows: list[list[Stroke]] = field(default_factory=list)

    def __post_init__(self):
        self.rows = [row_strokes(i) for i in range(len(self.variants))]

    @property
    def anchors(self) -> list[Stroke]:
        return anchor_strokes(len(self.variants))

    @property
    def strokes(self) -> list[Stroke]:
        return self.anchors + [s for row in self.rows for s in row]

    def plan(self, anchors_only: bool = False) -> PagePlan:
        """The whole sheet as a page, so a photo of it can be found and followed like any written page."""
        width = int(SHEET_WIDTH * PIXELS_PER_MM)
        height = int((ROW_TOP + (len(self.rows) - 1) * ROW_PITCH + 14.0) * PIXELS_PER_MM)
        ink = simulate.render(self.anchors if anchors_only else self.strokes, (height, width), PIXELS_PER_MM, tip_mm=0.42)
        words = [Word(f"row {i + 1}", 0.0, ROW_TOP + i * ROW_PITCH - 7.0, SHEET_WIDTH, 9.0, ROW_TOP + i * ROW_PITCH) for i in range(len(self.rows))]
        return PagePlan(ink=ink, pixels_per_mm=PIXELS_PER_MM, cell_mm=5.0, u0=0.0, v0=0.0, stroke_mm=0.42, words=words)


def _peaks(scores: np.ndarray, count: int, clear: int) -> list[tuple[float, int, int]]:
    """The best few places in a match map, no two closer than `clear` pixels."""
    scores = scores.copy()
    found = []
    for _ in range(count):
        _, best, _, (x, y) = cv2.minMaxLoc(scores)
        if best <= 0:
            break
        found.append((float(best), x, y))
        scores[max(0, y - clear):y + clear + 1, max(0, x - clear):x + clear + 1] = -1
    return found


def _frame_by_anchors(sheet: "Sheet", plan: PagePlan, seen: np.ndarray, tolerance_mm: float = 2.5):
    """Finds the two anchor marks on the photographed ink and brings the sheet into the plan's frame, turned
    upright. Each mark is looked for by itself; a pair only counts if the two lie as far apart as they were written.
    Returns (ink in the plan's frame or None, how well the marks matched)."""
    ppmm = plan.pixels_per_mm
    margin = int(2 * ppmm)
    anchors = sheet.plan(anchors_only=True).ink
    patches = []
    for stroke in sheet.anchors:
        x0, y0 = (stroke.points.min(axis=0) * ppmm).astype(int) - margin
        x1, y1 = (stroke.points.max(axis=0) * ppmm).astype(int) + margin
        x0, y0 = max(0, x0), max(0, y0)
        patches.append((anchors[y0:y1, x0:x1], x0, y0))
    blur = lambda image: cv2.GaussianBlur(image, (0, 0), 1.2)
    field = blur(seen)
    candidates = []
    for patch, x0, y0 in patches:
        if field.shape[0] < patch.shape[0] or field.shape[1] < patch.shape[1]:
            return None, 0.0
        scores = cv2.matchTemplate(field, blur(patch), cv2.TM_CCOEFF_NORMED)
        candidates.append([(score, float(x), float(y)) for score, x, y in _peaks(scores, 12, margin)])
    # Paper laid down by hand is always turned a little, and Inkwell's fit of the printed grid differs by a percent
    # or two from photo to photo. So the first two marks are paired by how far apart they lie (within 5%) and roughly
    # which way; the third is then looked for where those two say it should be, and the three together give the
    # map from plan to photo, stretch and skew included.
    corners = [np.array(p[1:], dtype=float) for p in patches]
    wanted = corners[1] - corners[0]
    best = None
    for score_a, ax, ay in candidates[0]:
        for score_b, bx, by in candidates[1]:
            found = np.array([bx - ax, by - ay])
            size = float(np.linalg.norm(found) / np.linalg.norm(wanted))
            turn = np.degrees(np.arctan2(found[1], found[0]) - np.arctan2(wanted[1], wanted[0]))
            turn = (turn + 180) % 360 - 180
            if abs(size - 1) <= 0.05 and abs(turn) <= 8 and min(score_a, score_b) > 0.35:
                quality = min(score_a, score_b)
                if best is None or quality > best[0]:
                    best = (quality, np.array([ax, ay]), np.array([bx, by]), turn, size)
    if best is None:
        return None, max([c[0] for group in candidates for c in group], default=0.0)
    quality, found_a, found_b, turn, size = best
    a = np.radians(turn)
    rotation = size * np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
    matrix = np.column_stack([rotation, found_a - rotation @ corners[0]])
    expected_c = rotation @ (corners[2] - corners[0]) + found_a
    near = [(score, np.array([x, y])) for score, x, y in candidates[2]
            if score > 0.35 and np.linalg.norm(np.array([x, y]) - expected_c) <= tolerance_mm * 2 * ppmm]
    if near:
        found_c = max(near, key=lambda c: c[0])[1]
        matrix = cv2.getAffineTransform(np.float32(corners), np.float32([found_a, found_b, found_c])).astype(float)
    else:
        # Two marks agree but the third is not where they say: this scan's picture of the page is bent. Usable, but
        # it is marked down so that a differently cut scan of the same photo is preferred.
        quality *= 0.5
    h, w = plan.ink.shape
    framed = cv2.warpAffine(seen, matrix.astype(np.float32), (w, h), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderValue=0)
    return framed, quality


def ladder(key: str, low: float, high: float, rows: int = 8, fixed: dict | None = None) -> list[dict]:
    """Settings for the rows: one value stepped evenly from `low` to `high`, everything else as `fixed`."""
    return [{**(fixed or {}), key: round(float(v), 3)} for v in np.linspace(low, high, rows)]


@dataclass
class RowResult:
    row: int
    setting: dict
    missing: float
    late_starts: float
    width_mm: float
    score: float


def read(sheet: Sheet, seen: np.ndarray, tip_mm: float = 0.42, lighter_first: bool = True) -> tuple[list[RowResult], int | None, float]:
    """Scores every row of a photographed sheet (its flat ink from `inkplan scan`).

    Returns the rows, the index of the best one (None if the sheet was not found on the photo) and how well the
    sheet matched. Best is the first row, going from light to heavy, that is whole: under 5% of its line missing
    and no late starts. If none is whole, the one with the least missing. Writing lighter than it needs to
    keeps the line thin and the paper unmarked; heavier only hides a pen that should be primed or replaced.
    """
    plan = sheet.plan()
    framed, match = _frame_by_anchors(sheet, plan, seen)
    if framed is None:
        return [], None, match
    dx, dy, _ = verify.offset(plan.ink, framed, plan.pixels_per_mm)
    results = []
    for index, (row, setting) in enumerate(zip(sheet.rows, sheet.variants)):
        # A photographed page is never laid perfectly flat, so each row is lined up by itself where it has ink to
        # line up with; a row with too little keeps the sheet's own offset.
        y0 = max(0, int((ROW_TOP + index * ROW_PITCH - 8.0) * plan.pixels_per_mm))
        y1 = min(plan.ink.shape[0], int((ROW_TOP + index * ROW_PITCH + 3.0) * plan.pixels_per_mm))
        rx, ry, sure = verify.offset(plan.ink[y0:y1], framed[y0:y1], plan.pixels_per_mm, search_mm=1.5)
        shift = (rx, ry) if sure > 0.5 else (dx, dy)
        report = verify.ink(plan, row, framed, shift_mm=shift, tolerance_mm=0.3, wobble_mm=0.7)
        fat = max(0.0, report.width_mm / tip_mm - 1.4)
        results.append(RowResult(index + 1, setting, report.missing, report.late_starts, report.width_mm,
                                 report.missing + 0.5 * report.late_starts + 0.2 * fat))
    order = results if lighter_first else results[::-1]
    whole = [r for r in order if r.missing < 0.05 and r.late_starts < 0.1]
    best = whole[0] if whole else min(results, key=lambda r: r.score)
    return results, best.row - 1, match


def read_photo(sheet: Sheet, photo_path, work, scan, tip_mm: float = 0.42, tries: int = 4):
    """Reads a tuning sheet from a photo. `scan(photo, name, folder, attempt)` is Inkwell's page scan, which lays
    the ink flat (`job.scan_variant`).

    Inkwell's fit of the printed grid is sensitive to the exact picture, and now and then it bends one side of the
    page. So the photo is scanned up to `tries` times, each cut slightly differently, and the scan whose three
    marks agree best is the one read. Returns (rows, best row index or None, match)."""
    from pathlib import Path
    work = Path(work)
    kept = ([], None, 0.0)
    for attempt in range(tries):
        scan(str(photo_path), f"sheet{attempt + 1}", str(work), attempt)
        seen = np.asarray(cv2.imread(str(work / f"sheet{attempt + 1}.ink.png"), cv2.IMREAD_GRAYSCALE), dtype=np.float32) / 255.0
        result = read(sheet, seen, tip_mm=tip_mm)
        if result[1] is not None and (kept[1] is None or result[2] > kept[2]):
            kept = result
        elif kept[1] is None and result[2] > kept[2]:
            kept = result
        if kept[1] is not None and kept[2] >= 0.7:
            break
    return kept


# What each kind of machine can vary, lightest first.
LADDERS = {
    "old": {"pen_down_z": (0.9, 0.2)},                                  # the Z the pen writes at: lower presses harder
    "klipper": {"press_mm": (0.2, 0.9), "land_lead_mm": (0.0, 1.4), "draw_speed": (70.0, 20.0)},
}


def program(sheet: Sheet, backend: str, placer, profile, machine=None, plotter=None):
    """G-code that writes the sheet, each row with its own setting. `backend` is 'old' or 'klipper'."""
    from dataclasses import replace

    from . import gcode, kinematics, legacy
    lines: list[str] = []
    seconds = ink = 0.0
    low, high = np.array([np.inf, np.inf]), np.array([-np.inf, -np.inf])
    # The anchors first, at the firmest setting on the sheet (the last row's), so they mark even if light rows do not.
    for index, (row, setting) in enumerate([(sheet.anchors, sheet.variants[-1])] + list(zip(sheet.rows, sheet.variants)), start=-1):
        if backend == "klipper":
            row_profile = replace(profile, history=[], **setting)
            part = gcode.write_page(kinematics.plan_page(row, row_profile, seed=index + 1), placer, row_profile, machine,
                                    title=f"tuning row {index + 1}: {setting}", prime=index == -1)
        else:
            part = legacy.write_page(row, placer, replace(plotter, **setting), profile, title=f"tuning row {index + 1}: {setting}")
        lines += part.lines
        seconds += part.seconds
        ink += part.ink_mm
        low, high = np.minimum(low, part.bounds[:2]), np.maximum(high, part.bounds[2:])
    result = gcode.Program(lines=lines, seconds=seconds, ink_mm=ink, bounds=(float(low[0]), float(low[1]), float(high[0]), float(high[1])))
    return result
