"""A page that was cut off goes on from the stroke it was in. Nothing is plugged in."""
import time

import numpy as np

from test_engine import desk, do  # noqa: F401
from test_station import board  # noqa: F401
from writemachine import carry_on, daemon, station

STROKES = [l for i in range(40) for l in (f"G0 X{60 + i}.0 Y50.0 Z15.0 F6000", f"G0 X{60 + i}.0 Y50.0 Z8.0 F600", f"G1 X{60 + i}.5 Y51.0 Z8.0 F900")]
PAGE = ["G90", "M73 P0 R1 C1 D1", *STROKES, "G1 Z25.00 F600", "G0 X234.0 Y0 F6000", "M400"]


def test_goes_on_with_a_lifted_pen_a_little_before_the_cut():
    left = carry_on.rest(PAGE, 80)
    assert left[0] == "G90" and left[1].startswith("G0 X")
    assert STROKES[-1].split()[1][:4] in left[-1] and 40 + 30 <= len(left) <= 120
    assert carry_on.rest(PAGE, 80, (1, 0, -.5))[-1] == "G1 X100.500 Y51.000 Z7.500 F900"


def finished(e):
    for _ in range(200):
        if not e.doing:
            return e.state()
        time.sleep(0.05)
    raise AssertionError("still running")


def test_another_page_is_not_written_on(desk, board):  # noqa: F811
    board.version = "2.0.3"
    do(desk, action="home", clear=True)
    station.photograph(daemon.SOCKET.parent / "job" / "start.jpg")
    carry_on.keep(PAGE)
    desk.photo[:] = np.roll(desk.photo, 9, axis=1)
    station.photograph(daemon.SOCKET.parent / "job" / "start.jpg")          # a new page was tried in between
    do(desk, action="carry_on")
    assert "has moved" in finished(desk)["error"] and not any(line.startswith("G1 X") for line in board.sent)
    do(desk, action="forget")
    finished(desk)
    assert desk.state()["cut_off"] is None


def test_a_page_cut_off_is_offered_and_finished(desk, board):  # noqa: F811
    board.version = "2.0.3"
    do(desk, action="home", clear=True)
    station.photograph(daemon.SOCKET.parent / "job" / "start.jpg")
    assert desk.state()["cut_off"] is None
    carry_on.keep(PAGE)
    carry_on.reached(80)
    assert desk.state()["cut_off"] == 64
    board.sent.clear()
    do(desk, action="carry_on")
    state = finished(desk)
    assert state["error"] == "" and state["job"]["state"] == "done" and state["cut_off"] is None
    assert "G1 X99.500 Y51.000 Z8.000 F900" in board.sent and "G1 X60.500 Y51.000 Z8.000 F900" not in board.sent


def test_the_daemon_keeps_a_page_that_failed(board):  # noqa: F811
    board.refuse = ("G1 X80.5",)
    daemon.ask({"do": "run", "lines": PAGE, "pen_up": "G1 Z25 F600"})
    while daemon.ask({"do": "status"})["job"]["state"] == "writing":
        time.sleep(0.05)
    assert daemon.ask({"do": "status"})["job"]["state"] == "failed" and carry_on.waiting() is not None
