"""The whole way from a text to a written sheet, on the plotter as it stands with the phone above it.

  look      photograph the bed, find the sheet and its printed grid
  prepare   lay the text out on that very sheet with Inkwell, trace the strokes
  preview   draw the planned strokes onto the photo, exactly where the pen will go
  write     send them; photograph the result

Nothing here moves the machine except `home`, `set_pen`, `lift_pen` and `write`.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from . import bed, daemon, job, legacy
from .phone import AdbCamera
from .plan import PagePlan
from .profile import Profile
from .registration import Camera, Mesh, Placement, apply_homography

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out"
CAMERA = ROOT / "config" / "camera.json"
PLOTTER = ROOT / "config" / "old_plotter.json"
PROFILE = ROOT / "profiles" / "default.json"


def plotter() -> legacy.OldPlotter:
    return legacy.OldPlotter(**json.loads(PLOTTER.read_text())) if PLOTTER.exists() else legacy.OldPlotter()


def _find_port(port: str) -> str:
    ports = [port] if port else legacy.find_ports()
    if len(ports) != 1:
        raise legacy.PlotterError(f"expected one plotter port, found {ports or 'none'}: plug it in and switch it on")
    return ports[0]


def connect(port: str = "") -> str:
    """Starts the process that holds the serial port, unless it is already running."""
    try:
        daemon.ask({"do": "status"}, timeout=5)
        return "already connected"
    except legacy.PlotterError:
        pass
    port = _find_port(port)
    OUT.mkdir(exist_ok=True)
    with open(OUT / "daemon.log", "w") as log:
        subprocess.Popen([sys.executable, "-m", "writemachine.daemon", "--port", port], cwd=ROOT,
                         stdout=log, stderr=log, start_new_session=True)
    for _ in range(40):
        time.sleep(0.25)
        try:
            daemon.ask({"do": "status"}, timeout=5)
            return "connected"
        except legacy.PlotterError:
            continue
    raise legacy.PlotterError(f"the plotter did not answer: {(OUT / 'daemon.log').read_text().strip()[-300:]}")


def send(*lines: str) -> list[list[str]]:
    return daemon.ask({"do": "send", "lines": list(lines)})["replies"]


def homed() -> bool:
    state = " ".join(send("M503")[0])
    return "Homed: X:true Y:true Z:true" in state


def home() -> None:
    """MOVES. The pencil must be out: Z goes down until its sensor answers, wherever the tip is."""
    _check_scale()
    send(*legacy.HOME)
    if not homed():
        raise legacy.PlotterError("homing failed: see the messages on the plotter")
    send("G90", plotter().z(10.0))


def _check_scale() -> None:
    """Firmware before 1.5.0 moves Z half as far as told. A z_scale that does not fit the board would press the pen
    into the bed or leave it in the air."""
    said = re.search(r"SimplePlotter[^0-9]*(\d+)\.(\d+)", " ".join(send("M115")[0]))
    if said is None:
        raise legacy.PlotterError("the board does not say which firmware it runs")
    right = 0.5 if (int(said[1]), int(said[2])) < (1, 5) else 1.0
    if plotter().z_scale != right:
        raise legacy.PlotterError(f"firmware {said[1]}.{said[2]} needs z_scale {right} in {PLOTTER.name}, it is {plotter().z_scale}")


def _need_home() -> None:
    _check_scale()
    if not homed():
        raise legacy.PlotterError("not homed: take the pencil out and run `wm home`")


def set_pen(x: float = 124.0, y: float = 95.0) -> None:
    """MOVES. Brings the empty holder over the sheet at writing height, to drop the pencil in until it touches."""
    _need_home()
    p = plotter()
    send(p.z(10.0), f"G0 X{x:.1f} Y{y:.1f} F3000", p.z(p.pen_down_z))


def lift_pen() -> None:
    """MOVES. Pen up, bed back under the camera."""
    _need_home()
    p = plotter()
    send(p.z(max(p.pen_up_z, 5.0)), "G0 X0 Y0 F3000")


def photograph(path: str | Path) -> np.ndarray:
    """One photo of the bed, turned the way a page reads. The bed must be at Y 0."""
    path = Path(path)
    AdbCamera().snapshot(path)
    photo = bed.upright(cv2.imread(str(path)))
    cv2.imwrite(str(path), photo, [cv2.IMWRITE_JPEG_QUALITY, 95])
    return photo


def calibrate() -> dict:
    """The camera's map, from a photo of the empty plate."""
    photo = photograph(OUT / "plate.jpg")
    camera, off = bed.calibrate_from_plate(photo)
    camera.save(CAMERA)
    return {"plate_off_square_mm": round(off, 2), "lens_height_mm": round(camera.height_mm)}


