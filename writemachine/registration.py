"""Where the page really is.

Three maps, chained:
  page millimetres -> grid cells      (the plan knows which cell its ink starts in)
  grid cells       -> camera pixels   (Inkwell's mesh of the printed grid, found on a photo of the page)
  camera pixels    -> machine mm      (found once, by plotting dots and photographing them)
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .plan import PagePlan


@dataclass
class Mesh:
    """Inkwell's PageMesh: a smooth map from grid cells to a photo, following perspective and page curl."""
    x: np.ndarray
    y: np.ndarray
    u_range: tuple[float, float]
    v_range: tuple[float, float]
    photo_width: int
    photo_height: int
    crop_x: int = 0
    crop_y: int = 0
    margin_u: float | None = None
    row_step: float | None = None
    writing_coverage: float | None = None

    @classmethod
    def load(cls, path: str | Path) -> "Mesh":
        d = json.loads(Path(path).read_text())
        return cls(np.array(d["xCoefficients"]), np.array(d["yCoefficients"]), tuple(d["uRange"]), tuple(d["vRange"]),
                   int(d.get("photoWidth", 1)), int(d.get("photoHeight", 1)), int(d.get("cropX", 0)), int(d.get("cropY", 0)),
                   d.get("marginU"), d.get("rowStep"), d.get("writingCoverage"))

    @staticmethod
    def _terms(u: np.ndarray, v: np.ndarray) -> np.ndarray:
        a, b = u / 40.0, v / 40.0
        return np.stack([np.ones_like(a), a, b, a * a, a * b, b * b, a ** 3, a * a * b, a * b * b, b ** 3], axis=-1)

    def pixels(self, cells: np.ndarray) -> np.ndarray:
        """Grid cells (u, v) to pixels of the uncut camera photo."""
        cells = np.asarray(cells, dtype=float)
        terms = self._terms(cells[..., 0], cells[..., 1])
        return np.stack([terms @ self.x * self.photo_width + self.crop_x,
                         terms @ self.y * self.photo_height + self.crop_y], axis=-1)

    @classmethod
    def fit(cls, cells: np.ndarray, pixels: np.ndarray, photo_width: int, photo_height: int) -> "Mesh":
        """A mesh through known points. Used in tests and to build a mesh for paper with no printed lines."""
        cells, pixels = np.asarray(cells, float), np.asarray(pixels, float)
        terms = cls._terms(cells[:, 0], cells[:, 1])
        x, *_ = np.linalg.lstsq(terms, pixels[:, 0] / photo_width, rcond=None)
        y, *_ = np.linalg.lstsq(terms, pixels[:, 1] / photo_height, rcond=None)
        return cls(x, y, (cells[:, 0].min(), cells[:, 0].max()), (cells[:, 1].min(), cells[:, 1].max()), photo_width, photo_height)


def fit_homography(source: np.ndarray, target: np.ndarray) -> np.ndarray:
    """The plane-to-plane map taking `source` points to `target`, least squares over all pairs (4 or more)."""
    source, target = np.asarray(source, float), np.asarray(target, float)

    def normalise(points):
        centre = points.mean(axis=0)
        scale = np.sqrt(2) / max(1e-12, np.linalg.norm(points - centre, axis=1).mean())
        matrix = np.array([[scale, 0, -scale * centre[0]], [0, scale, -scale * centre[1]], [0, 0, 1]])
        return (points - centre) * scale, matrix

    s, ts = normalise(source)
    t, tt = normalise(target)
    rows = []
    for (x, y), (u, v) in zip(s, t):
        rows.append([-x, -y, -1, 0, 0, 0, u * x, u * y, u])
        rows.append([0, 0, 0, -x, -y, -1, v * x, v * y, v])
    _, _, vt = np.linalg.svd(np.array(rows))
    h = np.linalg.inv(tt) @ vt[-1].reshape(3, 3) @ ts
    return h / h[2, 2]


def apply_homography(h: np.ndarray, points: np.ndarray) -> np.ndarray:
    points = np.asarray(points, float)
    homogeneous = np.concatenate([points, np.ones(points.shape[:-1] + (1,))], axis=-1) @ h.T
    return homogeneous[..., :2] / homogeneous[..., 2:3]


@dataclass
class Camera:
    """The fixed camera over the bed.

    `to_bed` maps photo pixels to machine millimetres for things lying on the bed plate itself.
    A notebook's surface is higher, so it looks larger; `height_mm` and `centre` (the point on the bed
    straight under the lens) undo that.
    """
    to_bed: np.ndarray
    height_mm: float = 380.0
    centre: tuple[float, float] = (204.0, 135.0)
    bed_y_at_photo: float = 0.0      # the bed's Y position when photos are taken; the page moves with the bed

    def machine(self, pixels: np.ndarray, surface_mm: float = 0.0) -> np.ndarray:
        on_bed = apply_homography(self.to_bed, pixels)
        centre = np.array(self.centre)
        return centre + (on_bed - centre) * (1 - surface_mm / self.height_mm)

    def save(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps({"to_bed": self.to_bed.tolist(), "height_mm": self.height_mm,
                                          "centre": list(self.centre), "bed_y_at_photo": self.bed_y_at_photo}, indent=2))

    @classmethod
    def load(cls, path: str | Path) -> "Camera":
        d = json.loads(Path(path).read_text())
        return cls(np.array(d["to_bed"]), d["height_mm"], tuple(d["centre"]), d.get("bed_y_at_photo", 0.0))


