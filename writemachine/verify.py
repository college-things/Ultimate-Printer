"""Looks at what the pen wrote and says what to change.

Works on the ink Inkwell finds on a photo of the page, laid flat (`inkplan scan` writes it), against the
plan's own ink and strokes. Three questions: is it where it should be, is the line whole, can it be read.
"""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from scipy import ndimage

from .plan import PagePlan
from .profile import Profile, clamp
from .strokes import Stroke


def to_plan_frame(seen: np.ndarray, plan: PagePlan, seen_u0: float, seen_v0: float, cell_pixels: int = 60) -> np.ndarray:
    """Cuts or pads the photo's flat ink so its pixels line up with the plan's."""
    h, w = plan.ink.shape
    dx = int(round((plan.u0 - seen_u0) * cell_pixels))
    dy = int(round((plan.v0 - seen_v0) * cell_pixels))
    out = np.zeros((h, w), dtype=np.float32)
    x0, y0 = max(0, dx), max(0, dy)
    x1, y1 = min(seen.shape[1], dx + w), min(seen.shape[0], dy + h)
    if x1 > x0 and y1 > y0:
        out[y0 - dy:y1 - dy, x0 - dx:x1 - dx] = seen[y0:y1, x0:x1]
    return out


def locate(seen: np.ndarray, plan: PagePlan, seen_u0: float, seen_v0: float, search_cells: int = 2,
           cell_pixels: int = 60) -> tuple[np.ndarray, tuple[int, int]]:
    """Like `to_plan_frame`, but two scans of a page may number its cells a line or two apart, so nearby
    whole-cell shifts are tried and the one where the written ink best covers the planned ink is kept.
    Returns the lined-up ink and the shift in cells that was needed."""
    small = 1 / 6
    target = cv2.GaussianBlur(cv2.resize(plan.ink, None, fx=small, fy=small, interpolation=cv2.INTER_AREA), (0, 0), 1.2)
    best = (-1.0, (0, 0), None)
    for du in range(-search_cells, search_cells + 1):
        for dv in range(-search_cells, search_cells + 1):
            framed = to_plan_frame(seen, plan, seen_u0 - du, seen_v0 - dv, cell_pixels)
            trial = cv2.GaussianBlur(cv2.resize(framed, None, fx=small, fy=small, interpolation=cv2.INTER_AREA), (0, 0), 1.2)
            score = float((target * trial).sum())
            if score > best[0]:
                best = (score, (du, dv), framed)
    return best[2], best[1]


def locate_anywhere(seen: np.ndarray, plan: PagePlan) -> tuple[np.ndarray, float]:
    """For paper that was placed by hand: the writing may sit anywhere on the photographed page, so the planned
    ink is searched for over the whole of it. Both pictures are at the same scale (Inkwell lays every page flat
    at 60 pixels to a 5 mm cell), so only the position is unknown. Returns the photographed ink cut to the
    plan's frame and how well it matched (0...1)."""
    ys, xs = np.nonzero(plan.ink > 0.3)
    if len(xs) < 50:
        return np.zeros_like(plan.ink), 0.0
    x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    small = 1 / 4
    def shrink(image):
        return cv2.GaussianBlur(cv2.resize(image, None, fx=small, fy=small, interpolation=cv2.INTER_AREA), (0, 0), 1.5)
    template = shrink(plan.ink[y0:y1, x0:x1])
    # Room all round, so writing near the photo's edge can still be found.
    pad_y, pad_x = template.shape[0] // 2, template.shape[1] // 2
    field = cv2.copyMakeBorder(shrink(seen), pad_y, pad_y, pad_x, pad_x, cv2.BORDER_CONSTANT, value=0)
    if field.shape[0] < template.shape[0] or field.shape[1] < template.shape[1] or template.std() < 1e-6:
        return np.zeros_like(plan.ink), 0.0
    scores = cv2.matchTemplate(field, template, cv2.TM_CCOEFF_NORMED)
    _, best, _, where = cv2.minMaxLoc(scores)
    # Where the plan's own top left corner falls in the photographed ink, in full-size pixels.
    left = int(round((where[0] - pad_x) / small)) - x0
    top = int(round((where[1] - pad_y) / small)) - y0
    h, w = plan.ink.shape
    framed = np.zeros((h, w), dtype=np.float32)
    sx0, sy0 = max(0, left), max(0, top)
    sx1, sy1 = min(seen.shape[1], left + w), min(seen.shape[0], top + h)
    if sx1 > sx0 and sy1 > sy0:
        framed[sy0 - top:sy1 - top, sx0 - left:sx1 - left] = seen[sy0:sy1, sx0:sx1]
    return framed, float(max(0.0, best))