@dataclass
class SheetPlacement:
    """A sheet with no usable grid: page millimetres run from its own top left corner along its top edge."""
    corner: np.ndarray
    angle: float
    inset: tuple[float, float] = (0.0, 0.0)
    offset: tuple[float, float] = (0.0, 0.0)

    def machine(self, page_mm: np.ndarray) -> np.ndarray:
        c, s = np.cos(self.angle), np.sin(self.angle)
        p = np.asarray(page_mm, float) + np.array(self.inset)
        return p @ np.array([[c, s], [-s, c]]) + self.corner + np.array(self.offset)


@dataclass
class Sheet:
    corners: np.ndarray            # machine mm: top left, top right, bottom right, bottom left
    pages: str                     # what Inkwell lays the text out on: a scanned mesh, or a gallery page
    mesh: Mesh | None

    def placer(self, plan: PagePlan, camera: Camera, profile: Profile):
        offset = (profile.offset_x, profile.offset_y)
        if self.mesh is not None:
            return Placement(plan, self.mesh, camera, offset=offset)
        top = self.corners[1] - self.corners[0]
        return SheetPlacement(self.corners[0], float(np.arctan2(top[1], top[0])), offset=offset)


def _grid(photo_path: Path, photo: np.ndarray, camera: Camera, corners: np.ndarray, folder: Path) -> tuple[str, Mesh] | None:
    """The printed grid on the sheet, if Inkwell finds one whose squares are really 5 mm on the bed."""
    # Only the part the pen can reach is given to the layout, so long text goes on to a next page in time.
    machine = plotter()
    pixels = apply_homography(np.linalg.inv(camera.to_bed), np.clip(corners, [1, 1], [machine.x_max - 1, machine.y_max - 1]))
    low = np.maximum(pixels.min(axis=0).astype(int), 0)
    high = np.minimum(np.ceil(pixels.max(axis=0)).astype(int), [photo.shape[1], photo.shape[0]])
    crop = ",".join(str(int(v)) for v in (*low, *(high - low)))
    try:
        job.run_inkplan("scan", "--photo", str(photo_path), "--crop", crop, "--name", "sheet", "--out", str(folder))
    except RuntimeError:
        return None
    mesh = Mesh.load(folder / "sheet.json")
    u, v = np.mean(mesh.u_range), np.mean(mesh.v_range)
    at = camera.machine(mesh.pixels(np.array([[u - 5, v], [u + 5, v], [u, v - 5], [u, v + 5]])))
    cells = np.linalg.norm(at[1] - at[0]) / 10, np.linalg.norm(at[3] - at[2]) / 10
    if not all(4.7 < c < 5.3 for c in cells):
        return None
    return str(folder / "sheet"), mesh


def look(folder: Path, photo_path: Path | None = None, camera: Camera | None = None) -> tuple[Sheet, np.ndarray, Camera]:
    """Photographs the bed (or reads an upright photo) and finds the sheet on it."""
    folder.mkdir(parents=True, exist_ok=True)
    camera = camera or Camera.load(CAMERA)
    if photo_path is None:
        photo_path = folder / "bed.jpg"
        photo = photograph(photo_path)
    else:
        photo = cv2.imread(str(photo_path))
    corners = bed.find_paper(photo, camera)
    if corners is None:
        raise ValueError("no sheet of paper found on the bed")
    grid = _grid(Path(photo_path), photo, camera, corners, folder)
    return (Sheet(corners, grid[0], grid[1]) if grid else Sheet(corners, "grid-a", None)), photo, camera


