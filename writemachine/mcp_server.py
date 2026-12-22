"""The machine's connection to Claude: an MCP server.

Claude Code starts this from `.mcp.json` and gets tools to prepare a page, look at it, move the machine,
write, stop, photograph and check. Three kinds of machine sit behind the same tools:

  simulate   nothing plugged in; every command is accepted and remembered. For trying the whole flow.
  old        the SimplePlotter as it stands: its own firmware over USB, pen lifted by Z.
  klipper    the rebuilt machine, through Moonraker: servo pen, camera, page turner.

Which one is kept in config/connection.json. Nothing moves until a tool that moves is called; the tool
descriptions say which those are.
"""
from __future__ import annotations

import functools
import json
import threading
import time
import traceback
from dataclasses import asdict
from pathlib import Path

import cv2
import numpy as np
from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import daemon, gcode, job, legacy, pageturn, registration, station, tuning, verify
from .driver import DryRun, MachineError, Moonraker, PhoneCamera
from .plan import PagePlan
from .profile import LIMITS, Profile, clamp

ROOT = Path(__file__).resolve().parent.parent
CONNECTION = ROOT / "config" / "connection.json"
JOBS = ROOT / "out"

server = MCPServer(
    "write-machine",
    instructions=(
        "Drives a handwriting plotter. Usual order: connect, prepare_text, show_page (look before writing), home, "
        "outline (pen up, shows where the text will go), then write_page only after the user has confirmed the "
        "paper and pen are ready. write_page returns at once; poll job_status. stop lifts the pen and ends the job. "
        "After writing: photograph the page and check_page. Tools marked MOVES move the real machine: never call "
        "them without the user's go-ahead in this conversation. Units are millimetres."
    ),
)


def tool():
    """Registers a tool whose refusals reach Claude as plain messages: what is wrong and what to do about it."""
    def register(function):
        @functools.wraps(function)
        def guarded(*args, **kwargs):
            try:
                return function(*args, **kwargs)
            except ToolError:
                raise
            except (ValueError, RuntimeError, OSError, legacy.PlotterError, MachineError) as error:
                raise ToolError(str(error)) from error
        return server.tool()(guarded)
    return register


class State:
    backend: str = "simulate"
    port: str | None = None
    host: str = "http://writemachine.local"
    camera: str = ""            # address of a phone running IP Webcam, if one is the machine's camera
    tuning: dict = {}
    link: legacy.Link | None = None
    moonraker: Moonraker | None = None
    sim_port: legacy.SimulatedPort | None = None
    thread: threading.Thread | None = None
    stop_requested: bool = False
    job: dict = {"state": "idle"}
    homed: bool = False


S = State()


def _load_connection() -> None:
    if CONNECTION.exists():
        saved = json.loads(CONNECTION.read_text())
        S.backend, S.port, S.host = saved.get("backend", "simulate"), saved.get("port"), saved.get("host", S.host)
        S.camera = saved.get("camera", "")


def _profile_path() -> Path:
    return ROOT / "profiles" / "default.json"


def _plan_path(name: str, page: int) -> Path:
    path = JOBS / name / f"page{page}.json"
    if not path.exists():
        raise ValueError(f"no page {page} in job '{name}': run prepare_text first")
    return path


def _old_plotter() -> legacy.OldPlotter:
    path = ROOT / "config" / "old_plotter.json"
    return legacy.OldPlotter(**json.loads(path.read_text())) if path.exists() else legacy.OldPlotter()


def _machine() -> gcode.Machine:
    return gcode.Machine(**json.loads((ROOT / "config" / "machine.json").read_text()))


def _notebook() -> pageturn.Notebook:
    return pageturn.Notebook(**json.loads((ROOT / "config" / "notebook.json").read_text()))


def _limits() -> tuple[float, float]:
    if S.backend == "klipper":
        m = _machine()
        return m.x_max, m.y_max
    p = _old_plotter()
    return p.x_max, p.y_max


def _need_link() -> legacy.Link:
    if S.backend == "klipper":
        raise ValueError("this tool is for the old plotter or the simulation; the connection is set to klipper")
    if S.link is None:
        raise ValueError("not connected: call connect first")
    return S.link


def _need_klipper() -> Moonraker:
    if S.backend != "klipper" or S.moonraker is None:
        raise ValueError("this needs the rebuilt machine: connect with backend 'klipper'")
    return S.moonraker