def calibration_dots(columns: int = 9, rows: int = 6, spacing: float = 30.0, origin: tuple[float, float] = (30.0, 25.0)) -> np.ndarray:
    """Where the machine plots its calibration dots, in machine millimetres, row by row."""
    return np.array([[origin[0] + c * spacing, origin[1] + r * spacing] for r in range(rows) for c in range(columns)])


def key_dot(spacing: float = 30.0, origin: tuple[float, float] = (30.0, 25.0)) -> np.ndarray:
    """One extra dot beside the first of the grid. A plain grid looks the same turned round or mirrored;
    this dot says which corner is which, however the camera is mounted."""
    return np.array([origin[0] - spacing / 2, origin[1] - spacing / 2])


def find_dots(photo: np.ndarray, columns: int, rows: int) -> np.ndarray | None:
    """The plotted dots on a photo, in the same order as `calibration_dots`."""
    gray = cv2.cvtColor(photo, cv2.COLOR_BGR2GRAY) if photo.ndim == 3 else photo
    params = cv2.SimpleBlobDetector_Params()
    params.filterByArea, params.minArea, params.maxArea = True, 12, 5000
    params.filterByCircularity, params.minCircularity = True, 0.6
    detector = cv2.SimpleBlobDetector_create(params)
    found, centres = cv2.findCirclesGrid(gray, (columns, rows), flags=cv2.CALIB_CB_SYMMETRIC_GRID, blobDetector=detector)
    if not found:
        return None
    grid = centres.reshape(rows, columns, 2).astype(float)
    pitch = float(np.linalg.norm(grid[0, 1] - grid[0, 0]))
    flat = grid.reshape(-1, 2)
    blobs = np.array([k.pt for k in detector.detect(gray)], dtype=float).reshape(-1, 2)
    extra = [b for b in blobs if np.linalg.norm(flat - b, axis=1).min() > 0.3 * pitch]
    corners = {(False, False): grid[0, 0], (False, True): grid[0, -1], (True, False): grid[-1, 0], (True, True): grid[-1, -1]}
    # The key dot is the stray blob lying about 0.7 of a pitch from a corner.
    best = None
    for blob in extra:
        for flips, corner in corners.items():
            miss = abs(np.linalg.norm(corner - blob) - pitch * 0.707)
            if miss < 0.35 * pitch and (best is None or miss < best[0]):
                best = (miss, flips)
    if best is None:
        return None
    flip_rows, flip_columns = best[1]
    if flip_rows:
        grid = grid[::-1]
    if flip_columns:
        grid = grid[:, ::-1]
    return grid.reshape(-1, 2)


def calibrate(photo: np.ndarray, columns: int = 9, rows: int = 6, spacing: float = 30.0,
              origin: tuple[float, float] = (30.0, 25.0), **camera) -> tuple[Camera, float]:
    """Camera map from a photo of the plotted dots. Returns the camera and the fit's error in millimetres."""
    pixels = find_dots(photo, columns, rows)
    if pixels is None:
        raise ValueError("calibration dots not found on the photo (all dots and the key dot must be whole and in view)")
    target = calibration_dots(columns, rows, spacing, origin)
    h = fit_homography(pixels, target)
    error = float(np.sqrt(np.mean(np.sum((apply_homography(h, pixels) - target) ** 2, axis=1))))
    return Camera(h, **camera), error


@dataclass
class Placement:
    """Where one page of the plan lands on the machine."""
    plan: PagePlan
    mesh: Mesh
    camera: Camera
    surface_mm: float = 0.0           # height of the paper above the bed plate
    offset: tuple[float, float] = (0.0, 0.0)   # the pen tip's learned correction
    cell_shift: tuple[float, float] = (0.0, 0.0)  # plan cells to this page's cells, when they were numbered apart

    def machine(self, page_mm: np.ndarray) -> np.ndarray:
        cells = self.plan.to_cells(page_mm) + np.array(self.cell_shift)
        return self.camera.machine(self.mesh.pixels(cells), self.surface_mm) + np.array(self.offset)


def page_to_machine_vector(placer, at_page_mm: tuple[float, float], vector_mm: tuple[float, float]) -> tuple[float, float]:
    """A small displacement measured on the page, as the machine would have to move to make it.
    The page may lie turned or mirrored against the machine's axes, so the two are not the same numbers."""
    base = np.array([at_page_mm], dtype=float)
    moved = placer.machine(base + np.array(vector_mm)) - placer.machine(base)
    return float(moved[0, 0]), float(moved[0, 1])


@dataclass
class FixedPlacement:
    """No camera: the page's top left corner was jogged to by hand, and the notebook lies square."""
    origin: tuple[float, float]
    angle_degrees: float = 0.0
    flip_y: bool = True               # page y runs down; a bed's Y usually runs away from the front

    def machine(self, page_mm: np.ndarray) -> np.ndarray:
        p = np.asarray(page_mm, float)
        if self.flip_y:
            p = p * np.array([1.0, -1.0])
        a = np.radians(self.angle_degrees)
        rotation = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
        return p @ rotation.T + np.array(self.origin)
