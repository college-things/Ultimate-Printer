"""The whole way from a text to a written notebook page, on the plotter as it stands with the phone above it.

  prepare   photograph the bed; Inkwell finds the page, its height and free rows, and fits the G-code to it
  write     send the G-code; photograph the result

and what has to be done once: `home`, `calibrate` (the first time with an empty plate), `set_pen`, then `test_strokes` and `learn_pen`, which
find where the tip really is and how high the paper lies from a few pencil marks.

Only `home`, `set_pen`, `park`, `photograph`, `test_strokes` and `write` move the machine.

Heights: Z is the holder's. With Z at `z_offset` over the paper the pencil's tip just touches it. The holder floats, so
writing goes `press_mm` lower and the paper lifts the pencil by as much; a cover that is a millimetre higher or lower
than thought makes no difference.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import cv2
import numpy as np

from . import bed, daemon, legacy, slide
from .eyes import EyeError, PixelEye
from .height import lower_over_a_slip, lower_to_known, shifts
from .registration import Camera, apply_homography

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out"
VIEW = OUT / "camera-view.jpg"     # what the camera saw when its map was made
SLIPPED = 2.0                     # pixels: less is not worth another map
PARKED = OUT / "parked.jpg"
CLEAR = 15.0                    # mm up from the paper: enough for a pen to pass over everything
LEFT_LOW = OUT / "height-unknown"       # there while a program runs, and after one that was cut off
CAMERA = ROOT / "config" / "camera.json"
PLATE = CAMERA.with_name("plate.jpg")          # the empty plate, with its map beside it: its scratches tell where it is
SEEN = CAMERA.with_name("plate-seen.jpg")      # the last photo that was matched with it, maybe in another light
PLATE_SQUARE = 0.6              # mm; edges that come out worse than this were not the edges of the empty plate
PLOTTER = ROOT / "config" / "old_plotter.json"
PEN = ROOT / "config" / "pen.json"
INKPLOT = Path.home() / "Projects" / "handwriter_ai-plotter" / "build" / "inkplot" / "inkplot"

# Right of the notebook: the head hides nothing there, and may go down to the plate.
PARK_X = 234.0
PARK_Z = 25.0
WRITE_X_MIN = 50.0              # the head's coin pocket reaches to X - 42.4; the left Z motor stands at about -4.5, 18 to 19 mm from the plate
WARMING = 900.0                 # s the Mac may take to get its text recognition ready
UNREADABLE = OUT / "unreadable" # touched when the Mac's text recognition did not get ready at all
GIVEN_UP = 6 * 3600.0           # s for which it is not waited for again then
DIM = 100                       # a photo darker than this, in the middle of its greys, is taken several times
POOR = 60_000                   # ms x ISO of a photo from which the phone's lamp helps; a lit room takes 2000, a dark one 300000
MIDDLE = np.array([130.0, 110.0])       # where on the bed the skew does nothing; Inkwell counts from the same place
GIVES = 4.0                     # mm the holder can be pushed up before it stands firm
THICK = 2.0                     # mm; an open notebook higher than this does not lie flat: its pages arch beside the fold
ARCH = 2.0                      # how much higher the pen is lifted over such pages
SAME_PAPER = 1.0                # a height from the photo this near the touched one is the same notebook, some pages on


@dataclass
class Pen:
    """The pencil in its floating holder. dx and dy: the tip on the bed, less the position the machine was sent to."""
    dx: float = -6.9
    dy: float = 18.5
    z_offset: float = 3.0
    press_mm: float = 2.0
    lift_mm: float = 2.0            # over the point of touch; the holder lets the pencil sink by 0.4 when it lifts
    hop_mm: float = 1.2             # the same between the strokes of a word, once the paper's height is known by touch
    lift_speed: float = 5.0         # mm/s; `test_lifts` raises it once the motors have shown they can
    touched_mm: float | None = None # height of the paper the test marks were drawn on
    realism: float = 1.0            # 0: every stroke pressed alike; 1: as a hand presses, light at the ends of strokes
    # An old frame is never quite square. What the tip is off by, per mm from MIDDLE: in x for x and y, in y for x and y.
    skew: list[float] = field(default_factory=lambda: [0.0] * 4)

    @classmethod
    def load(cls) -> "Pen":
        return cls(**json.loads(PEN.read_text())) if PEN.exists() else cls()

    def save(self) -> None:
        new = PEN.with_suffix(".new")                     # swapped in whole: the window reads this file twice a second
        new.write_text(json.dumps(asdict(self), indent=2) + "\n")
        new.replace(PEN)

    def sent(self, tip: np.ndarray) -> np.ndarray:
        """Where the machine is sent for the tip to come to places on the bed."""
        tip = np.asarray(tip, float)
        return tip - [self.dx, self.dy] - (tip - MIDDLE) @ np.reshape(self.skew, (2, 2)).T

    def tip(self, sent: np.ndarray) -> np.ndarray:
        """Where the tip is with the machine at these positions."""
        turn = np.eye(2) - np.reshape(self.skew, (2, 2))
        return MIDDLE + (np.asarray(sent, float) + [self.dx, self.dy] - MIDDLE) @ np.linalg.inv(turn).T

    def touch(self, paper_mm: float) -> float:
        return paper_mm + self.z_offset

    def down(self, paper_mm: float) -> float:
        return self.touch(paper_mm) - self.press_mm

    def up(self, paper_mm: float) -> float:
        return self.touch(paper_mm) + self.lift_mm


def plotter() -> legacy.OldPlotter:
    return legacy.OldPlotter(**json.loads(PLOTTER.read_text())) if PLOTTER.exists() else legacy.OldPlotter()


def eye() -> PixelEye:
    return PixelEye()


def _find_port(port: str) -> str:
    from . import wireless
    ports = [port] if port else legacy.find_ports() or (["wifi"] if wireless.configured() else ["pixel"] if wireless.on_pixel() else [])
    if len(ports) != 1:
        raise legacy.PlotterError(f"expected one plotter port, found {ports or 'none'}: plug it in, here or into the phone, and switch it on")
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


def turns_pages() -> bool:
    """Whether a page turner is fitted and a person has set it up."""
    try:
        return daemon.ask({"do": "status"}, timeout=5).get("turner") is True
    except (legacy.PlotterError, OSError, ValueError):
        return False


def turn_page(attempt: int = 1) -> None:
    """MOVES the turner's arm over the page; the head must be parked. Whether a leaf went with it only a photo tells."""
    daemon.ask({"do": "turn", "attempt": attempt}, timeout=60)


