"""wm: the Write Machine command line."""
from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

import cv2
import numpy as np

from . import gcode, job, pageturn, registration, verify
from .driver import DryRun, Moonraker
from .plan import PagePlan
from .profile import Profile


def _load_dataclass(cls, path: str | None):
    if not path or not Path(path).exists():
        return cls()
    return cls(**json.loads(Path(path).read_text()))


def _pair(text: str) -> tuple[float, float]:
    a, b = text.split(",")
    return float(a), float(b)


def cmd_prepare(args) -> int:
    profile = Profile.load(args.profile)
    if args.tries > 1:
        kept, unread = job.best_layout(args.text, args.out, profile, args.tries, seed=args.seed, pages=args.pages, hand=args.hand,
                                       size=args.size, check_words=not args.no_check)
        print(f"kept seed {kept} of {args.tries} tried: {len(unread)} word(s) do not read once retraced" + (f" ({', '.join(unread[:8])})" if unread else ""))
        plans = job.plan_files(args.out)
    else:
        plans = job.layout(args.text, args.out, pages=args.pages, hand=args.hand, seed=args.seed, size=args.size, check_words=not args.no_check)
    total = 0.0
    for plan_path in plans:
        _, _, _, report = job.trace(plan_path, profile, args.out)
        total += report.seconds
        weak = f", check: {', '.join(report.weak_words[:6])}" if report.weak_words else ""
        if args.read_back:
            unread = job.unread_after_tracing(plan_path, profile, args.out)
            weak += f"; do not read once retraced: {', '.join(unread)}" if unread else "; every word reads once retraced"
        print(f"page {report.page}: {report.strokes} strokes, {report.ink_mm / 1000:.2f} m of ink, {report.seconds / 60:.1f} min, "
              f"retraced {report.recall:.0%}{weak}")
    print(f"{len(plans)} pages, {total / 60:.1f} min of writing; previews in {args.out}")
    return 0


def cmd_gcode(args) -> int:
    profile = Profile.load(args.profile)
    machine = _load_dataclass(gcode.Machine, args.machine)
    plan, _, motion, _ = job.trace(args.plan, profile)
    if args.mesh:
        placer = registration.Placement(plan, registration.Mesh.load(args.mesh), registration.Camera.load(args.camera),
                                        surface_mm=args.surface, offset=(profile.offset_x, profile.offset_y))
    else:
        placer = registration.FixedPlacement(origin=_pair(args.origin), angle_degrees=args.angle)
    program = gcode.write_page(motion, placer, profile, machine, title=Path(args.plan).stem)
    Path(args.out).write_text(program.text())
    x0, y0, x1, y1 = program.bounds
    print(f"{args.out}: {len(program.lines)} lines, {program.seconds / 60:.1f} min, X {x0:.1f}..{x1:.1f}, Y {y0:.1f}..{y1:.1f}")
    return 0


def cmd_dots(args) -> int:
    profile = Profile.load(args.profile)
    machine = _load_dataclass(gcode.Machine, args.machine)
    dots = registration.calibration_dots(args.columns, args.rows, args.spacing, _pair(args.origin))
    key = registration.key_dot(args.spacing, _pair(args.origin))
    Path(args.out).write_text(gcode.calibration_page(dots, machine, profile, key=key).text())
    print(f"{args.out}: {len(dots)} dots. Plot on a sheet taped flat to the bed, photograph, then run `wm calibrate`.")
    return 0


def cmd_calibrate(args) -> int:
    photo = cv2.imread(args.photo)
    if photo is None:
        print(f"cannot read {args.photo}", file=sys.stderr)
        return 1
    camera, error = registration.calibrate(photo, args.columns, args.rows, args.spacing, _pair(args.origin),
                                           height_mm=args.height, centre=_pair(args.centre), bed_y_at_photo=args.bed_y)
    camera.save(args.out)
    print(f"{args.out}: fit error {error:.2f} mm" + ("" if error < 0.3 else "  (over 0.3 mm: check focus, flatness and that every dot is whole)"))
    return 0