def _busy() -> None:
    if S.thread is not None and S.thread.is_alive():
        raise ValueError("a page is being written: wait for job_status to say it is done, or call stop")


def _send(command: str) -> None:
    """One G-code command to whichever machine is connected."""
    if S.backend == "klipper":
        _need_klipper().gcode(command)
    else:
        _need_link().send(command)


def _pen_up_command() -> str:
    if S.backend == "klipper":
        return "PEN_UP"
    p = _old_plotter()
    return p.up


def _picture(path: Path, largest: int = 1600) -> Image:
    picture = cv2.imread(str(path))
    if picture is None:
        raise ValueError(f"cannot read {path}")
    scale = largest / max(picture.shape[:2])
    if scale < 1:
        picture = cv2.resize(picture, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    ok, data = cv2.imencode(".jpg", picture, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return Image(data=data.tobytes(), format="jpeg")


@tool()
def connect(backend: str = "", port: str = "", host: str = "", camera: str = "") -> dict:
    """Connects to the machine and remembers the choice. backend: 'simulate', 'old' (SimplePlotter firmware over
    USB) or 'klipper' (rebuilt machine, give host like http://writemachine.local). With no arguments it reconnects
    with the saved choice. For 'old' the port is found by itself if only one is plugged in. Opening the port
    restarts the old board; it does not move. camera: address of a phone running the IP Webcam app, such as
    http://192.168.1.50:8080, when a phone is the machine's camera ('none' forgets it)."""
    _busy()
    _load_connection()
    if backend:
        if backend not in ("simulate", "old", "klipper"):
            raise ValueError("backend must be simulate, old or klipper")
        S.backend = backend
    if port:
        S.port = port
    if host:
        S.host = host
    if camera:
        S.camera = "" if camera == "none" else camera
    S.link, S.moonraker, S.sim_port, S.homed = None, None, None, False
    details: dict = {}
    if S.backend == "simulate":
        S.sim_port = legacy.SimulatedPort()
        S.link = legacy.Link(S.sim_port, pen_up=_pen_up_command(), sleep=lambda seconds: None)
        details["note"] = "simulation: commands are accepted and recorded, nothing moves"
    elif S.backend == "old":
        station.connect(S.port or "")
        S.link = daemon.DaemonLink(_pen_up_command())
        S.homed = station.homed()
        details["firmware"] = S.link.send("M115")
        details["position"] = S.link.send("M114")
    else:
        S.moonraker = Moonraker(S.host, camera=PhoneCamera(S.camera) if S.camera else None)
        details["klipper"] = S.moonraker.state()
        S.homed = "xyz" in details["klipper"].get("homed", "")
    CONNECTION.parent.mkdir(parents=True, exist_ok=True)
    CONNECTION.write_text(json.dumps({"backend": S.backend, "port": S.port, "host": S.host, "camera": S.camera}, indent=2))
    return {"backend": S.backend, "port": S.port, "host": S.host if S.backend == "klipper" else None,
            "camera": S.camera or ("the Pi's" if S.backend == "klipper" else None), **details}


@tool()
def machine_status() -> dict:
    """What is connected, whether it is homed, its travel, and the state of the current or last writing job."""
    _load_connection() if S.link is None and S.moonraker is None else None
    x_max, y_max = _limits()
    status = {"backend": S.backend, "connected": S.link is not None or S.moonraker is not None, "homed": S.homed,
              "travel_mm": {"x": x_max, "y": y_max}, "job": S.job}
    if S.backend == "klipper" and S.moonraker is not None:
        status["klipper"] = S.moonraker.state()
    elif S.backend == "old" and S.link is not None and not (S.thread and S.thread.is_alive()):
        status["position"] = S.link.send("M114")
    return status


@tool()
def prepare_text(text: str, name: str = "job", pages: str = "grid-a", hand: str = "handwriting", tries: int = 3, size: float = 1.0) -> dict:
    """Lays text out in the writer's hand with Inkwell and traces it into pen strokes. Moves nothing. `pages` is an
    Inkwell gallery page (grid-a ... grid-g, ruled-a) or the path of a scanned page without extension. `tries` lays
    it out that many times with different samples of each word and keeps the one whose words read best once
    retraced. Text notation is Inkwell's: '# Title' starts a subject, x_1, x^2, {a+b/2} for a fraction.
    Returns a report per page; look at the result with show_page."""
    folder = JOBS / name
    folder.parent.mkdir(parents=True, exist_ok=True)
    text_path = JOBS / f"{name}.txt"
    text_path.write_text(text)
    profile = Profile.load(_profile_path())
    unread: list[str] = []
    seed = 1
    if tries > 1:
        seed, unread = job.best_layout(text_path, folder, profile, tries, pages=pages, hand=hand, size=size, check_words=False)
    else:
        job.layout(text_path, folder, pages=pages, hand=hand, size=size, check_words=False)
    reports = []
    for plan_path in job.plan_files(folder):
        _, _, _, report = job.trace(plan_path, profile, folder)
        reports.append(asdict(report))
    return {"job": name, "pages": reports, "seed": seed, "words_that_do_not_read_once_retraced": unread}


@tool()
def show_page(name: str = "job", page: int = 1, view: str = "pen") -> Image:
    """A picture of a prepared page. view: 'pen' (as a pen would draw it), 'order' (each stroke its own colour, a
    dot where the pen lands) or 'inkwell' (Inkwell's own picture on notebook paper). Moves nothing."""
    _plan_path(name, page)
    file = {"pen": f"page{page}.pen.png", "order": f"page{page}.order.png", "inkwell": f"page{page}.jpg"}.get(view)
    if file is None:
        raise ValueError("view must be pen, order or inkwell")
    return _picture(JOBS / name / file)


def _program(name: str, page: int, origin_x: float, origin_y: float, y_down: bool, angle: float):
    profile = Profile.load(_profile_path())
    plan_path = _plan_path(name, page)
    plan, strokes, motion, report = job.trace(plan_path, profile)
    placer = registration.FixedPlacement(origin=(origin_x, origin_y), angle_degrees=angle, flip_y=not y_down)
    if S.backend == "klipper":
        program = gcode.write_page(motion, placer, profile, _machine(), title=f"{name} page {page}")
    else:
        program = legacy.write_page(strokes, placer, _old_plotter(), profile, title=f"{name} page {page}")
    return program, report


@tool()
def where_will_it_write(name: str = "job", page: int = 1, origin_x: float = 30.0, origin_y: float = 170.0, y_down: bool = False,
                        angle: float = 0.0) -> dict:
    """Says which part of the bed a page would cover and how long it would take, without moving. origin is the machine
    X,Y where the top left corner of the page's writing area goes. Fails with the needed range if it does not fit."""
    program, report = _program(name, page, origin_x, origin_y, y_down, angle)
    x0, y0, x1, y1 = program.bounds
    return {"x": [round(x0, 1), round(x1, 1)], "y": [round(y0, 1), round(y1, 1)], "minutes": round(program.seconds / 60, 1),
            "strokes": report.strokes, "ink_m": round(program.ink_mm / 1000, 2), "lines": len(program.lines)}


@tool()
def home() -> dict:
    """MOVES. Homes all axes. On the old plotter Z homes downwards: the pen must be out or well clear first."""
    _busy()
    for line in (legacy.HOME if S.backend != "klipper" else ("G28",)):
        _send(line)
    S.homed = True
    return {"homed": True}


@tool()
def move_to(x: float, y: float) -> dict:
    """MOVES. Lifts the pen and moves it over machine X,Y. Refused outside the machine's travel or before homing."""
    _busy()
    x_max, y_max = _limits()
    if not (0 <= x <= x_max and 0 <= y <= y_max):
        raise ValueError(f"outside the travel: X 0..{x_max}, Y 0..{y_max}")
    if not S.homed:
        raise ValueError("home first")
    _send(_pen_up_command())
    _send(f"G0 X{x:.2f} Y{y:.2f} F6000")
    return {"x": x, "y": y}


@tool()
def pen(down: bool) -> dict:
    """MOVES. Puts the pen down on the paper or lifts it, where it stands. Use it to set the pen's height in its holder."""
    _busy()
    if not S.homed:
        raise ValueError("home first")
    if not down:
        _send(_pen_up_command())
    elif S.backend == "klipper":
        _send("PEN_DOWN")
    else:
        p = _old_plotter()
        _send(p.z(p.pen_down_z))
    return {"pen": "down" if down else "up"}


@tool()
def outline(name: str = "job", page: int = 1, origin_x: float = 30.0, origin_y: float = 170.0, y_down: bool = False, angle: float = 0.0) -> dict:
    """MOVES, pen up. Runs the pen round the edge of where the page's text would go, so the user can see it lands on
    the paper. Always do this and get the user's yes before write_page."""
    _busy()
    if not S.homed:
        raise ValueError("home first")
    program, _ = _program(name, page, origin_x, origin_y, y_down, angle)
    x0, y0, x1, y1 = program.bounds
    _send(_pen_up_command())
    for px, py in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)):
        _send(f"G0 X{px:.2f} Y{py:.2f} F3000")
    return {"ran_round": {"x": [round(x0, 1), round(x1, 1)], "y": [round(y0, 1), round(y1, 1)]}}