def homed() -> bool:
    """Whether the head knows where it is. After a power cut in the middle of writing the board may say so and be wrong."""
    return not LEFT_LOW.exists() and _board_homed()


def _board_homed() -> bool:
    state = " ".join(send("M503")[0])
    return "Homed: X:true Y:true Z:true" in state and not daemon.ask({"do": "status"})["slept"]


def _version() -> tuple[int, int, int]:
    said = re.search(r"SimplePlotter[^0-9]*(\d+)\.(\d+)\.(\d+)", " ".join(send("M115")[0]))
    if said is None:
        raise legacy.PlotterError("the board does not say which firmware it runs")
    return int(said[1]), int(said[2]), int(said[3])


def _check_firmware() -> None:
    """Before 1.6 `G28 X` homed all the axes, and Z went down on whatever lay on the bed. 1.6.1 lifts faster if told to."""
    version = _version()
    if version < (1, 6, 1):
        raise legacy.PlotterError(f"the board runs firmware {'.'.join(map(str, version))}: flash firmware/ first")


def too_long() -> bool:
    """Whether the pen reaches so low that Z can't be homed with it in the holder."""
    pen = Pen.load()
    return pen.touched_mm is not None and pen.z_offset > GIVES


def home(pen_out: bool = False) -> None:
    """MOVES. Up a little, X to the right beside the notebook, the bed back, and only there Z down to its switch.

    The plate must be free from X 205 on, and what lies left of that lower than 8 mm. A pencil in the holder comes down on the bare plate there."""
    _check_firmware()
    if not pen_out and too_long():
        raise ValueError(f"the pen reaches {Pen.load().z_offset:.1f} mm below the head's lowest place, more than its springs give: "
                         "take it out before homing")
    send("G91", "G1 Z5 F300", "G90", "G28 X", "G28 Y", "G28 Z")
    if not _board_homed():
        raise legacy.PlotterError("homing failed: see the messages on the plotter")
    LEFT_LOW.unlink(missing_ok=True)
    send(f"M203 Z{Pen.load().lift_speed:g}", f"G1 Z{PARK_Z:.2f} F600", "M400")


def resume(z: float = PARK_Z) -> None:
    """MOVES. For motors that were let go with a pen in the holder that reaches too low to home Z: X and Y find their
    switches, and Z is where it was. Only when a person has seen that nothing moved the head up or down since."""
    if _version() < (2, 0, 3):
        raise legacy.PlotterError("this needs firmware 2.0.3: flash firmware/")
    if LEFT_LOW.exists():
        return _height_by_photo()
    if z < 20:
        raise ValueError("the pen would be dragged over the page: only a head that was left high up can go on")
    send(f"G92 Z{z:.2f} S1", "G28 X", "G28 Y")
    if not homed():
        raise legacy.PlotterError("homing failed: see the messages on the plotter")
    send(f"M203 Z{Pen.load().lift_speed:g}", "M400")


def _height_by_photo() -> None:
    """MOVES. After a power cut: up from wherever the pen stood, X and Y to their switches, and Z until the head stands in
    the photo as it did when its height was known. The pen may have stood on the paper, or anywhere up to PARK_Z."""
    unknown = ("the power or the cable went while the pen was writing, so its height is not known: "
               "take the pen out and find home, then put it back")
    known = cv2.imread(str(PARKED)) if PARKED.exists() else None
    if known is None:
        raise ValueError(unknown)
    if LEFT_LOW.read_text() != "up":                      # not up again with every new try
        send("G92 Z0 S1", f"G1 Z{CLEAR:.2f} F300", "M400")
        LEFT_LOW.write_text("up")
    send(f"G92 Z{CLEAR:.2f} S1", "G28 X", "G28 Y")
    if not _board_homed():
        raise legacy.PlotterError("homing failed: see the messages on the plotter")

    def down(mm: float) -> None:
        nonlocal at
        at -= mm
        send(f"G1 Z{at:.3f} F600", "M400")

    at = CLEAR
    try:
        look = lambda: glance(OUT / "height.jpg")
        try:
            shifts(known, look())
        except ValueError:
            lower_over_a_slip(known, Camera.load(CAMERA), look, down)
        else:
            lower_to_known(known, look, down)
    except (ValueError, EyeError) as error:
        down(at - CLEAR)                                 # back up to where the next try begins
        raise ValueError(f"{unknown} ({error})") from error
    send(f"G92 Z{PARK_Z:.2f} S1", f"M203 Z{Pen.load().lift_speed:g}", "M400")
    LEFT_LOW.unlink(missing_ok=True)


def test_lifts(speed: float, times: int = 60) -> dict:
    """MOVES, beside the notebook. Lifts and lands `times` times at `speed` mm/s, then finds the Z switch again.

    A motor that could not keep up leaves the switch at another count than before. Only a speed that loses less than
    0.05 mm is kept for writing; after any other the machine is homed anew at the speed it had."""
    if not 5 <= speed <= 15:
        raise ValueError("the speed of a lift must be from 5 to 15 mm/s")
    _need_home()
    pen = Pen.load()
    send("M400", "G90", f"G0 X{PARK_X:.1f} F6000", f"G1 Z{PARK_Z:.2f} F300", "G28 Z", "G1 Z12 F300", f"M203 Z{speed:g}")
    for _ in range(times):
        send(f"G1 Z8 F{speed * 60:.0f}", f"G1 Z12 F{speed * 60:.0f}")
    send("M400", f"M203 Z{pen.lift_speed:g}")
    said = re.search(r"Homing Z: Switch at=(-?\d+) steps", " ".join(send("G28 Z")[0]))
    if said is None:
        raise legacy.PlotterError("the board does not say where the Z switch was")
    off = int(said[1]) / 800
    good = abs(off) < 0.05
    if good:
        pen.lift_speed = speed
        pen.save()
        send(f"M203 Z{speed:g}")
    send(f"G1 Z{PARK_Z:.2f} F600", "M400")
    return {"speed": speed, "off_mm": round(off, 3), "kept": good}


