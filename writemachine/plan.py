"""A page as Inkwell laid it out: flat ink, and where each word went."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

CELL_MM = 5.0  # printed grid of a school notebook; ruled paper is handled by Inkwell as two cells per line


@dataclass
class Word:
    text: str
    x: float          # left edge, page mm
    top: float        # top of the drawing, page mm
    width: float
    height: float
    baseline: float
    correction: bool = False

    def distance(self, px: float, py: float) -> float:
        dx = max(self.x - px, 0.0, px - (self.x + self.width))
        dy = max(self.top - py, 0.0, py - (self.top + self.height))
        return float(np.hypot(dx, dy))


@dataclass
class PagePlan:
    ink: np.ndarray               # float32, 0 = paper, 1 = ink
    pixels_per_mm: float
    cell_mm: float
    u0: float                     # grid column at the ink's left edge
    v0: float                     # grid row at the ink's top edge
    stroke_mm: float              # the hand's usual line width
    words: list[Word] = field(default_factory=list)
    index: int = 0

    @property
    def size_mm(self) -> tuple[float, float]:
        h, w = self.ink.shape
        return w / self.pixels_per_mm, h / self.pixels_per_mm

    def to_cells(self, points_mm: np.ndarray) -> np.ndarray:
        """Page millimetres to grid cells (u across, v down), the units the camera's grid map uses."""
        points_mm = np.asarray(points_mm, dtype=float)
        return points_mm / self.cell_mm + np.array([self.u0, self.v0])

    @classmethod
    def load(cls, json_path: str | Path, cell_mm: float = CELL_MM) -> "PagePlan":
        json_path = Path(json_path)
        meta = json.loads(json_path.read_text())
        ink_path = json_path.with_name(json_path.stem + ".ink.png")
        ink = np.asarray(Image.open(ink_path).convert("L"), dtype=np.float32) / 255.0
        ppmm = meta["cellPixels"] / cell_mm
        words = [
            Word(text=w["text"], x=w["x"] / ppmm, top=(w["baseline"] - w["drop"]) / ppmm, width=w["width"] / ppmm,
                 height=w["height"] / ppmm, baseline=w["baseline"] / ppmm, correction=bool(w.get("correction")))
            for w in meta.get("words", [])
        ]
        return cls(ink=ink, pixels_per_mm=ppmm, cell_mm=cell_mm, u0=meta["u"][0], v0=meta["v"][0],
                   stroke_mm=meta.get("strokePixels", 6) / ppmm, words=words, index=meta.get("index", 0))