def frame(seen: np.ndarray, plan: PagePlan, seen_u0: float, seen_v0: float) -> tuple[np.ndarray, str]:
    """The photographed ink lined up with the plan, by whichever way fits: on the page's own grid cells when the
    page was written through the camera's map, or searched for anywhere on the page when the paper was placed by
    hand. Returns the ink and which way was used ('grid', 'searched' or 'not found')."""
    on_grid, _ = locate(seen, plan, seen_u0, seen_v0)
    if offset(plan.ink, on_grid, plan.pixels_per_mm)[2] >= 0.45:
        return on_grid, "grid"
    searched, match = locate_anywhere(seen, plan)
    if match >= 0.3:
        return searched, "searched"
    return on_grid, "not found"


def offset(planned: np.ndarray, seen: np.ndarray, pixels_per_mm: float, search_mm: float = 2.5) -> tuple[float, float, float]:
    """How far the written ink sits from the planned ink, in millimetres (x, y), and how sure that is (0...1)."""
    scale = 0.5
    a = cv2.GaussianBlur(cv2.resize(planned, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA), (0, 0), 1.5)
    b = cv2.GaussianBlur(cv2.resize(seen, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA), (0, 0), 1.5)
    reach = int(np.ceil(search_mm * pixels_per_mm * scale))
    template = a[reach:-reach, reach:-reach]
    if template.size == 0 or template.std() < 1e-6 or b.std() < 1e-6:
        return 0.0, 0.0, 0.0
    scores = cv2.matchTemplate(b, template, cv2.TM_CCOEFF_NORMED)
    _, best, _, where = cv2.minMaxLoc(scores)
    x, y = where
    # Sub-pixel: a parabola through the peak and its neighbours.
    def refine(minus: float, centre: float, plus: float) -> float:
        bottom = minus - 2 * centre + plus
        return 0.0 if abs(bottom) < 1e-9 else 0.5 * (minus - plus) / bottom
    fx = refine(scores[y, x - 1], best, scores[y, x + 1]) if 0 < x < scores.shape[1] - 1 else 0.0
    fy = refine(scores[y - 1, x], best, scores[y + 1, x]) if 0 < y < scores.shape[0] - 1 else 0.0
    return (float((x + fx - reach) / (scale * pixels_per_mm)), float((y + fy - reach) / (scale * pixels_per_mm)), float(max(0.0, best)))


@dataclass
class GeometryReport:
    dx: float
    dy: float
    confidence: float
    quadrants: list[tuple[float, float]] = field(default_factory=list)
    spread: float = 0.0     # how much the four quarters of the page disagree: rotation, scale or a curled page


