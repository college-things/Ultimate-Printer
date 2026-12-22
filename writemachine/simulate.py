"""Draws strokes the way a pen would, to compare with the ink they came from before anything is plotted."""
from __future__ import annotations

import cv2
import numpy as np
from scipy import ndimage

from .plan import PagePlan
from .strokes import Stroke


def render(strokes: list[Stroke], shape: tuple[int, int], pixels_per_mm: float, tip_mm: float | None = None,
           supersample: int = 2, pressure: bool = False) -> np.ndarray:
    """Ink coverage 0...1. With `tip_mm` every line has the pen's own width; without, the width the stroke recorded.

    `pressure` models a ballpoint pressed lightly where the stroke recorded a light line: a little thinner and
    clearly paler there. That is what the machine is asked to do through Z, so it is the fairer picture of a
    plotted page; how closely a real pen follows it is for the ink loop to find out.
    """
    h, w = shape
    scale = pixels_per_mm * supersample
    canvas = np.zeros((h * supersample, w * supersample), dtype=np.uint8)
    typical = float(np.median(np.concatenate([s.width for s in strokes]))) if strokes else 1.0
    for stroke in strokes:
        points = np.round(stroke.points * scale * 16).astype(np.int32)   # 4 fractional bits for cv2
        if tip_mm is not None and pressure and len(points) > 1 and stroke.length > 1e-6:
            relative = np.clip(stroke.width / max(typical, 1e-6), 0.0, 1.25)
            layer = np.zeros_like(canvas)
            for i in range(len(points) - 1):
                r = float(relative[i] + relative[i + 1]) / 2
                thickness = max(1, int(round(tip_mm * (0.72 + 0.28 * min(r, 1.0)) * scale)))
                cv2.line(layer, tuple(points[i]), tuple(points[i + 1]), int(255 * min(1.0, 0.3 + 0.7 * r)), thickness, cv2.LINE_AA, 4)
            np.maximum(canvas, layer, out=canvas)
        elif tip_mm is not None:
            thickness = max(1, int(round(tip_mm * scale)))
            if len(points) == 1 or stroke.length < 1e-6:
                cv2.circle(canvas, tuple(points[0]), int(thickness * 8), 255, -1, cv2.LINE_AA, 4)
            else:
                cv2.polylines(canvas, [points.reshape(-1, 1, 2)], False, 255, thickness, cv2.LINE_AA, 4)
        else:
            for i in range(len(points) - 1):
                thickness = max(1, int(round((stroke.width[i] + stroke.width[i + 1]) / 2 * scale)))
                cv2.line(canvas, tuple(points[i]), tuple(points[i + 1]), 255, thickness, cv2.LINE_AA, 4)
    if supersample > 1:
        canvas = cv2.resize(canvas, (w, h), interpolation=cv2.INTER_AREA)
    return canvas.astype(np.float32) / 255.0


def fidelity(original: np.ndarray, redrawn: np.ndarray, pixels_per_mm: float, tolerance_mm: float = 0.2,
             threshold: float = 0.35) -> dict:
    """How well a redrawing matches the ink it was traced from.

    recall: share of the original ink that the pen passes within the tolerance of.
    precision: share of the pen's ink that lies within the tolerance of original ink.
    """
    a, b = original > threshold, redrawn > threshold
    tolerance = tolerance_mm * pixels_per_mm
    near_b = ndimage.distance_transform_edt(~b) <= tolerance
    near_a = ndimage.distance_transform_edt(~a) <= tolerance
    recall = float((a & near_b).sum() / max(1, a.sum()))
    precision = float((b & near_a).sum() / max(1, b.sum()))
    union = (a | b).sum()
    return {"recall": recall, "precision": precision, "iou": float((a & b).sum() / max(1, union))}


def per_word(plan: PagePlan, redrawn: np.ndarray, tolerance_mm: float = 0.2) -> list[dict]:
    """The same comparison word by word, so a badly traced word can be found and named."""
    ppmm = plan.pixels_per_mm
    h, w = plan.ink.shape
    results = []
    for index, word in enumerate(plan.words):
        pad = 0.8
        x0, x1 = int(max(0, (word.x - pad) * ppmm)), int(min(w, (word.x + word.width + pad) * ppmm))
        y0, y1 = int(max(0, (word.top - pad) * ppmm)), int(min(h, (word.top + word.height + pad) * ppmm))
        if x1 <= x0 or y1 <= y0:
            continue
        score = fidelity(plan.ink[y0:y1, x0:x1], redrawn[y0:y1, x0:x1], ppmm, tolerance_mm)
        results.append({"index": index, "text": word.text, **score})
    return results


def preview(plan: PagePlan, strokes: list[Stroke], tip_mm: float, path: str, order_colours: bool = False) -> None:
    """A picture for the eye: the pen's ink in dark blue on paper, or each stroke in its own colour."""
    h, w = plan.ink.shape
    if not order_colours:
        ink = render(strokes, (h, w), plan.pixels_per_mm, tip_mm)
        page = np.full((h, w, 3), (236, 240, 242), dtype=np.float32)
        colour = np.array([120, 40, 30], dtype=np.float32)   # BGR ballpoint blue
        page = page * (1 - ink[..., None]) + colour * ink[..., None]
        cv2.imwrite(path, page.astype(np.uint8))
        return
    page = np.full((h, w, 3), 255, dtype=np.uint8)
    scale = plan.pixels_per_mm
    for index, stroke in enumerate(strokes):
        hue = int(index * 37 % 180)
        colour = cv2.cvtColor(np.uint8([[[hue, 220, 200]]]), cv2.COLOR_HSV2BGR)[0, 0].tolist()
        points = np.round(stroke.points * scale * 16).astype(np.int32)
        cv2.polylines(page, [points.reshape(-1, 1, 2)], False, colour, 2, cv2.LINE_AA, 4)
        cv2.circle(page, tuple(points[0]), 3 * 16, (0, 160, 0), -1, cv2.LINE_AA, 4)     # where the pen lands
    cv2.imwrite(path, page)
