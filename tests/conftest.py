import cv2
import numpy as np
import pytest

from writemachine import station
from writemachine.plan import PagePlan, Word

PPMM = 12.0


@pytest.fixture(autouse=True)
def apart_from_the_plotter(tmp_path_factory, monkeypatch):
    """No test writes among the files of the real plotter: one once spoilt the photo that its camera's map was made with."""
    out = tmp_path_factory.mktemp("out")
    for name in ("VIEW", "PARKED", "LEFT_LOW"):
        monkeypatch.setattr(station, name, out / getattr(station, name).name)
    monkeypatch.setattr(station, "OUT", out)


def draw(lines, size=(480, 720), width=5, dots=()):
    """A small page of ink drawn with known lines (in pixels)."""
    canvas = np.zeros(size, dtype=np.uint8)
    for line in lines:
        points = np.round(np.array(line) * 16).astype(np.int32).reshape(-1, 1, 2)
        cv2.polylines(canvas, [points], False, 255, width, cv2.LINE_AA, 4)
    for x, y in dots:
        cv2.circle(canvas, (int(x), int(y)), 3, 255, -1, cv2.LINE_AA)
    return canvas.astype(np.float32) / 255.0


def wave(x0, x1, y, amplitude=18, period=60, n=200):
    x = np.linspace(x0, x1, n)
    return np.column_stack([x, y + amplitude * np.sin((x - x0) * 2 * np.pi / period)])


@pytest.fixture
def page():
    """Two 'words' of wavy line with a dot over each, a cross and a ring."""
    ring = np.column_stack([560 + 30 * np.cos(np.linspace(0, 2 * np.pi, 80)), 330 + 30 * np.sin(np.linspace(0, 2 * np.pi, 80))])
    lines = [wave(60, 300, 120), wave(380, 640, 120), [(100, 300), (220, 380)], [(100, 380), (220, 300)], ring]
    ink = draw(lines, dots=[(150, 70), (500, 70)])
    words = [Word("перше", 55 / PPMM, 60 / PPMM, 250 / PPMM, 85 / PPMM, 140 / PPMM),
             Word("друге", 375 / PPMM, 60 / PPMM, 270 / PPMM, 85 / PPMM, 140 / PPMM),
             Word("х", 95 / PPMM, 295 / PPMM, 130 / PPMM, 90 / PPMM, 380 / PPMM),
             Word("о", 525 / PPMM, 295 / PPMM, 70 / PPMM, 70 / PPMM, 360 / PPMM)]
    return PagePlan(ink=ink, pixels_per_mm=PPMM, cell_mm=5.0, u0=1.0, v0=8.0, stroke_mm=5 / PPMM, words=words)