def preview(photo: np.ndarray, camera: Camera, program_xy: list[np.ndarray], corners: np.ndarray, path: Path) -> None:
    """The planned strokes drawn onto the photo in blue, the found sheet in green."""
    to_photo = np.linalg.inv(camera.to_bed)
    view = photo.copy()
    cv2.polylines(view, [apply_homography(to_photo, corners).astype(int).reshape(-1, 1, 2)], True, (60, 180, 60), 6, cv2.LINE_AA)
    for xy in program_xy:
        cv2.polylines(view, [apply_homography(to_photo, xy).round().astype(int).reshape(-1, 1, 2)], False, (170, 50, 20), 4, cv2.LINE_AA)
    cv2.imwrite(str(path), view, [cv2.IMWRITE_JPEG_QUALITY, 88])


def prepare(text_path: Path, folder: Path, hand: str = "handwriting", tries: int = 3, size: float = 1.0,
            photo_path: Path | None = None, camera: Camera | None = None, log=print) -> list[dict]:
    """Text to one checked program per page, laid out for the sheet that is on the bed now."""
    profile, machine = Profile.load(PROFILE), plotter()
    sheet, photo, camera = look(folder, photo_path, camera)
    width, height = np.linalg.norm(sheet.corners[1] - sheet.corners[0]), np.linalg.norm(sheet.corners[3] - sheet.corners[0])
    log(f"sheet {width:.0f} x {height:.0f} mm, " + ("printed grid found" if sheet.mesh else "no grid used: plain placement"))
    unread: list[str] = []
    if tries > 1:
        _, unread = job.best_layout(text_path, folder, profile, tries, pages=sheet.pages, hand=hand, size=size, check_words=False)
    else:
        job.layout(text_path, folder, pages=sheet.pages, hand=hand, size=size, check_words=False)
    if unread:
        log(f"check these words by eye: {', '.join(unread)}")
    pages = []
    for plan_path in job.plan_files(folder):
        plan, strokes, _, report = job.trace(plan_path, profile, folder)
        placer = sheet.placer(plan, camera, profile)
        program = legacy.write_page(strokes, placer, machine, profile, title=plan_path.stem)
        xy = [placer.machine(s.points) for s in strokes]
        every = np.vstack(xy)
        outside = cv2.convexHull(sheet.corners.astype(np.float32))
        margin = min(cv2.pointPolygonTest(outside, (float(x), float(y)), True) for x, y in every[:: max(1, len(every) // 2000)])
        if margin < 1:
            raise ValueError(f"{plan_path.stem}: the text would run off the sheet by {-margin:.0f} mm; use less text or a smaller --size")
        (folder / f"{plan_path.stem}.gcode").write_text(program.text())
        preview(photo, camera, xy, sheet.corners, folder / f"{plan_path.stem}.preview.jpg")
        pages.append({"page": plan_path.stem, "strokes": report.strokes, "minutes": round(program.seconds / 60, 1),
                      "bounds": [round(b, 1) for b in program.bounds], "preview": str(folder / f"{plan_path.stem}.preview.jpg")})
    return pages


def write(gcode_path: Path, progress=None) -> dict:
    """MOVES, PEN DOWN. Sends one prepared page and waits for it."""
    _need_home()
    machine = plotter()
    lines = [l for l in gcode_path.read_text().splitlines() if l.strip()]
    lines += [machine.z(max(machine.pen_up_z, 5.0)), "G0 X0 Y0 F3000"]
    daemon.ask({"do": "run", "lines": lines, "pen_up": machine.up})
    while True:
        time.sleep(1)
        state = daemon.ask({"do": "status"})["job"]
        if progress:
            progress(state)
        if state["state"] != "writing":
            return state