def _need_home() -> None:
    _check_firmware()
    if not homed():
        raise legacy.PlotterError("not homed: run `wm home`")


def park() -> None:
    """MOVES. Pen up, out of the camera's way, bed back where the photos are taken."""
    _need_home()
    send(f"G1 Z{PARK_Z:.2f} F600", f"G0 X{PARK_X:.1f} Y0 F6000", "M400")


def _snap(path: Path) -> np.ndarray:
    """One photo, upright. The light in the room may have changed since the camera was set: then it is set once more."""
    camera = eye()
    state = camera.status()
    if not state.get("focus_locked"):                     # the focus sets the scale: one for all photos
        try:
            camera.lock()
        except EyeError:                                  # nothing to focus on in the dark
            if not _torch(camera):
                raise
            camera.lock()
    photo = _well_lit(camera, path, state)
    if not state.get("torch") and _poor(camera.status()) and _torch(camera):
        photo = _well_lit(camera, path, camera.status())
    grey = cv2.cvtColor(photo[::16, ::16], cv2.COLOR_BGR2GRAY)
    return _steadied(camera, path, photo) if np.median(grey) < DIM else photo


def _poor(state: dict) -> bool:
    """Whether the room is too dark for the thin lines of a page: all the time a photo may take, and still a high ISO."""
    return float(state.get("exposure_ms") or 0) * float(state.get("iso") or 0) > POOR


def _torch(camera) -> bool:
    try:
        camera.torch(True)
        return True
    except EyeError:                                      # an app from before it could, or a phone without a lamp
        return False


def _well_lit(camera, path: Path, state: dict) -> np.ndarray:
    # In a dark room each frame takes 0.3 s and the phone hands out one it already had: the bed must be still in that too.
    time.sleep(min(1.5, 4 * float(state.get("exposure_ms") or 0) / 1000))
    for tries_left in (2, 1, 0):                          # a lamp just switched on may take two
        camera.snapshot(path)
        photo = bed.upright(cv2.imread(str(path)))
        grey = cv2.cvtColor(photo[::16, ::16], cv2.COLOR_BGR2GRAY)
        if not tries_left or np.median(grey) > 40 and np.mean(grey > 250) < 0.12:
            break
        try:
            camera.relight()
        except EyeError:                                  # whoever asked sees the photo as it is
            break
    return photo


def _steadied(camera, path: Path, photo: np.ndarray, more: int = 5) -> np.ndarray:
    """A dim photo is grainy, and pale squares drown in that: the mean of several has less of it."""
    total = photo.astype(np.float32)
    for _ in range(more):
        camera.snapshot(path)
        total += bed.upright(cv2.imread(str(path)))
    return (total / (more + 1)).round().astype(np.uint8)


