"""End-to-end rehearsal with no machine.

A real photo of a blank notebook page stands in for the camera. The script finds its grid with Inkwell, lays
text out on it, makes the G-code, then "plots" that G-code onto the photo with a deliberately mis-set pen
and checks that the camera loop measures the error, sees the ink and reads the words.

    .venv/bin/python scripts/simulate_run.py [photo.jpg] [text.txt]
"""
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

import cv2
import numpy as np

from writemachine import gcode, job, registration, verify
from writemachine.plan import PagePlan
from writemachine.profile import Profile

ROOT = Path(__file__).resolve().parent.parent
photo_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / "Projects/handwriter_ai/Inkwell/Resources/Gallery/grid-a.jpg"
text_path = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "samples/notes.txt"
work = ROOT / "out/rehearsal"
work.mkdir(parents=True, exist_ok=True)
PEN_ERROR = np.array([0.5, -0.3])        # the pen tip is this far from where the machine believes, mm

photo = cv2.imread(str(photo_path))
height, width = photo.shape[:2]
# The pretend camera: this photo shows 190 mm of bed across, with bed Y running up the picture.
scale = 190.0 / width
camera = registration.Camera(np.array([[scale, 0, 150.0], [0, -scale, -20.0 + height * scale], [0, 0, 1.0]]))
to_pixels = np.linalg.inv(camera.to_bed)

t = time.time()
print(job.run_inkplan("scan", "--photo", str(photo_path), "--name", "before", "--out", str(work)), f"({time.time() - t:.0f} s)")
mesh = registration.Mesh.load(work / "before.json")

t = time.time()
plans = job.layout(text_path, work, pages=str(work / "before"), check_words=False)
print(f"laid out {len(plans)} page(s) on the scanned grid ({time.time() - t:.0f} s)")
profile = Profile()
plan, strokes, motion, report = job.trace(plans[0], profile, work)
print(f"page 1: {report.strokes} strokes, {report.seconds / 60:.1f} min, retraced {report.recall:.0%}")

machine = gcode.Machine()
placement = registration.Placement(plan, mesh, camera)
program = gcode.write_page(motion, placement, profile, machine, title="rehearsal")
(work / "page1.gcode").write_text(program.text())
print(f"G-code: {len(program.lines)} lines, bed X {program.bounds[0]:.0f}..{program.bounds[2]:.0f}, Y {program.bounds[1]:.0f}..{program.bounds[3]:.0f}")

# "Plot" it: every pen-down move leaves ink on the photo, shifted by the pen's error.
moves = gcode.parse(program.text())
ink_layer = np.zeros((height * 2, width * 2), dtype=np.uint8)
tip_pixels = max(1, int(round(profile.tip_mm / scale * 2)))
previous = None
for move in moves:
    point = registration.apply_homography(to_pixels, np.array([move["x"], move["y"]]) + PEN_ERROR) * 2
    if previous is not None and move["pen"]:
        cv2.line(ink_layer, tuple(np.round(previous * 16).astype(int)), tuple(np.round(point * 16).astype(int)), 255, tip_pixels, cv2.LINE_AA, 4)
    previous = point
ink_layer = cv2.resize(ink_layer, (width, height), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
ink_layer = cv2.GaussianBlur(ink_layer, (0, 0), 0.6)[..., None]
written = photo.astype(np.float32) * (1 - 0.85 * ink_layer) + np.array([110, 45, 35], dtype=np.float32) * 0.85 * ink_layer
cv2.imwrite(str(work / "after.jpg"), written.astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 93])

t = time.time()
print(job.run_inkplan("scan", "--photo", str(work / "after.jpg"), "--name", "after", "--out", str(work)), f"({time.time() - t:.0f} s)")
seen_mesh = registration.Mesh.load(work / "after.json")
shift = job.cell_shift(mesh, seen_mesh)
seen = np.asarray(cv2.imread(str(work / "after.ink.png"), cv2.IMREAD_GRAYSCALE), dtype=np.float32) / 255.0
seen, extra = verify.locate(seen, plan, seen_mesh.u_range[0] - shift[0], seen_mesh.v_range[0] - shift[1])
cv2.imwrite(str(work / "seen.png"), (seen * 255).astype(np.uint8))
geometry_report = verify.geometry(plan, seen)
ink_report = verify.ink(plan, strokes, seen, shift_mm=(geometry_report.dx, geometry_report.dy))
machine_error = registration.page_to_machine_vector(placement, (plan.size_mm[0] / 2, plan.size_mm[1] / 2), (geometry_report.dx, geometry_report.dy))
changes = verify.advise(profile, geometry_report, ink_report, machine_error=machine_error)
print(f"pen error set to ({PEN_ERROR[0]:+.2f}, {PEN_ERROR[1]:+.2f}) mm on the bed")
print(f"camera measured ({machine_error[0]:+.2f}, {machine_error[1]:+.2f}) mm in machine axes, confidence {geometry_report.confidence:.2f}")
print(f"ink: {ink_report.missing:.1%} of the line missing, {ink_report.late_starts:.0%} late starts, line {ink_report.width_mm:.2f} mm wide")
print("advised changes:", {k: round(v, 3) for k, v in changes.items()})
t = time.time()
failed = verify.read_back(plans[0], work / "seen.png", work, job.INKPLAN)
print(f"read-back: {len(failed)} word(s) did not read ({time.time() - t:.0f} s):", [w["text"] for w in failed][:8])
(work / "result.json").write_text(json.dumps({"geometry": asdict(geometry_report), "ink": asdict(ink_report), "changes": changes,
                                              "unread": failed, "cell_shift": shift}, indent=2, ensure_ascii=False))