def cmd_check(args) -> int:
    profile = Profile.load(args.profile)
    plan = PagePlan.load(args.plan)
    _, page_strokes, _, _ = job.trace(args.plan, profile)
    if args.photo:
        # Any photo of the page will do, a phone's included: Inkwell finds the grid on it and lays the ink flat.
        seen, how = job.scan_and_frame(args.photo, plan, Path(args.plan).parent / "check")
    elif args.mesh and args.seen:
        mesh = registration.Mesh.load(args.mesh)
        seen = np.asarray(cv2.imread(args.seen, cv2.IMREAD_GRAYSCALE), dtype=np.float32) / 255.0
        seen, how = verify.frame(seen, plan, mesh.u_range[0], mesh.v_range[0])
    else:
        print("give --photo, or both --seen and --mesh", file=sys.stderr)
        return 1
    if how == "not found":
        print("the planned writing was not found on this photo: is it the right page, whole and straight on?", file=sys.stderr)
        return 1
    geometry_report = verify.geometry(plan, seen)
    ink_report = verify.ink(plan, page_strokes, seen, shift_mm=(geometry_report.dx, geometry_report.dy))
    # With no camera map given, the page is taken to lie square on the bed with its y running against the bed's.
    changes = verify.advise(profile, geometry_report, ink_report, machine_error=(geometry_report.dx, -geometry_report.dy))
    print(json.dumps({"geometry": asdict(geometry_report), "ink": asdict(ink_report), "changes": changes}, indent=2, ensure_ascii=False))
    if args.apply and changes:
        profile.change(f"check of {Path(args.plan).stem}", **changes)
        profile.save(args.profile)
        print(f"profile {args.profile} updated")
    return 0


def cmd_ports(args) -> int:
    from . import legacy
    ports = legacy.find_ports()
    print("\n".join(ports) if ports else "no serial ports found: is the plotter plugged in and switched on?")
    return 0


def cmd_plot(args) -> int:
    """Writes one prepared page on the old plotter, through its own firmware."""
    from . import legacy
    profile = Profile.load(args.profile)
    plotter = legacy.OldPlotter(pen_up_z=args.pen_up, pen_down_z=args.pen_down, draw_feed=args.feed)
    _, page_strokes, _, report = job.trace(args.plan, profile)
    placer = registration.FixedPlacement(origin=_pair(args.origin), angle_degrees=args.angle, flip_y=not args.y_down)
    program = legacy.write_page(page_strokes, placer, plotter, profile, title=Path(args.plan).stem)
    x0, y0, x1, y1 = program.bounds
    print(f"{report.strokes} strokes, {program.ink_mm / 1000:.2f} m of ink, about {program.seconds / 60:.0f} min")
    print(f"it will write inside X {x0:.1f}..{x1:.1f}, Y {y0:.1f}..{y1:.1f} mm; top left of the text at X {x0:.1f}, Y {y1:.1f}")
    if args.out:
        Path(args.out).write_text(program.text())
        print(f"program saved to {args.out}")
    if not args.port:
        print("no --port given: nothing was sent. `wm ports` lists the ports.")
        return 0

    def ask(question: str) -> bool:
        return args.yes or input(question + " [yes/no] ").strip().lower() in ("y", "yes")

    print(f"pen up at Z {plotter.pen_up_z}, pen down at Z {plotter.pen_down_z}. The plotter will home first.")
    if not ask("Paper taped down, pen fitted, nothing in the way?"):
        return 1
    from . import daemon, station
    station.connect(args.port)
    link = daemon.DaemonLink(plotter.up)
    for line in legacy.HOME:
        link.send(line)
    link.stream(legacy.outline(program.bounds, plotter))
    if not ask("The pen just ran round the edge of the text with the pen up. Is that where it should write?"):
        return 1
    started = time.time()
    try:
        link.stream(program.lines, progress=lambda done, total: print(f"\r{done * 100 // total}%", end="", flush=True))
    except KeyboardInterrupt:
        print("\nstopped; pen lifted")
        return 1
    link.send(f"G0 X{plotter.x_max - 5:.0f} Y{plotter.y_max - 5:.0f} F{plotter.travel_feed:.0f}")      # out of the way, page towards you
    print(f"\ndone in {(time.time() - started) / 60:.1f} min. Photograph the page and run `wm check {args.plan} --photo <photo>`.")
    return 0