def _clearer(photo: np.ndarray) -> np.ndarray:
    """The page evenly lit and what is printed on it four times as strong, in its own colours."""
    p = photo.astype(np.float32)
    small = cv2.GaussianBlur(cv2.resize(p, None, fx=1 / 8, fy=1 / 8, interpolation=cv2.INTER_AREA), (0, 0), 3)
    ground = cv2.resize(small, (p.shape[1], p.shape[0]), interpolation=cv2.INTER_LINEAR)
    h, w = p.shape[:2]
    level = max(1.0, float(np.median(p[h // 3:h * 7 // 8, w // 4:w * 3 // 4])))
    return np.clip((ground + 4 * np.clip(p - ground, -0.15 * ground, 0.15 * ground)) * (170 / level), 0, 255).astype(np.uint8)


def photograph(path: str | Path) -> np.ndarray:
    """MOVES. One photo of the bed with the head out of the way, turned the way a page reads."""
    park()
    path = Path(path)
    photo = _snap(path)
    cv2.imwrite(str(path), photo, [cv2.IMWRITE_JPEG_QUALITY, 95])
    if not LEFT_LOW.exists():                             # what the head looks like at PARK_Z, should its height be lost
        OUT.mkdir(exist_ok=True)
        shutil.copy(path, PARKED)
    return photo


def glance(path: str | Path) -> np.ndarray:
    """One photo without moving anything: hands may be on the bed. Only right while the head is parked."""
    return _snap(Path(path))


def show(*lines: str) -> None:
    """Lines for the board's own display and beeper. Firmware 1 has neither, and a dark display must not spoil a page."""
    try:
        if _version() >= (2, 0):
            send(*lines)
    except legacy.PlotterError:
        pass


def presses() -> tuple[int, int] | None:
    """How often the board's button was clicked, and held to stop. Both only grow. None without a button."""
    if _version() < (2, 0):
        return None
    said = re.search(r"button:(\d+) stop:(\d+)", " ".join(send("M71")[0]))
    return (int(said[1]), int(said[2])) if said else None


def release() -> None:
    """After a stop with the board's button its moves are refused until this. Only for a person who starts something new:
    never on the machine's own account."""
    if _version() >= (2, 0):
        send("M71", "M108")                               # it opens only for a computer that has read of the stop


def follow_phone(photo: np.ndarray) -> float:
    """Corrects the camera's map if the phone has slipped since it was made, by the plate's own marks around the notebook.
    `photo` is of the parked bed. Returns by how many pixels it slipped; 0 if it did not, or if that cannot be told."""
    if not (VIEW.exists() and CAMERA.exists()):
        return 0.0
    known = cv2.imread(str(VIEW))
    if known is None or known.shape != photo.shape:       # said aloud: silently, a page once came out 2 mm aside
        raise ValueError("the photo that the camera's map was made with is spoilt: calibrate the camera again")
    try:
        camera, went = bed.follow(known, photo, Camera.load(CAMERA))
    except ValueError:
        return 0.0
    if went < SLIPPED:
        return 0.0
    camera.save(CAMERA)
    cv2.imwrite(str(VIEW), photo, [cv2.IMWRITE_JPEG_QUALITY, 95])
    return went


def calibrate() -> dict:
    """MOVES. The camera's map: by the scratches on the plate, also with a notebook on it, if they are known from an
    earlier photo of the empty plate; else from its edges, and then this photo is the one to know them by."""
    photo = photograph(OUT / "now.jpg")
    camera, unknown = None, "the plate is not known yet"
    for known, by in ((PLATE, "scratches"), (SEEN, "scratches seen later")):
        if not known.exists():
            continue
        try:
            camera, off = bed.calibrate_from_known(photo, cv2.imread(str(known)), Camera.load(known.with_suffix(".json")))
            break
        except ValueError as error:                       # another light shows other scratches
            unknown = error
    if camera is None:
        from . import seeing
        by = "edges"
        try:
            camera, off = bed.calibrate_from_plate(photo)
        except ValueError:
            off = np.inf
        # With a notebook on the plate, what is taken for its edges may be the notebook's.
        if off > PLATE_SQUARE or seeing.look(photo, camera)["sees"] != "empty":
            raise ValueError(f"the camera could not be calibrated ({unknown}): take everything off the plate and try again")
    if by != "scratches seen later":                      # never from one such photo to the next: the errors would add up
        keep = PLATE if by == "edges" else SEEN
        shutil.copy(OUT / "now.jpg", keep)
        camera.save(keep.with_suffix(".json"))
    camera.save(CAMERA)
    shutil.copy(OUT / "now.jpg", VIEW)
    return {"plate_off_square_mm": round(off, 2), "lens_height_mm": round(camera.height_mm), "by": by}


def reach(pen: Pen) -> dict:
    """Where the tip can go, in the camera's millimetres."""
    machine = plotter()
    (a, b), (c, d) = (pen.tip([[x, 0], [x, machine.y_max]]) for x in (WRITE_X_MIN, machine.x_max))
    return {"min_x": max(a[0], b[0]), "max_x": min(c[0], d[0]), "min_y": max(a[1], c[1]), "max_y": min(b[1], d[1])}


def _to_machine(points: np.ndarray, pen: Pen) -> np.ndarray:
    """Tip positions on the bed to positions for G-code, refused if the machine cannot go there."""
    at = pen.sent(points)
    machine = plotter()
    if (at < [WRITE_X_MIN, 0]).any() or (at > [machine.x_max, machine.y_max]).any():
        raise legacy.PlotterError("the pen cannot reach that place")
    return at


def set_pen(paper_mm: float, x: float = 100.0, y: float = 100.0) -> float:
    """MOVES. Brings the empty holder over the paper to the height of touch: drop the pencil in until it stands on the
    paper, and tighten it."""
    _need_home()
    pen = Pen.load()
    at = _to_machine([[x, y]], pen)[0]
    z = pen.touch(paper_mm)
    send(f"G1 Z{PARK_Z:.2f} F600", f"G0 X{at[0]:.1f} Y{at[1]:.1f} F3000", f"G1 Z{z:.2f} F300", "M400")
    return z


# --- a few marks that say where the tip is -----------------------------------------------------------------------------

TICKS = np.arange(2.0, -2.01, -0.5)     # heights over the supposed point of touch, from surely in the air down
CROSS = 4.0


def test_layout(x: float, y: float) -> tuple[np.ndarray, np.ndarray]:
    """Left ends of the ticks and middles of the crosses, on the bed, from the left end of the first tick."""
    ticks = np.array([[x + 5.0 * i, y] for i in range(len(TICKS))])
    crosses = np.array([[x + dx, y + dy] for dx, dy in ((2, 10), (22, 10), (42, 10), (12, 18), (32, 18))], float)
    return ticks, crosses


def test_program(paper_mm: float, x: float, y: float, pen: Pen) -> list[str]:
    ticks, crosses = test_layout(x, y)
    up = f"G1 Z{pen.up(paper_mm) + 1:.2f} F600"
    lines = ["G90", up]
    for tick, height in zip(ticks, TICKS):
        (ax, ay), (bx, by) = _to_machine([tick, tick + [3.0, 0]], pen)
        lines += [f"G0 X{ax:.2f} Y{ay:.2f} F6000", f"G1 Z{pen.touch(paper_mm) + height:.2f} F300", f"G1 X{bx:.2f} Y{by:.2f} F900", up]
    for middle in crosses:
        for arm in ([CROSS / 2, 0], [0, CROSS / 2]):
            (ax, ay), (bx, by) = _to_machine([middle - arm, middle + arm], pen)
            lines += [f"G0 X{ax:.2f} Y{ay:.2f} F6000", f"G1 Z{pen.down(paper_mm):.2f} F300", f"G1 X{bx:.2f} Y{by:.2f} F900", up]
    return lines + ["M400"]


def _new_marks(before: np.ndarray, after: np.ndarray, camera: Camera, paper_mm: float, x0: float, y0: float,
               width: float, height: float, scale: float = 12.0) -> np.ndarray:
    """What was drawn between two photos: darkness gained, as a true-scale picture of one piece of the page."""
    size = int(width * scale), int(height * scale)
    corners = np.array([[x0, y0], [x0 + width, y0], [x0 + width, y0 + height], [x0, y0 + height]], float)
    centre = np.array(camera.centre)
    on_plate = centre + (corners - centre) / (1 - paper_mm / camera.height_mm)
    there = apply_homography(np.linalg.inv(camera.to_bed), on_plate).astype(np.float32)
    flat = cv2.getPerspectiveTransform(there, np.array([[0, 0], [size[0], 0], [size[0], size[1]], [0, size[1]]], np.float32))
    a, b = (cv2.GaussianBlur(cv2.warpPerspective(cv2.cvtColor(p, cv2.COLOR_BGR2GRAY), flat, size).astype(np.float32), (0, 0), 1.2)
            for p in (before, after))
    shift, _ = cv2.phaseCorrelate(a, b)                   # the page or the phone may have moved a hair
    b = cv2.warpAffine(b, np.float32([[1, 0, -shift[0]], [0, 1, -shift[1]]]), size, borderMode=cv2.BORDER_REPLICATE)
    light = cv2.GaussianBlur(b, (0, 0), 3 * scale) - cv2.GaussianBlur(a, (0, 0), 3 * scale)
    return np.clip(a - b + light, 0, None)


def read_test(before: np.ndarray, after: np.ndarray, camera: Camera, paper_mm: float, x: float, y: float, pen: Pen) -> dict:
    """Where the crosses really are and which tick was the first to leave a mark. Returns what to add to the pen."""
    scale, room = 12.0, 12.0
    x0, y0 = x - room, y - room
    marks = _new_marks(before, after, camera, paper_mm, x0, y0, 45 + 2 * room, 20 + 2 * room, scale)
    ticks, crosses = test_layout(x, y)
    # The whole pattern of crosses is looked for at once: one cross could be mistaken for a printed line's change.
    pattern = np.zeros_like(marks)
    for middle in crosses:
        for arm in ([CROSS / 2, 0], [0, CROSS / 2]):
            a, b = ((middle + s * np.array(arm) - [x0, y0]) * scale for s in (-1, 1))
            cv2.line(pattern, a.round().astype(int).tolist(), b.round().astype(int).tolist(), 1.0, 6, cv2.LINE_AA)
    part = pattern[int((room + 6) * scale):int((room + 22) * scale), int(room * scale - 6):int((room + 45) * scale + 6)]
    found = cv2.matchTemplate(marks, part - part.mean(), cv2.TM_CCOEFF_NORMED)
    _, score, _, place = cv2.minMaxLoc(found)
    if score < 0.4:                                       # grain and printed lines alone reach a third
        raise ValueError(f"the test crosses cannot be made out on the photo (score {score:.2f})")
    moved = (np.array(place) - [int(room * scale - 6), int((room + 6) * scale)]) / scale
    def along(tick, below):                               # how dark the way of a tick is, or the paper that far beside it
        a = ((tick + moved - [x0, y0] + [0.4, below]) * scale).round().astype(int)
        band = marks[max(a[1] - 3, 0):a[1] + 4, a[0]:a[0] + int(2.2 * scale)]
        return float(band.mean()) if band.size else 0.0

    beside = [[along(tick, off) for off in (-1.6, -1.2, -0.8, 0.8, 1.2, 1.6)] for tick in ticks]
    ink = [max(along(tick, off) for off in (-0.2, 0, 0.2)) - float(np.median(b)) for tick, b in zip(ticks, beside)]
    grain = float(np.median(np.std(beside, axis=1)))
    # A pencil that only stands on the paper leaves a faint mark, so each tick is held against the grain of the paper and
    # not against the darkest one. The highest tick from which on every one marked is within half a step of the touch.
    wrote = [value > max(1.2, 4 * grain) for value in ink]
    first = next((i for i in range(len(wrote)) if all(wrote[i:])), None)
    touch = float(TICKS[first]) if first is not None else None
    return {"dx": round(float(moved[0]), 2), "dy": round(float(moved[1]), 2), "touch": touch, "score": round(float(score), 2),
            "ink": [round(v, 1) for v in ink], "grain": round(grain, 2)}


def learn_pen(result: dict, paper_mm: float | None = None) -> Pen:
    """Puts what `read_test` found into config/pen.json, with the height of the paper it was found on."""
    pen = Pen.load()
    pen.dx, pen.dy = round(pen.dx + result["dx"], 2), round(pen.dy + result["dy"], 2)
    if result["touch"] is not None:
        pen.z_offset = round(pen.z_offset + result["touch"], 2)
        pen.touched_mm = paper_mm
    pen.save()
    return pen


# --- a page --------------------------------------------------------------------------------------------------------------

def _inkplot(*arguments: str, patience: float = 180) -> None:
    if not INKPLOT.exists():
        raise RuntimeError(f"Inkwell's plotter tool is not built: run Scripts/build-inkplot.sh in {INKPLOT.parents[2]}")
    said = subprocess.run([str(INKPLOT), *arguments], capture_output=True, text=True, timeout=patience)
    if said.returncode:
        raise ValueError((said.stderr or said.stdout).strip().splitlines()[-1] if (said.stderr or said.stdout).strip() else "Inkwell failed")


def _settings(folder: Path, touched: bool = False, height: float = 0) -> Path:
    """What Inkwell has to know about the pen and the machine. A height read from the photo may be a millimetre out, too
    much for short lifts, and for the ends of strokes, which a hand presses by only 0.2 mm; so both are used only on paper
    whose height was found by touch. Over a thick notebook every lift is a high one: touched at its edges, a page arched
    more than the pen rose, and thin lines joined the letters."""
    pen, machine, path = Pen.load(), plotter(), folder / "settings.json"
    thick = height > THICK
    lift = pen.lift_mm + (ARCH if thick else 0)
    path.write_text(json.dumps({"pen_offset_x": pen.dx, "pen_offset_y": pen.dy, "skew": pen.skew, "z_offset": pen.z_offset, "pen_up_mm": lift,
                                "pen_hop_mm": min(pen.hop_mm, lift) if touched and not thick else lift,
                                "lift_speed": pen.lift_speed, "realism": pen.realism if touched else 0,
                                "pen_down_mm": -pen.press_mm, "travel_feed": machine.travel_feed, "reach": reach(pen)}, indent=2))
    return path


def _page(folder: Path, photo_path: Path) -> tuple[dict, Path]:
    """What Inkwell reads on the photo, and the photo it could read: with pale squares or little light, a clearer one."""
    def read(path: Path) -> dict:
        _inkplot("page", "--photo", str(path), "--upright", "--camera", str(CAMERA), "--settings", str(_settings(folder)), "--out", str(folder))
        return json.loads((folder / "page.json").read_text())

    try:
        return read(photo_path), photo_path
    except ValueError:
        photo = cv2.imread(str(photo_path))
        if photo is None:
            raise
        clearer = folder / "clearer.jpg"
        cv2.imwrite(str(clearer), _clearer(photo), [cv2.IMWRITE_JPEG_QUALITY, 97])
        return read(clearer), clearer


def find_page(folder: Path, photo_path: Path | None = None) -> dict:
    """MOVES unless a photo is given. The page on the bed: height, shape and free rows."""
    folder.mkdir(parents=True, exist_ok=True)
    if photo_path is None:
        photo_path = folder / "bed.jpg"
        follow_phone(photograph(photo_path))
    return _page(folder, photo_path)[0]


def level(corners: np.ndarray, touches: list) -> np.ndarray:
    """Heights near the corners of a page as x, y, mm: level if it was touched in one place, else a plane through the touches.
    A notebook that lies a millimetre lower on one side comes out blank there."""
    corners, touches = np.asarray(corners, float), np.asarray(touches, float)
    middle, at = touches.mean(axis=0), corners.mean(axis=0) + 0.8 * (corners - corners.mean(axis=0))
    slope = np.linalg.lstsq(touches[:, :2] - middle[:2], touches[:, 2] - middle[2], rcond=None)[0] if len(touches) > 1 else np.zeros(2)
    heights = np.clip(middle[2] + (at - middle[:2]) @ slope, touches[:, 2].min() - 1, touches[:, 2].max() + 1)
    return np.c_[at, heights]


def _plan(command: str, folder: Path, photo_path: Path | None, height: float | None, touches: list | None, *ask: str, felt: bool = False) -> dict:
    """Has Inkwell plan writing for the page on the bed, over the paper's height as it is known best. `felt`: the paper will be
    felt before the writing (feel.py), so it is planned as on touched paper, with the high lifts of a thick notebook."""
    folder.mkdir(parents=True, exist_ok=True)
    if photo_path is None:
        photo_path = folder / "bed.jpg"
        follow_phone(photograph(photo_path))
    page, photo_path = _page(folder, photo_path)
    known = Pen.load().touched_mm
    if touches:
        height = float(np.mean([t[2] for t in touches]))
    elif not felt and height is None and known is not None and abs(page["height_mm"] - known) < SAME_PAPER:
        height = known                                    # the same notebook: touch is ten times surer than the photo
    heights = []
    if height is not None:
        # Such paper is taken for level unless touch says otherwise: the photo saw a slope of 1.7 mm on a page that touch
        # found level to 0.3, and the writing came out dark on one side and faint on the other.
        # Four touches or more say how the page arches, and Inkwell bends its surface to them; made level first, they lost
        # 2.5 mm beside the fold of a thick notebook.
        arched = len(touches or []) >= 4
        heights = [] if arched else ["--height", str(height)]
        for x, y, mm in touches if arched else level(page["corners_mm"], touches or [(0, 0, height)]):
            heights += ["--touch", f"{x:.2f},{y:.2f},{mm:.2f}"]
    level_mm = page["height_mm"] if height is None else height
    settings = _settings(folder, felt or height is not None, max(level_mm, THICK + 0.1) if felt else level_mm)
    whole = [command, "--photo", str(photo_path), "--upright", "--camera", str(CAMERA), "--settings", str(settings),
             "--out", str(folder), *ask, *heights]
    _inkplot(*whole)
    report = json.loads((folder / "report.json").read_text())
    if "--no-check" not in ask and _unread(report) and not (UNREADABLE.exists() and time.time() - UNREADABLE.stat().st_mtime < GIVEN_UP):
        # The Mac prepares its text recognition anew for a new build or after an update, for minutes. Until then Inkwell
        # plans without reading its words back, and more of them come out hard to read: paper is worth the wait.
        try:
            # Not in two goes: with a full disk the Mac cannot keep what it prepared, and the next program begins anew.
            _inkplot(*whole, "--patience", str(int(WARMING * 2 / 3)), patience=WARMING)
            report = json.loads((folder / "report.json").read_text())
        except (ValueError, subprocess.TimeoutExpired):
            pass
        if _unread(report):                               # it does not work today: the next page need not wait as long again
            UNREADABLE.parent.mkdir(exist_ok=True)
            UNREADABLE.touch()
    if _unread(report):
        report["unchecked"] = True
    check(folder / "job.gcode")
    under = under_straps(folder)
    if under > 0:
        raise ValueError(f"the writing would go {under:.1f} mm on to a strap: move the strap out towards the paper's edge")
    return report


def under_straps(folder: Path) -> float:
    """How many millimetres of the planned writing would end on the straps that hold the sheet. Inkwell keeps off them; this is
    the last look before a pen comes down on plastic."""
    try:
        page = json.loads((folder / "page.json").read_text())
        words = json.loads((folder / "strokes.json").read_text())["words"]
    except (OSError, ValueError, KeyError):
        return 0.0
    bands, corners = page.get("bands_mm") or [], np.asarray(page.get("corners_mm") or [], float)
    points = [point[:2] for word in words for stroke in word["strokes"] for point in stroke]
    if not bands or len(corners) != 4 or not points:
        return 0.0
    # The straps are given where they cross the middle of the sheet, and lean as the sheet does.
    (left, top), (low, bottom) = (corners[0] + corners[1]) / 2, (corners[2] + corners[3]) / 2
    x, y = np.array(points, float).T
    x, middle = x - (y - (top + bottom) / 2) * (low - left) / (bottom - top), (left + low) / 2
    return float(max(max(x.max() - a if (a + b) / 2 > middle else b - x.min() for a, b in bands), 0.0))


def _unread(report: dict) -> bool:
    """Whether words were planned that nobody read back."""
    return report.get("words", 0) > 3 and report.get("words_read") == 0


def prepare(text_path: Path, folder: Path, hand: str = "", size: float = 1.0, rows: str = "", seed: int = 1,
            height: float | None = None, photo_path: Path | None = None, width: float = 1.0, lines: float = 1.0,
            touches: list | None = None, felt: bool = False) -> dict:
    """MOVES unless a photo is given. Text to checked G-code for the page that is on the bed now, with a preview.
    `touches` are places where the paper's height was found by touch, each x, y, mm."""
    ask = ["--text", str(text_path), "--size", str(size), "--seed", str(seed)]
    for name, value in (("--hand", hand), ("--rows", rows), ("--width", width if width != 1 else ""), ("--lines", lines if lines != 1 else "")):
        if value != "":
            ask += [name, str(value)]
    return _plan("plan", folder, photo_path, height, touches, *ask, felt=felt)


def prepare_document(path: Path, folder: Path, sheet: int = 1, height: float | None = None, photo_path: Path | None = None,
                     touches: list | None = None, felt: bool = False, after: dict | None = None) -> dict:
    """MOVES unless a photo is given. One sheet of a paper made in Zoshyt, Inkwell's page editor, to checked G-code: every
    text, formula and drawing at the squares where it stands there.

    `after` is the report of the sheet before it. Which drawings of the words are taken, and so where the lines break, hangs
    on whether the words could be read back. That may change between two pages, and a line would be lost or written twice."""
    ask, read = ["--document", str(path), "--sheet", str(sheet)], not (after or {}).get("unchecked")
    for more in [] if read else ["--no-check"], ["--no-check"]:
        report = _plan("plan", folder, photo_path, height, touches, *ask, *more, felt=felt)
        ends, begins = (after or {}).get("words_through"), report.get("words_before")
        if ends is None or begins is None or ends == begins:
            return report
        if more:
            break
    raise ValueError("on this page the text would not go on where the last one ended: put in paper like the last")


def copy(original: Path, folder: Path, part: str = "", at: str = "", seed: int = 1, height: float | None = None,
         photo_path: Path | None = None, touches: list | None = None, felt: bool = False) -> dict:
    """MOVES unless a photo is given. The writing on a photo of a squared page to G-code for the page on the bed, square for
    square. `part` is left,top,right,bottom in squares of the original, `at` the column,row its corner comes to."""
    ask = ["--original", str(original), "--seed", str(seed)] + (["--part", part] if part else []) + (["--at", at] if at else [])
    return _plan("copy", folder, photo_path, height, touches, *ask, felt=felt)


def check(gcode_path: Path) -> list[str]:
    """The program's lines, refused before anything moves if one of them is out of the machine's travel."""
    machine = plotter()
    lines = [l.split(";")[0].strip() if not l.startswith("; pause") else l.strip() for l in gcode_path.read_text().splitlines()]
    lines = [l for l in lines if l]
    for line in lines:
        if line.startswith(";"):
            continue
        if len(line) > 63:
            raise ValueError(f"line too long for the board: {line}")
        if not re.match(r"(G0|G1|G90|M400|M204)\b", line):
            raise ValueError(f"not a line for writing: {line}")
        for axis, value in re.findall(r"([XYZ])(-?\d+(?:\.\d+)?)", line):
            if not (WRITE_X_MIN if axis == "X" else 0) <= float(value) <= {"X": machine.x_max, "Y": machine.y_max, "Z": 60.0}[axis]:
                raise ValueError(f"outside the travel: {line}")
    return lines


def _run(lines: list[str], pen_up: str, progress=None, camera: PixelEye | None = None, later: list[str] | None = None,
         taps: int | None = None) -> dict:
    """Sends lines and waits. A tap on the phone's screen stops the pen, also one made since `taps` were counted. `later` is
    what comes after these lines on the same page, for the case that the power goes."""
    if camera is not None and taps is None:
        try:
            taps = camera.status().get("stop_pressed")
        except EyeError:
            camera = None
    OUT.mkdir(exist_ok=True)
    LEFT_LOW.touch()                                      # should the power go, the pen stays where it is, and nobody knows how high
    daemon.ask({"do": "run", "lines": lines, "pen_up": pen_up, **({} if later is None else {"later": later})})
    while True:
        time.sleep(0.5)
        state = daemon.ask({"do": "status"})["job"]
        if progress:
            progress(state)
        if state["state"] != "writing":
            if state["state"] == "done" or _answers_homed():
                LEFT_LOW.unlink(missing_ok=True)          # the pen was lifted, and the board knows where it is
            return state
        if taps is not None:
            try:
                if camera.status().get("stop_pressed") != taps:
                    daemon.ask({"do": "stop"})
                    taps = None
            except EyeError:
                pass                                      # a phone that is asleep must not spoil the page


def _answers_homed() -> bool:
    try:
        return _board_homed()
    except (legacy.PlotterError, OSError):
        return False


def laid_over(before: np.ndarray, after: np.ndarray) -> np.ndarray:
    """`after` as the phone would have taken it from where it was for `before`: a phone that slips while the pen works moves
    the whole picture, and ruled lines beside where they were look like ink."""
    try:
        shift = bed.shift_of_plate(before, after)
    except ValueError:                                    # not enough of the plate is seen to tell
        return after
    h, w = before.shape[:2]
    corners = np.float64([[[0, 0], [w, 0], [w, h], [0, h]]])
    if np.linalg.norm(cv2.perspectiveTransform(corners, shift) - corners, axis=2).max() < SLIPPED:
        return after                                      # as sharp as it is
    return cv2.warpPerspective(after, np.linalg.inv(shift), before.shape[1::-1], borderMode=cv2.BORDER_REPLICATE)


def moved(before: np.ndarray, after: np.ndarray, camera: Camera) -> float:
    """How far, in millimetres, what lies on the bed has moved on it between two photos: the worst of nine places."""
    a, b = (cv2.cvtColor(p, cv2.COLOR_BGR2GRAY).astype(np.float32) for p in (before, laid_over(before, after)))
    worst, half = [], 200
    for x in (50, 95, 140):
        for y in (60, 115, 170):
            px, py = apply_homography(np.linalg.inv(camera.to_bed), np.array([[x, y]], float))[0].astype(int)
            if not (half <= px < a.shape[1] - half and half <= py < a.shape[0] - half):
                continue
            window = np.s_[py - half:py + half, px - half:px + half]
            (dx, dy), sure = cv2.phaseCorrelate(a[window], b[window], cv2.createHanningWindow((2 * half, 2 * half), cv2.CV_32F))
            if sure > 0.1:
                ends = apply_homography(camera.to_bed, np.array([[px, py], [px + dx, py + dy]], float))
                worst.append(float(np.linalg.norm(ends[1] - ends[0])))
    return max(worst) if worst else float("inf")


def _over_the_straps(lines: list[str]) -> list[str]:
    """The same program, begun high up: from its parking place the pen crosses the straps to its first letter at PARK_Z and
    only comes down there. Lowered first, it hooked the end of the right strap and pulled it over the page."""
    for line in lines:
        at = re.match(r"G[01] X(-?[\d.]+) Y(-?[\d.]+)", line)
        if at:
            return ["G90", f"G1 Z{PARK_Z:.2f} F600", f"G0 X{at[1]} Y{at[2]} F6000", *lines]
    return lines


def _with_progress(lines: list[str], minutes: float, page: int, pages: int) -> list[str]:
    """The same program with the display told how far it is, at every percent."""
    out, last = [], -1
    for i, line in enumerate(lines):
        percent = 100 * i // len(lines)
        if percent != last:
            out.append(f"M73 P{percent} R{minutes * (100 - percent) / 100:.0f} C{page} D{pages}")
            last = percent
        out.append(line)
    return out


def _follow(lines: list[str], by: np.ndarray, known: np.ndarray) -> tuple[list[str], np.ndarray]:
    """The lines moved with the sheet; only as far as before if the pen can't get there."""
    machine, moved_lines = plotter(), slide.shifted(lines, by)
    for line in moved_lines:
        x, y = (re.search(rf"^G[01]\b.*{axis}(-?[\d.]+)", line) for axis in "XY")
        if x and not WRITE_X_MIN <= float(x[1]) <= machine.x_max or y and not 0 <= float(y[1]) <= machine.y_max:
            return slide.shifted(lines, known), known
    return moved_lines, by


def write(gcode_path: Path, progress=None, page: int = 1, pages: int = 1, stopped=None) -> dict:
    """MOVES, PEN DOWN. Sends one prepared page and waits for it. Refuses if the page has moved since it was planned.

    The sheet may creep under its straps while it is written on. After the first line, and then less and less often, the pen is
    taken away for a photo, and what is left of the page follows the sheet (slide.py). `stopped` says whether to end there."""
    from . import carry_on
    lines = check(gcode_path)
    if _version() >= (2, 0):
        report = gcode_path.parent / "report.json"
        minutes = json.loads(report.read_text()).get("minutes", 0) if report.exists() else 0
        lines = _with_progress(lines, minutes, page, pages)
        show("M70 S0")
    _need_home()
    planned_on, watch = gcode_path.parent / "bed.jpg", None
    if planned_on.exists():
        now = photograph(gcode_path.parent / "start.jpg")
        off = moved(cv2.imread(str(planned_on)), now, Camera.load(CAMERA))
        if off > 0.5:
            raise ValueError("the notebook has moved since the text was laid out: lay it out again")
        watch = slide.Watch.of(gcode_path.parent, Camera.load(CAMERA))
    up, away = f"G1 Z{PARK_Z:.2f} F600", [f"G1 Z{PARK_Z:.2f} F600", f"G0 X{PARK_X:.1f} Y0 F6000", "M400"]
    try:
        camera = eye()
    except EyeError:
        camera = None
    if watch is None:
        return _run(_over_the_straps(lines) + away, up, progress, camera)     # a stop lifts it as high, wherever it is
    try:
        taps = camera.status().get("stop_pressed") if camera else None
    except EyeError:
        taps = None
    clicks, begin, seconds, repeats, pen, slides = presses(), 0, 0.0, 0, Pen.load(), []
    known, by = np.zeros(2), watch.look(now)
    watch.budget = slide.SOON                             # it creeps most under the first lines
    while True:
        slides.append({"line": begin, "mm": np.round(watch.by, 3).tolist(), "seen": watch.seen})
        (gcode_path.parent / "slides.json").write_text(json.dumps(slides))
        left, known = _follow(lines[begin:], by, known)
        end = slide.pause(lines, begin, watch.budget)
        size = len(left) if end is None else end - begin
        # The pace and the way of counting set before are still those of the lines to come.
        set_before = [l for l in lines[:begin] if l.startswith("M204")][-1:] + slide.shifted(slide.once_more(lines, begin), known)
        if np.linalg.norm(by) > slide.LOOSE:              # not a ValueError: something is written already
            carry_on.keep(_over_the_straps(set_before + left) + away)     # it goes on where the sheet lies now
            raise RuntimeError(f"the sheet has slid by {np.linalg.norm(by):.1f} mm: the straps do not hold it")

        def told(state: dict) -> None:
            if progress:
                done = begin + size * float(state.get("percent") or 0) / 100
                over = state["state"] == "done" and end is not None
                progress({**state, "percent": int(100 * done / len(lines)), **({"state": "writing"} if over else {})})

        state = _run(_over_the_straps(set_before + left[:size]) + away, up, told, camera,
                     later=left[size:] + away if end is not None else [], taps=taps)
        seconds, repeats = seconds + float(state.get("seconds") or 0), repeats + int(state.get("repeats") or 0)
        if state["state"] != "done" or end is None:
            return {**state, "percent": int(100 * (begin + size * float(state.get("percent") or 0) / 100) / len(lines)),
                    "seconds": round(seconds, 1), "repeats": repeats}
        watch.wrote(left[:size], pen)
        if not homed():
            # The way to the plotter was lost for so long that the motors were let go. By now the head may have been moved and the
            # sheet taken away: nothing goes on by itself.
            pace = [l for l in lines[:end] if l.startswith("M204")][-1:]
            carry_on.keep(_over_the_straps(pace + left[size:]) + away)
            raise RuntimeError("the plotter was out of reach for so long that its motors were let go: the rest of the page waits")
        photo, now_clicks = photograph(gcode_path.parent / "start.jpg"), presses()    # the newest is what a cut-off page is held against
        if stopped is not None and stopped() or clicks and now_clicks and now_clicks[1] > clicks[1]:
            carry_on.forget()
            return {**state, "state": "stopped", "percent": 100 * end // len(lines), "seconds": round(seconds, 1), "repeats": repeats}
        begin, by = end, watch.look(photo)
        cv2.imwrite(str(gcode_path.parent / f"look-{len(slides)}.jpg"), photo, [cv2.IMWRITE_JPEG_QUALITY, 92])    # for again.py


def slid(folder: Path, photo: np.ndarray) -> np.ndarray | None:
    """How far the sheet of the page just written lies from where it was when the page was laid out; None if nothing tells."""
    watch = slide.Watch.of(folder, Camera.load(CAMERA)) if CAMERA.exists() else None
    if watch is None:
        return None
    watch.wrote((folder / "job.gcode").read_text().splitlines(), Pen.load())
    by = watch.look(photo)
    if watch.seen:
        return by
    try:                                                  # not to be told on the full page: then as at the last look while it was written
        last = json.loads((folder / "slides.json").read_text())[-1]
        return np.array(last["mm"], float) if last["seen"] else None
    except (OSError, ValueError, LookupError):
        return None


def test_strokes(folder: Path, paper_mm: float, x: float, y: float) -> dict:
    """MOVES, PEN DOWN. Draws the test marks with their first tick at x, y on a free piece of the page and reads them."""
    _need_home()
    folder.mkdir(parents=True, exist_ok=True)
    pen, camera = Pen.load(), Camera.load(CAMERA)
    lines = _over_the_straps(test_program(paper_mm, x, y, pen))
    before = photograph(folder / "before.jpg")
    state = _run(lines, f"G1 Z{PARK_Z:.2f} F600", None, eye())
    if state["state"] != "done":
        raise legacy.PlotterError(f"the test was not finished: {state.get('error', state['state'])}")
    after = photograph(folder / "after.jpg")
    return read_test(before, after, camera, paper_mm, x, y, pen)
