"""Rehearsal of the pen tuning sheet with no machine.

Writes the old plotter's tuning program onto a real photo of blank grid paper, with a pretend pen that only
reaches the paper once Z is low enough, then lets Inkwell find the ink on the photo and the reader pick a row.

    .venv/bin/python scripts/rehearse_tuning.py
"""
from pathlib import Path

import cv2
import numpy as np

from writemachine import job, legacy, registration, tuning
from writemachine.profile import Profile
from writemachine.registration import FixedPlacement

ROOT = Path(__file__).resolve().parent.parent
photo_path = Path.home() / "Projects/handwriter_ai/Inkwell/Resources/Gallery/grid-a.jpg"
work = ROOT / "out/tuning_rehearsal"
work.mkdir(parents=True, exist_ok=True)
TOUCHES_AT = 0.55          # the pretend pen only reaches the paper at or below this Z
DRAGS_AT = 0.65            # between the two it touches late: the first 1.5 mm of each stroke is missing

setting = "pen_down_z"
sheet = tuning.Sheet(tuning.ladder(setting, *tuning.LADDERS["old"][setting]))
program = tuning.program(sheet, "old", FixedPlacement(origin=(25, 175)), Profile(), plotter=legacy.OldPlotter())

photo = cv2.imread(str(photo_path))
height, width = photo.shape[:2]
# The paper lies on the bed a little askew. Ink goes where the paper is, so machine millimetres are turned into the
# page's own grid cells and from there, through Inkwell's map of this very photo, into its pixels.
print(job.run_inkplan("scan", "--photo", str(photo_path), "--name", "blank", "--out", str(work)))
mesh = registration.Mesh.load(work / "blank.json")
angle = np.radians(1.5)
def to_pixels(x, y):
    local = np.array([x + 22.0, 190.0 - y])                       # mm from the page corner: the sheet lies right of the red margin
    turned = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]]) @ local
    cells = np.array([mesh.u_range[0] + 1.0, mesh.v_range[0] + 1.0]) + turned / 5.0
    return mesh.pixels(cells) * 2
scale = 190.0 / width                                             # about what one pixel is in mm, for line width only

layer = np.zeros((height * 2, width * 2), dtype=np.uint8)
x = y = z = None
previous, travelled = None, 0.0
for line in program.lines:
    if not line.startswith(("G0", "G1")):
        continue
    words = {w[0]: float(w[1:]) for w in line.split()[1:]}
    if "Z" in words:
        z, travelled = words["Z"], 0.0
        continue
    x, y = words.get("X", x), words.get("Y", y)
    point = to_pixels(x, y)
    if line.startswith("G1") and previous is not None and z is not None and z <= DRAGS_AT:
        step = float(np.linalg.norm(point - previous)) * scale / 2
        if z <= TOUCHES_AT or travelled >= 1.5:
            cv2.line(layer, tuple(np.round(previous * 16).astype(int)), tuple(np.round(point * 16).astype(int)), 255,
                     max(1, int(round(0.42 / scale * 2))), cv2.LINE_AA, 4)
        travelled += step
    previous = point
ink = cv2.GaussianBlur(cv2.resize(layer, (width, height), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0, (0, 0), 0.6)[..., None]
written = photo.astype(np.float32) * (1 - 0.85 * ink) + np.array([110, 45, 35], dtype=np.float32) * 0.85 * ink
cv2.imwrite(str(work / "sheet.jpg"), written.astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 93])

results, best, match = tuning.read_photo(sheet, work / "sheet.jpg", work / "scans", job.scan_variant)
print(f"sheet found: match {match:.2f}")
for r in results:
    truth = "no ink" if r.setting[setting] > DRAGS_AT else "late" if r.setting[setting] > TOUCHES_AT else "whole"
    print(f"  row {r.row}: {setting} {r.setting[setting]:.2f}  missing {r.missing:5.1%}  late starts {r.late_starts:4.0%}  width {r.width_mm:.2f} mm   (pretend pen: {truth})")
print(f"picked row {best + 1}: {setting} = {sheet.variants[best][setting]}" if best is not None else "sheet not found")