def cmd_wifi(args) -> int:
    """Remembers the ESP8266 that holds the plotter's line (firmware/wifi/README.md)."""
    import getpass
    from . import wireless
    try:
        wireless.save(args.host, getpass.getpass("The key the ESP8266 said over USB: ").strip())
        known = wireless.configured()
        state = wireless.WirelessPlotter(known["host"], known["key"]).handle({"do": "status"})
    except (ValueError, RuntimeError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    print(f"found, signal {state.get('signal')} dBm. Unplug the plotter's USB cable and run `wm connect --port wifi`.")
    return 0


def cmd_turner(args) -> int:
    """Shows or changes the page turner's numbers, or MOVES it for one leaf."""
    from . import daemon, legacy, station
    try:
        if args.turn:
            station.turn_page(args.turn)
            return 0
        numbers = {}
        for pair in args.set:
            name, _, value = pair.partition("=")
            numbers[name] = {"yes": True, "no": False}.get(value) if name == "ready" else float(value)
        print(json.dumps(daemon.ask({"do": "turner", **({"set": numbers} if numbers else {})})["setup"], indent=2))
        return 0
    except (legacy.PlotterError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1


def cmd_station(args) -> int:
    """The plotter on the desk with the phone above it: see station.py."""
    from . import daemon, legacy, station
    from .phone import PhoneError
    try:
        if args.command not in ("connect", "stop"):
            station.release()                             # whoever types a command has seen that the board was stopped
        if args.command == "connect":
            print(station.connect(args.port))
        elif args.command == "home":
            if args.still_at is not None:
                station.resume(args.still_at)
                print("homed, Z taken as it was")
                return 0
            if not (args.yes or input("Is the plate free from X 205 on? Z goes down there. [yes/no] ").strip().lower() in ("y", "yes")):
                return 1
            station.home(args.pen_out)
            print("homed")
        elif args.command == "set-pen":
            print(f"Z {station.set_pen(args.paper, *_pair(args.at))}: drop the pencil in until it stands on the paper, tighten it. Then: wm park")
        elif args.command == "park":
            station.park()
        elif args.command == "calibrate-bed":
            print(json.dumps(station.calibrate()))
        elif args.command == "page":
            print(json.dumps(station.find_page(Path(args.out)), indent=2))
        elif args.command == "test-pen":
            result = station.test_strokes(Path(args.out), args.paper, *_pair(args.at))
            print(json.dumps(result))
            if args.learn:
                print(station.learn_pen(result, args.paper))
        elif args.command == "test-lifts":
            print(json.dumps(station.test_lifts(args.speed)))
        elif args.command == "copy":
            report = station.copy(Path(args.original), Path(args.out), args.part, args.at, args.seed, args.height,
                                  Path(args.photo) if args.photo else None, _touches(args.touch))
            print(json.dumps(report, indent=2, ensure_ascii=False))
            print(f"Look at {Path(args.out) / 'preview.jpg'}, then: wm go {Path(args.out) / 'job.gcode'}")
        elif args.command == "draw":
            from . import drawing
            print(json.dumps(drawing.prepare(Path(args.picture), Path(args.out), args.width, _pair(args.at), args.seed,
                                             Path(args.photo) if args.photo else None, _touches(args.touch))))
            print(f"Look at {Path(args.out) / 'preview.jpg'}, then: wm go {Path(args.out) / 'job.gcode'}")
        elif args.command == "note":
            photo = Path(args.photo) if args.photo else None
            report = station.prepare(Path(args.text), Path(args.out), args.hand, args.size, args.rows, args.seed, args.height, photo, args.width, args.lines,
                                     _touches(args.touch))
            print(json.dumps(report, indent=2, ensure_ascii=False))
            print(f"Look at {Path(args.out) / 'preview.jpg'}, then: wm go {Path(args.out) / 'job.gcode'}")
        elif args.command == "go":
            state = station.write(Path(args.gcode), lambda job: print(f"\r{job.get('percent', 0)}%", end="", flush=True))
            print(f"\n{state['state']} {state.get('error', '')}")
            if state["state"] != "done":
                return 1
            station.photograph(Path(args.gcode).with_suffix(".written.jpg"))
        elif args.command == "stop":
            print(json.dumps(daemon.ask({"do": "stop"})))
    except (legacy.PlotterError, PhoneError, ValueError, RuntimeError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


def cmd_turn(args) -> int:
    machine = _load_dataclass(gcode.Machine, args.machine)
    notebook = _load_dataclass(pageturn.Notebook, args.notebook)
    Path(args.out).write_text(pageturn.turn(notebook, machine, forward=not args.back).text())
    print(args.out)
    return 0


def cmd_undo(args) -> int:
    profile = Profile.load(args.profile)
    record = profile.undo()
    if record is None:
        print("nothing to undo")
        return 0
    profile.save(args.profile)
    print(f"undone: {record['reason']} ({', '.join(record['before'])})")
    return 0


def _touches(texts: list[str] | None) -> list[tuple[float, ...]]:
    touches = [tuple(float(v) for v in text.split(",")) for text in texts or []]
    if any(len(t) != 3 for t in touches):
        raise ValueError("--touch wants x,y,mm")
    return touches


def cmd_write(args) -> int:
    profile = Profile.load(args.profile)
    out = Path(args.out)
    plans = job.plan_files(out)
    if not plans:
        print(f"no prepared pages in {out}: run `wm prepare` first", file=sys.stderr)
        return 1
    driver = DryRun(out / "dry", args.photos or []) if args.dry else Moonraker(args.host)
    session = job.Session(driver=driver, camera=registration.Camera.load(args.camera), profile=profile, profile_path=Path(args.profile),
                          machine=_load_dataclass(gcode.Machine, args.machine), notebook=_load_dataclass(pageturn.Notebook, args.notebook),
                          work=out / "run", start_side=args.start, learn=not args.no_learn)
    session.work.mkdir(parents=True, exist_ok=True)
    session.run(plans, job.layout_meshes(out, len(plans)))
    print(f"{len(plans)} pages written; log in {session.work / 'session.json'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="wm", description="Write Inkwell pages with a real pen.")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p, machine=False, notebook=False):
        p.add_argument("--profile", default="profiles/default.json", help="pen and paper profile")
        if machine:
            p.add_argument("--machine", default="config/machine.json")
        if notebook:
            p.add_argument("--notebook", default="config/notebook.json")

    p = sub.add_parser("prepare", help="lay text out with Inkwell and trace the pen strokes; needs no machine")
    p.add_argument("--text", required=True); p.add_argument("--out", default="out/job")
    p.add_argument("--pages", default="grid-a,grid-e", help="Inkwell gallery pages, or paths to scanned meshes without extension")
    p.add_argument("--hand", default="handwriting"); p.add_argument("--seed", type=int, default=1)
    p.add_argument("--tries", type=int, default=1, help="lay out this many times with different word samples and keep the most readable")
    p.add_argument("--read-back", action="store_true", help="read every word again from the pen's redrawing and list those that fail")
    p.add_argument("--size", type=float, default=1.0); p.add_argument("--no-check", action="store_true", help="skip Inkwell's read-back of assembled words")
    common(p); p.set_defaults(run=cmd_prepare)

    p = sub.add_parser("gcode", help="G-code for one prepared page")
    p.add_argument("plan"); p.add_argument("--out", required=True)
    p.add_argument("--origin", default="40,235", help="machine X,Y of the plan's top left, when no camera is used")
    p.add_argument("--angle", type=float, default=0.0)
    p.add_argument("--mesh", help="mesh of the real page from `inkplan scan`"); p.add_argument("--camera", default="config/camera.json")
    p.add_argument("--surface", type=float, default=0.0, help="paper height above the bed plate, mm")
    common(p, machine=True); p.set_defaults(run=cmd_gcode)

    for name, run in (("dots", cmd_dots), ("calibrate", cmd_calibrate)):
        p = sub.add_parser(name, help="plot calibration dots" if name == "dots" else "camera calibration from a photo of the dots")
        p.add_argument("--columns", type=int, default=9); p.add_argument("--rows", type=int, default=6)
        p.add_argument("--spacing", type=float, default=30.0); p.add_argument("--origin", default="30,25")
        if name == "dots":
            p.add_argument("--out", default="out/dots.gcode"); common(p, machine=True)
        else:
            p.add_argument("photo"); p.add_argument("--out", default="config/camera.json")
            p.add_argument("--height", type=float, default=380.0, help="lens height above the bed plate, mm")
            p.add_argument("--centre", default="204,135", help="machine X,Y of the plate point straight under the lens")
            p.add_argument("--bed-y", type=float, default=0.0, help="Y position when photos are taken (0: bed fully back, under the camera)")
        p.set_defaults(run=run)

    p = sub.add_parser("check", help="compare a photographed page with its plan and advise changes")
    p.add_argument("plan"); p.add_argument("--photo", help="a photo of the written page, from any camera")
    p.add_argument("--seen", help="flat ink from `inkplan scan`, if the scan was already done")
    p.add_argument("--mesh"); p.add_argument("--apply", action="store_true")
    common(p); p.set_defaults(run=cmd_check)

    p = sub.add_parser("ports", help="list serial ports"); p.set_defaults(run=cmd_ports)

    p = sub.add_parser("plot", help="write one prepared page on the old plotter as it stands (its own firmware, no camera)")
    p.add_argument("plan"); p.add_argument("--port", help="serial port; without it nothing is sent")
    p.add_argument("--origin", default="30,170", help="machine X,Y where the plan's top left corner goes")
    p.add_argument("--angle", type=float, default=0.0); p.add_argument("--out", help="also save the program here")
    p.add_argument("--pen-up", type=float, default=3.0); p.add_argument("--pen-down", type=float, default=0.5)
    p.add_argument("--feed", type=float, default=1800.0, help="writing speed, mm/min")
    p.add_argument("--y-down", action="store_true", help="use if the writing comes out mirrored top to bottom: the bed's Y runs down the page")
    p.add_argument("--yes", action="store_true", help="do not ask before moving")
    common(p); p.set_defaults(run=cmd_plot)

    p = sub.add_parser("connect", help="open the plotter's port and keep it open"); p.add_argument("--port", default="")
    p.set_defaults(run=cmd_station)
    p = sub.add_parser("wifi", help="remember the ESP8266 that joins the plotter to the Wi-Fi"); p.add_argument("--host", default="plotter.local")
    p.set_defaults(run=cmd_wifi)
    p = sub.add_parser("turner", help="the page turner's numbers: `wm turner touch=62 speed=0.4 ready=yes`, or --turn 1 to MOVE it once")
    p.add_argument("set", nargs="*", metavar="NAME=VALUE"); p.add_argument("--turn", type=int, choices=(1, 2, 3), help="how hard: 1 is the lightest"); p.set_defaults(run=cmd_turner)
    p = sub.add_parser("home", help="MOVES: home the axes, Z beside the notebook"); p.add_argument("--yes", action="store_true"); p.add_argument("--pen-out", action="store_true", help="nothing is in the holder")
    p.add_argument("--still-at", type=float, metavar="Z", help="the motors slept with a long pen in, and nothing moved the head up or down since: home X and Y only (parked, it is 25)")
    p.set_defaults(run=cmd_station)
    p = sub.add_parser("set-pen", help="MOVES: stand over the paper at the height of touch, to fit the pencil")
    p.add_argument("--paper", type=float, required=True, help="height of the page above the plate in mm")
    p.add_argument("--at", default="100,100"); p.set_defaults(run=cmd_station)
    p = sub.add_parser("park", help="MOVES: pen up, head and bed out of the camera's way"); p.set_defaults(run=cmd_station)
    p = sub.add_parser("calibrate-bed", help="MOVES: camera map from a photo of the empty plate"); p.set_defaults(run=cmd_station)
    p = sub.add_parser("page", help="MOVES: find the page on the bed, its height and free rows")
    p.add_argument("--out", default="out/page"); p.set_defaults(run=cmd_station)
    p = sub.add_parser("test-pen", help="MOVES, PEN DOWN: a few marks that show where the tip is and when it touches")
    p.add_argument("--paper", type=float, required=True); p.add_argument("--at", required=True, help="free place on the bed, mm")
    p.add_argument("--out", default="out/pen"); p.add_argument("--learn", action="store_true", help="keep what was found")
    p.set_defaults(run=cmd_station)
    p = sub.add_parser("test-lifts", help="MOVES: tries a faster lift beside the notebook and keeps it if no step was lost")
    p.add_argument("--speed", type=float, default=10, help="mm/s, 5 to 15"); p.set_defaults(run=cmd_station)

    def paper(p) -> None:
        p.add_argument("--touch", action="append", help="x,y,mm: where the paper was touched and how high it is; two or more tell its slope")
        p.add_argument("--photo", default="", help="an upright photo to use in place of the phone"); p.set_defaults(run=cmd_station)

    p = sub.add_parser("note", help="MOVES: text file to a ready program for the page that lies on the bed, with a preview")
    p.add_argument("text"); p.add_argument("--out", default="out/note"); p.add_argument("--hand", default="")
    p.add_argument("--size", type=float, default=1.0); p.add_argument("--rows", default="", help="such as 4-20")
    p.add_argument("--seed", type=int, default=1); p.add_argument("--height", type=float, default=None, help="measured height of the page, mm")
    p.add_argument("--width", type=float, default=1.0, help="letters this much narrower or wider, 0.6 to 1.4")
    p.add_argument("--lines", type=float, default=1.0, help="0.5 writes on every row of squares in place of every second")
    paper(p)
    p = sub.add_parser("draw", help="MOVES: a photo of a landscape to a pen drawing, hatched closer where it is darker")
    p.add_argument("picture"); p.add_argument("--out", default="out/drawing"); p.add_argument("--seed", type=int, default=1)
    p.add_argument("--width", type=float, default=118, help="mm"); p.add_argument("--at", default="6,12", help="mm from the page's upper left corner")
    paper(p)
    p = sub.add_parser("copy", help="MOVES: a photo of a written squared page to a program that writes it again, square for square")
    p.add_argument("original"); p.add_argument("--out", default="out/copy"); p.add_argument("--seed", type=int, default=1)
    p.add_argument("--part", default="", help="left,top,right,bottom of the piece to copy, in squares")
    p.add_argument("--at", default="", help="column,row of the page on the bed that its corner comes to")
    p.add_argument("--height", type=float, default=None, help="measured height of the page, mm")
    paper(p)
    p = sub.add_parser("go", help="MOVES, PEN DOWN: write one prepared page"); p.add_argument("gcode"); p.set_defaults(run=cmd_station)
    p = sub.add_parser("stop", help="stop writing and lift the pen"); p.set_defaults(run=cmd_station)
    p = sub.add_parser("turn", help="G-code for one page turn")
    p.add_argument("--out", default="out/turn.gcode"); p.add_argument("--back", action="store_true")
    common(p, machine=True, notebook=True); p.set_defaults(run=cmd_turn)

    p = sub.add_parser("undo", help="take back the last change a check made to the profile")
    common(p); p.set_defaults(run=cmd_undo)

    p = sub.add_parser("write", help="write prepared pages on the machine")
    p.add_argument("--out", default="out/job"); p.add_argument("--host", default="http://writemachine.local")
    p.add_argument("--camera", default="config/camera.json"); p.add_argument("--start", choices=["left", "right"], default="right")
    p.add_argument("--dry", action="store_true", help="no machine: save programs, take photos from --photos")
    p.add_argument("--photos", nargs="*"); p.add_argument("--no-learn", action="store_true")
    common(p, machine=True, notebook=True); p.set_defaults(run=cmd_write)

    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