def geometry(plan: PagePlan, seen: np.ndarray) -> GeometryReport:
    dx, dy, confidence = offset(plan.ink, seen, plan.pixels_per_mm)
    h, w = plan.ink.shape
    quadrants = []
    for rows in (slice(0, h // 2), slice(h // 2, h)):
        for cols in (slice(0, w // 2), slice(w // 2, w)):
            if plan.ink[rows, cols].sum() < 200:
                continue
            qx, qy, qc = offset(plan.ink[rows, cols], seen[rows, cols], plan.pixels_per_mm)
            if qc > 0.3:
                quadrants.append((float(qx), float(qy)))
    spread = float(np.ptp(np.array(quadrants), axis=0).max()) if len(quadrants) >= 2 else 0.0
    return GeometryReport(dx, dy, confidence, quadrants, spread)


@dataclass
class InkReport:
    strokes: int
    missing: float          # share of the planned line with no ink found on it
    late_starts: float      # share of strokes whose first millimetre is missing
    early_ends: float       # share whose last millimetre is missing
    width_mm: float         # median width of the written line
    darkness: float         # mean ink strength on the line, 0...1
    weak_words: list[int] = field(default_factory=list)


def ink(plan: PagePlan, strokes: list[Stroke], seen: np.ndarray, shift_mm: tuple[float, float] = (0.0, 0.0),
        tolerance_mm: float = 0.25, threshold: float = 0.3, wobble_mm: float = 0.0) -> InkReport:
    """Follows every planned stroke over the photographed ink and notes where the pen left nothing.

    `wobble_mm` lets each stroke be nudged by up to that much to where its ink best lies, for photos in which the
    page is not perfectly flat. A stroke that is short of ink stays short however it is nudged."""
    ppmm = plan.pixels_per_mm
    radius = max(1, int(round(tolerance_mm * ppmm)))
    near = ndimage.maximum_filter(seen, size=2 * radius + 1)
    h, w = seen.shape
    total = found = 0
    late = early = counted = 0
    darkness = []
    by_word: dict[int, list[float]] = {}
    for stroke in strokes:
        if stroke.length < 0.05:
            continue
        seg = np.linalg.norm(np.diff(stroke.points, axis=0), axis=1)
        along = np.concatenate([[0.0], np.cumsum(seg)])
        at = np.arange(0, along[-1], 0.1)
        x = (np.interp(at, along, stroke.points[:, 0]) + shift_mm[0]) * ppmm
        y = (np.interp(at, along, stroke.points[:, 1]) + shift_mm[1]) * ppmm
        nudges = [0.0] if wobble_mm <= 0 else np.linspace(-wobble_mm, wobble_mm, 5) * ppmm
        values = None
        for nx in nudges:
            for ny in nudges:
                cols = np.clip(np.round(x + nx).astype(int), 0, w - 1)
                rows = np.clip(np.round(y + ny).astype(int), 0, h - 1)
                trial = near[rows, cols]
                if values is None or (trial > threshold).sum() > (values > threshold).sum():
                    values = trial
        hit = values > threshold
        total += len(hit)
        found += int(hit.sum())
        darkness.append(values[hit].mean() if hit.any() else 0.0)
        by_word.setdefault(stroke.word, []).append(float(hit.mean()))
        if stroke.length >= 2.5:
            counted += 1
            # The first and last millimetre and a half: a nudge of the whole stroke cannot hide a gap that long.
            late += int(hit[:15].mean() < 0.7)
            early += int(hit[-15:].mean() < 0.7)
    binary = seen > threshold
    widths = 2 * ndimage.distance_transform_edt(binary)[binary & (ndimage.maximum_filter(ndimage.distance_transform_edt(binary), size=3) == ndimage.distance_transform_edt(binary))]
    weak = [word for word, shares in by_word.items() if np.mean(shares) < 0.8]
    return InkReport(strokes=len(strokes), missing=1 - found / max(1, total), late_starts=late / max(1, counted),
                     early_ends=early / max(1, counted), width_mm=float(np.median(widths) / ppmm) if widths.size else 0.0,
                     darkness=float(np.mean(darkness)) if darkness else 0.0, weak_words=sorted(weak))


def advise(profile: Profile, geometry_report: GeometryReport | None = None, ink_report: InkReport | None = None,
           gain: float = 0.6, machine_error: tuple[float, float] | None = None) -> dict[str, float]:
    """New values for the profile. Small steps, each inside its limits; nothing is applied here.

    The geometry report is measured on the page. The pen's offset is kept in machine axes, so pass
    `machine_error`, the same error turned into machine millimetres (`registration.page_to_machine_vector`);
    without it the page is taken to lie square with the machine, x to x and y to y.
    """
    changes: dict[str, float] = {}
    if geometry_report and geometry_report.confidence > 0.35:
        ex, ey = machine_error if machine_error is not None else (geometry_report.dx, geometry_report.dy)
        # Only part of the error is taken out each page, so one bad photo cannot throw the pen off.
        if abs(ex) > 0.05:
            changes["offset_x"] = clamp("offset_x", profile.offset_x - gain * ex)
        if abs(ey) > 0.05:
            changes["offset_y"] = clamp("offset_y", profile.offset_y - gain * ey)
    if ink_report:
        press, speed = profile.press_mm, profile.draw_speed
        if ink_report.missing > 0.04:
            press += 0.05
            speed *= 0.93
        if ink_report.late_starts > 0.08:
            changes["land_lead_mm"] = clamp("land_lead_mm", profile.land_lead_mm + 0.15)
            changes["prime_after_s"] = clamp("prime_after_s", profile.prime_after_s * 0.8)
            press += 0.02
        if ink_report.early_ends > 0.08:
            changes["lift_tail_mm"] = clamp("lift_tail_mm", profile.lift_tail_mm - 0.15)
        if ink_report.missing < 0.01 and ink_report.width_mm > 1.35 * profile.tip_mm:
            press -= 0.04      # the line is fat and whole: the pen is being pushed harder than it needs
        if abs(press - profile.press_mm) > 1e-9:
            changes["press_mm"] = clamp("press_mm", press)
        if abs(speed - profile.draw_speed) > 1e-9:
            changes["draw_speed"] = clamp("draw_speed", speed)
    return changes


def read_back(plan_json: str | Path, ink_png: str | Path, out_dir: str | Path, inkplan: str | Path,
              shift_pixels: tuple[float, float] = (0.0, 0.0)) -> list[dict]:
    """Inkwell's own on-device reading of each word, from the photographed ink. Returns the words that fail."""
    out_dir = Path(out_dir)
    subprocess.run([str(inkplan), "read", "--plan", str(plan_json), "--ink", str(ink_png), "--out", str(out_dir),
                    "--shift", f"{shift_pixels[0]},{shift_pixels[1]}", "--name", "read"], check=True, capture_output=True)
    words = json.loads((out_dir / "read.json").read_text())["words"]
    return [w for w in words if not w["matches"]]
