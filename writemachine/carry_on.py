"""A page cut off by a power cut, a lost cable or a Mac that died is written on from the stroke it was in.

The daemon keeps the program and how far it is on the disk while a page is written. Nothing starts by itself: the machine
must be homed again, and the page must lie where it lay.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

import cv2

from . import daemon, station
from .registration import Camera

BACK = 30                       # lines sent that the board may not have drawn yet: a few letters twice, but no gap
END = 3                         # the last lines of a page only park the head


def _file() -> Path:
    return daemon.SOCKET.with_name("unfinished.json")


def _put(path: Path, text: str) -> None:
    fresh = path.with_suffix(".new")
    with open(fresh, "w") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
    os.replace(fresh, path)


def whole(lines: list[str], later: list[str] | None) -> list[str]:
    """A page sent in parts, as if it were sent at once: only the last part ends with parking the head."""
    return lines[:-END] + later if later else lines


def keep(lines: list[str]) -> None:
    """At the start of a page. The photo it began with is kept too: the next page tried would replace it."""
    pen = station.Pen.load()
    began = _file().parent / "job" / "start.jpg"
    if began.exists():
        shutil.copy(began, _file().with_suffix(".jpg"))
    _put(_file().with_suffix(".at"), "0")
    _put(_file(), json.dumps({"lines": lines, "pen": [pen.dx, pen.dy, pen.z_offset]}))


def reached(index: int) -> None:
    try:
        _put(_file().with_suffix(".at"), str(index))
    except OSError:                                       # a full disk must not end the page
        pass


def forget() -> None:
    _file().unlink(missing_ok=True)


def waiting() -> int | None:
    """How many percent of a cut-off page are written, or None if there is none."""
    try:
        return 100 * int(_file().with_suffix(".at").read_text()) // len(json.loads(_file().read_text())["lines"])
    except (OSError, ValueError):
        return None


def rest(lines: list[str], index: int, shift=(0.0, 0.0, 0.0)) -> list[str]:
    """The program from the last move with a lifted pen before `index`, less BACK; `shift` is for a pen put in anew."""
    body = lines[:-END]
    start = next((i for i in range(min(index - BACK, len(body) - 1), -1, -1) if re.match(r"G0 X\S+ Y", body[i])), 0)
    speed = [l for l in body[:start] if l.startswith("M204")][-1:]
    moved = [re.sub(r"([XYZ])(-?[\d.]+)", lambda m: f"{m[1]}{float(m[2]) + shift['XYZ'.index(m[1])]:.3f}", l)
             if l.startswith(("G0", "G1")) else l for l in body[start:] if not l.startswith("M73")]
    return ["G90", *speed, *moved]


def carry_on(folder: Path, progress=None) -> dict:
    """MOVES, PEN DOWN. Writes what is left of the page that was cut off."""
    if waiting() is None:
        raise ValueError("no page was cut off")
    station._need_home()
    kept, index = json.loads(_file().read_text()), int(_file().with_suffix(".at").read_text())
    pen = station.Pen.load()
    dx, dy, z = kept["pen"]
    folder.mkdir(parents=True, exist_ok=True)
    program = folder / "rest.gcode"
    program.write_text("\n".join(rest(kept["lines"], index, (dx - pen.dx, dy - pen.dy, pen.z_offset - z))) + "\n")
    lines = station.check(program)
    before = cv2.imread(str(_file().with_suffix(".jpg")))
    if before is None or station.moved(before, station.photograph(folder / "again.jpg"), Camera.load(station.CAMERA)) > 0.5:
        raise ValueError("the notebook has moved since the page was begun: it can't be written on")
    shutil.copy(folder / "again.jpg", folder / "start.jpg")       # should this be cut off as well
    lines = station._with_progress(station._over_the_straps(lines), 0, 1, 1)
    lines += [f"G1 Z{station.PARK_Z:.2f} F600", f"G0 X{station.PARK_X:.1f} Y0 F6000", "M400"]
    return station._run(lines, f"G1 Z{station.PARK_Z:.2f} F600", progress, station.eye())