def _write_job(program, title: str) -> None:
    S.job = {"state": "writing", "title": title, "started": time.strftime("%H:%M:%S"), "percent": 0,
             "expected_minutes": round(program.seconds / 60, 1)}
    started = time.time()
    try:
        if S.backend == "klipper":
            _need_klipper().run_file(f"{title.replace(' ', '_')}.gcode", program.text(), limit_s=program.seconds * 3 + 300)
        else:
            _need_link().stream(program.lines, progress=lambda done, total: S.job.update(percent=done * 100 // total),
                                should_stop=lambda: S.stop_requested)
        S.job.update(state="done", percent=100, minutes=round((time.time() - started) / 60, 1))
    except legacy.Stopped:
        S.job.update(state="stopped", minutes=round((time.time() - started) / 60, 1))
    except Exception as error:
        S.job.update(state="failed", error=str(error), detail=traceback.format_exc(limit=2))
    finally:
        S.stop_requested = False


@tool()
def write_page(name: str = "job", page: int = 1, origin_x: float = 30.0, origin_y: float = 170.0, y_down: bool = False, angle: float = 0.0) -> dict:
    """MOVES, INK. Writes a prepared page with the pen at the given origin (machine X,Y of the writing area's top left).
    Returns at once; follow it with job_status and end it with stop. Only after outline and the user's go-ahead.
    y_down: set if an earlier page came out mirrored top to bottom."""
    _busy()
    if not S.homed:
        raise ValueError("home first")
    program, report = _program(name, page, origin_x, origin_y, y_down, angle)
    (JOBS / name / f"page{page}.sent.gcode").write_text(program.text())
    S.stop_requested = False
    S.thread = threading.Thread(target=_write_job, args=(program, f"{name} page {page}"), daemon=True)
    S.thread.start()
    return {"started": True, "expected_minutes": round(program.seconds / 60, 1), "strokes": report.strokes}


@tool()
def job_status() -> dict:
    """How far the current writing job is, or how the last one ended (done, stopped, failed with the reason)."""
    return S.job


@tool()
def stop() -> dict:
    """Ends the writing job and lifts the pen. The old plotter finishes the short segment it is in first."""
    if S.thread is None or not S.thread.is_alive():
        return {"stopped": False, "note": "nothing was running"}
    S.stop_requested = True
    if S.backend == "klipper":
        _need_klipper().cancel()
    S.thread.join(timeout=30)
    return {"stopped": not S.thread.is_alive(), "job": S.job}


@tool()
def check_page(photo_path: str, name: str = "job", page: int = 1, apply: bool = False) -> dict:
    """Compares a photo of the written page (any camera, the whole page in view, straight on) with what was planned:
    how much of the line carries ink, late starts, line width, where the ink sits against the plan, and which words
    no longer read. Advises changes to the pen profile; apply=True makes them (undo_profile takes them back)."""
    plan_path = _plan_path(name, page)
    folder = JOBS / name / "check"
    profile = Profile.load(_profile_path())
    plan = PagePlan.load(plan_path)
    _, strokes, _, _ = job.trace(plan_path, profile)
    seen, how = job.scan_and_frame(photo_path, plan, folder, f"seen{page}")
    if how == "not found":
        raise ValueError("the planned writing was not found on this photo: is it the right page, whole and straight on?")
    framed = folder / f"seen{page}.framed.png"
    cv2.imwrite(str(framed), (seen * 255).astype(np.uint8))
    geometry_report = verify.geometry(plan, seen)
    ink_report = verify.ink(plan, strokes, seen, shift_mm=(geometry_report.dx, geometry_report.dy))
    changes = verify.advise(profile, geometry_report, ink_report, machine_error=(geometry_report.dx, -geometry_report.dy))
    unread = [w["text"] for w in verify.read_back(plan_path, framed, folder, job.INKPLAN)]
    weak = [plan.words[i].text for i in ink_report.weak_words if 0 <= i < len(plan.words)]
    if apply and changes:
        profile.change(f"check of {name} page {page}", **changes)
        profile.save(_profile_path())
    return {"line_missing": round(ink_report.missing, 3), "late_starts": round(ink_report.late_starts, 3),
            "early_ends": round(ink_report.early_ends, 3), "line_width_mm": round(ink_report.width_mm, 2),
            "offset_mm": [round(geometry_report.dx, 2), round(geometry_report.dy, 2)], "match": round(geometry_report.confidence, 2),
            "words_with_missing_ink": weak, "words_that_do_not_read": unread,
            "advised_changes": {k: round(v, 3) for k, v in changes.items()}, "applied": bool(apply and changes)}


@tool()
def get_profile() -> dict:
    """The pen and paper profile: pen force, speeds, landing and lifting distances, learned offsets, and the last changes."""
    profile = asdict(Profile.load(_profile_path()))
    profile["history"] = profile["history"][-5:]
    profile["limits"] = LIMITS
    return profile


@tool()
def set_profile(values: dict[str, float], reason: str) -> dict:
    """Changes profile settings (for example {"press_mm": 0.7, "draw_speed": 35}). Each is held inside its limits and
    recorded with the reason, so undo_profile can take it back."""
    profile = Profile.load(_profile_path())
    record = profile.change(reason, **{key: clamp(key, float(value)) for key, value in values.items()})
    profile.save(_profile_path())
    return record


@tool()
def undo_profile() -> dict:
    """Takes back the last change to the profile."""
    profile = Profile.load(_profile_path())
    record = profile.undo()
    if record:
        profile.save(_profile_path())
    return record or {"note": "nothing to undo"}


@tool()
def take_photo(name: str = "photo") -> Image:
    """Returns the machine camera's picture and keeps it as out/<name>.jpg for check_page or read_tuning_sheet.
    With a phone as the camera this works on any machine. MOVES on the rebuilt machine only: the bed is parked under
    the camera first. On the old plotter nothing moves, so the pen must already be clear of the page."""
    _busy()
    if S.backend == "klipper":
        machine = _need_klipper()
        machine.gcode("PARK_FOR_PHOTO")
        return _picture(machine.snapshot(JOBS / f"{name}.jpg"))
    if not S.camera:
        raise ValueError("no camera: connect with camera='http://<phone address>:8080' (IP Webcam app), or photograph the "
                         "page yourself and give the file to check_page")
    return _picture(PhoneCamera(S.camera).snapshot(JOBS / f"{name}.jpg"))


def _tuning_sheet(setting: str) -> tuning.Sheet:
    ladders = tuning.LADDERS["klipper" if S.backend == "klipper" else "old"]
    if setting not in ladders:
        raise ValueError(f"this machine can tune: {', '.join(ladders)}")
    low, high = ladders[setting]
    return tuning.Sheet(tuning.ladder(setting, low, high))


@tool()
def write_tuning_sheet(setting: str = "", origin_x: float = 30.0, origin_y: float = 170.0, y_down: bool = False) -> dict:
    """MOVES, INK. Writes eight rows of the same test line, each with a different value of one pen setting, lightest
    first. Then photograph the sheet and call read_tuning_sheet, which picks the best row. setting: 'pen_down_z' on
    the old plotter (the default there); 'press_mm' (default), 'land_lead_mm' or 'draw_speed' on the rebuilt machine.
    The sheet is 112 x 134 mm; origin is the machine X,Y of its top left. On notebook paper keep it clear of the
    red margin line: Inkwell treats ink touching that line as part of the page, not as writing. Returns at once: follow with job_status."""
    _busy()
    if not S.homed:
        raise ValueError("home first")
    setting = setting or ("press_mm" if S.backend == "klipper" else "pen_down_z")
    sheet = _tuning_sheet(setting)
    placer = registration.FixedPlacement(origin=(origin_x, origin_y), flip_y=not y_down)
    profile = Profile.load(_profile_path())
    if S.backend == "klipper":
        program = tuning.program(sheet, "klipper", placer, profile, machine=_machine())
    else:
        program = tuning.program(sheet, "old", placer, profile, plotter=_old_plotter())
    x0, y0, x1, y1 = program.bounds
    x_max, y_max = _limits()
    if x0 < 0 or y0 < 0 or x1 > x_max or y1 > y_max:
        raise ValueError(f"the sheet needs X {x0:.0f}..{x1:.0f}, Y {y0:.0f}..{y1:.0f}; the machine has X 0..{x_max:.0f}, Y 0..{y_max:.0f}")
    S.tuning = {"setting": setting}
    (JOBS / "tuning.json").write_text(json.dumps({"setting": setting, "backend": S.backend}))
    S.stop_requested = False
    S.thread = threading.Thread(target=_write_job, args=(program, f"tuning {setting}"), daemon=True)
    S.thread.start()
    return {"started": True, "setting": setting, "rows": [v[setting] for v in sheet.variants], "expected_minutes": round(program.seconds / 60, 1)}


@tool()
def read_tuning_sheet(photo_path: str, apply: bool = False) -> dict:
    """Reads a photo of the last tuning sheet (any camera, whole sheet in view, straight on), scores each row and
    names the best: the lightest row whose line is whole. apply=True keeps that value: in the pen profile on the
    rebuilt machine, in config/old_plotter.json on the old plotter."""
    record_path = JOBS / "tuning.json"
    if not record_path.exists():
        raise ValueError("no tuning sheet has been written: call write_tuning_sheet first")
    record = json.loads(record_path.read_text())
    setting = record["setting"]
    low, high = tuning.LADDERS["klipper" if record["backend"] == "klipper" else "old"][setting]
    sheet = tuning.Sheet(tuning.ladder(setting, low, high))
    results, best, match = tuning.read_photo(sheet, photo_path, JOBS / "tuning", job.scan_variant, tip_mm=Profile.load(_profile_path()).tip_mm)
    if best is None:
        raise ValueError("the tuning sheet was not found on this photo: whole sheet in view, straight on, in good light?")
    value = sheet.variants[best][setting]
    whole = results[best].missing < 0.05 and results[best].late_starts < 0.1
    applied = False
    if apply:
        if record["backend"] == "klipper":
            profile = Profile.load(_profile_path())
            profile.change(f"tuning sheet, row {best + 1}", **{setting: clamp(setting, value)})
            profile.save(_profile_path())
        else:
            path = ROOT / "config" / "old_plotter.json"
            saved = json.loads(path.read_text()) if path.exists() else {}
            saved[setting] = value
            path.write_text(json.dumps(saved, indent=2))
        applied = True
    return {"setting": setting, "best_row": best + 1, "best_value": value, "whole": whole, "match": round(match, 2), "applied": applied,
            "note": "" if whole else "no row was whole: the pen may be dry or set too high; this is only the least bad",
            "rows": [{"row": r.row, setting: r.setting[setting], "line_missing": round(r.missing, 3),
                      "late_starts": round(r.late_starts, 2), "line_width_mm": round(r.width_mm, 2)} for r in results]}


@tool()
def find_paper(x: float, y: float) -> dict:
    """Rebuilt machine only. MOVES: touches the paper at X,Y with the pen and sets the writing height to it."""
    _busy()
    machine = _need_klipper()
    machine.gcode(f"FIND_PAPER X={x:.1f} Y={y:.1f}")
    return {"paper_z": machine.paper_z()}


@tool()
def turn_page(back: bool = False) -> dict:
    """Rebuilt machine only. MOVES: turns one page with the suction cup (back=True brings one back), then photographs
    the spread. Look at the photo with take_photo to confirm exactly one page turned."""
    _busy()
    machine = _need_klipper()
    program = pageturn.turn(_notebook(), _machine(), forward=not back)
    machine.run_file("turn.gcode", program.text(), limit_s=120)
    return {"turned": "back" if back else "forward"}


@tool()
def calibrate_camera(step: str) -> dict:
    """Rebuilt machine only. step 'dots': MOVES, INK, plots the calibration dots on a sheet taped flat to the bed.
    step 'photo': parks, photographs the dots and saves the camera's map; reports the fit error in mm (under 0.3 is good)."""
    _busy()
    machine = _need_klipper()
    profile = Profile.load(_profile_path())
    if step == "dots":
        dots = registration.calibration_dots()
        program = gcode.calibration_page(dots, _machine(), profile, key=registration.key_dot())
        machine.run_file("dots.gcode", program.text(), limit_s=900)
        return {"plotted": len(dots) + 1}
    if step == "photo":
        machine.gcode("PARK_FOR_PHOTO")
        photo = cv2.imread(str(machine.snapshot(JOBS / "calibration.jpg")))
        camera, error = registration.calibrate(photo)
        camera.save(ROOT / "config" / "camera.json")
        return {"fit_error_mm": round(error, 3), "saved": "config/camera.json"}
    raise ValueError("step must be 'dots' or 'photo'")


def main() -> None:
    _load_connection()
    server.run("stdio")


if __name__ == "__main__":
    main()
