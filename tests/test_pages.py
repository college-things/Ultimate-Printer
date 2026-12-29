"""A text over many pages: what makes the machine go on, and what must not. Nothing is plugged in."""
import json
import threading
import time

import cv2
import numpy as np
import pytest

from test_engine import desk, do  # noqa: F401
from test_station import PAGE, Eye, board, moves  # noqa: F401
from writemachine import pages, station

CORNERS = [[20, 12], [187, 12], [187, 215], [20, 215]]
NEW = {"sees": "page", "corners": CORNERS, "written": 0.0, "turned": 0.2, "same_as_before": False}
SAME = {**NEW, "same_as_before": True, "written": 0.9}
HAND = {"sees": "hand", "corners": None}


@pytest.fixture
def table(desk, board, monkeypatch):  # noqa: F811
    """`table.lies` is what the camera makes of the bed; the text is three pages long."""
    left = ["b" * 90 + "c" * 90, "c" * 90, ""]
    desk.lies, desk.asked = SAME, []

    def inkplot(*ask):
        if ask[0] == "plan":
            desk.asked.append((desk.folder / "text.txt").read_text())
            desk.folder.joinpath("rest.txt").write_text(left[len(desk.asked) - 1])
        (desk.folder / "page.json").write_text('{"height_mm": 5}')
        (desk.folder / "job.gcode").write_text(PAGE)
        (desk.folder / "report.json").write_text('{"minutes": 2}')

    def glance(path):
        cv2.imwrite(str(path), desk.photo)
        return desk.photo.copy()

    monkeypatch.setattr(station, "_inkplot", inkplot)
    monkeypatch.setattr(station, "glance", glance)
    monkeypatch.setattr(pages, "look", lambda photo, before: dict(desk.lies) if before is not None or desk.lies["sees"] != "page" else NEW)
    monkeypatch.setattr(pages, "COUNTDOWN_S", 1)
    monkeypatch.setattr(pages, "LOOK_AGAIN_S", 0.1)
    do(desk, action="home", clear=True)
    do(desk, action="plan", text="a" * 90 + left[0])
    return desk


def start(e, **ask):
    e.do({"action": "write", **ask})


def until(e, *stages, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        state = e.state()
        if state["stage"] in stages:
            return state
        time.sleep(0.02)
    raise AssertionError(f"still {e.state()['stage']}, not {stages}")


def writes(board):  # noqa: F811
    return board.sent.count("G1 X60.00 Y50.00 F1800")


def test_three_pages_are_written_one_after_the_other(table, board):  # noqa: F811
    start(table, all=True)
    state = until(table, "swap")
    assert state["pages"]["now"] == 1 and state["pages"]["total"] == 3 and state["pages"]["rest_characters"] == 180
    for number in (2, 3):
        until(table, "swap")
        table.lies = NEW
        until(table, "write")
        table.lies = SAME
        assert table.state()["pages"]["now"] == number
    state = until(table, "finished")
    assert table.asked == ["a" * 90 + "b" * 90 + "c" * 90, "b" * 90 + "c" * 90, "c" * 90]
    assert writes(board) == 3 and state["error"] == "" and state["pages"]["written"] == 3
    assert (table.folder / "written-3.jpg").exists()


@pytest.mark.parametrize("lies", [SAME, HAND, {"sees": "empty"}, {"sees": "dark"}, {"sees": "unsure"},
                                  {**NEW, "turned": 7.0}, {**NEW, "written": 1.0}])
def test_nothing_moves_until_a_new_page_lies_there(table, board, lies):  # noqa: F811
    table.lies = lies
    start(table, all=True)
    until(table, "swap")
    sent = len(moves(board))
    time.sleep(0.9)                                                     # several looks
    state = table.state()
    assert state["stage"] == "swap" and state["swap"]["steady"] == 0 and len(moves(board)) == sent
    table.do({"action": "stop"})
    assert until(table, "homed", "page")["pages"]["written"] == 1 and len(moves(board)) == sent


def test_a_page_that_is_still_being_moved_is_not_ready(table, board, monkeypatch):  # noqa: F811
    start(table, all=True)
    until(table, "swap")
    step = iter(range(10 ** 6))
    monkeypatch.setattr(pages, "look", lambda photo, before: {**NEW, "corners": (np.array(CORNERS) + 2 * next(step)).tolist()})
    time.sleep(1)
    assert table.state()["stage"] == "swap" and table.state()["swap"]["steady"] <= 1
    table.do({"action": "stop"})
    until(table, "homed", "page")


def test_a_person_is_believed_about_the_page_but_not_about_a_hand(table, board):  # noqa: F811
    table.lies = {"sees": "unsure"}
    start(table, all=True)
    until(table, "swap")
    table.lies = HAND
    time.sleep(1)
    table.do({"action": "continue"})
    time.sleep(0.6)
    assert table.state()["stage"] == "swap" and writes(board) == 1
    table.lies = {"sees": "unsure"}
    until(table, "write")
    table.do({"action": "stop"})
    until(table, "homed", "page")


def test_a_hand_calls_the_countdown_off(table, board, monkeypatch):  # noqa: F811
    monkeypatch.setattr(pages, "COUNTDOWN_S", 5)
    start(table, all=True)
    until(table, "swap")
    table.lies = NEW
    until(table, "starting")
    sent = len(moves(board))
    table.lies = HAND
    until(table, "swap")
    assert len(moves(board)) == sent and writes(board) == 1
    table.do({"action": "stop"})
    until(table, "homed", "page")


def test_the_phones_stop_counts_while_nothing_moves(table, board, monkeypatch):  # noqa: F811
    start(table, all=True)
    until(table, "swap")
    monkeypatch.setattr(Eye, "taps", 1)
    until(table, "homed", "page")
    assert writes(board) == 1


def test_enough_pages_keeps_the_rest_of_the_text(table):
    start(table, all=True)
    until(table, "swap")
    table.do({"action": "finish"})
    assert until(table, "finished")["pages"]["rest_text"] == "b" * 90 + "c" * 90


def test_a_refused_page_is_named_and_waited_away(table, board, monkeypatch):  # noqa: F811
    start(table, all=True)
    until(table, "swap")
    good = station._inkplot

    def full(*ask):
        raise ValueError("This page has no free rows left.")

    monkeypatch.setattr(station, "_inkplot", full)
    table.lies = NEW
    for _ in range(300):
        if table.state()["swap"]["hint"]:
            break
        time.sleep(0.02)
    time.sleep(1)
    state = table.state()                                               # it is not tried over and over
    assert state["stage"] == "swap" and "no free rows" in state["swap"]["hint"] and writes(board) == 1
    monkeypatch.setattr(station, "_inkplot", good)
    table.lies = HAND
    time.sleep(0.5)
    table.lies = NEW
    until(table, "write", "starting")
    table.do({"action": "stop"})
    until(table, "homed", "page")


def test_one_page_alone_ends_as_before(table, board):  # noqa: F811
    start(table)
    state = until(table, "page", "homed")
    assert writes(board) == 1 and state["pages"]["rest_text"] == "b" * 90 + "c" * 90   # for the next time


def test_a_stop_on_the_board_during_the_countdown_is_not_overruled(table, board, monkeypatch):  # noqa: F811
    monkeypatch.setattr(pages, "COUNTDOWN_S", 5)
    board.version, stops, answer = "2.0.0", [0], board.write

    def write(data):
        if data == b"M71\n":
            board.queue.append(f"button:0 stop:{stops[0]}\n".encode())
        answer(data)

    board.write = write
    start(table, all=True)
    until(table, "swap")
    table.lies = NEW
    until(table, "starting")
    sent, released = len(moves(board)), board.sent.count("M108")
    stops[0] = 1
    until(table, "homed", "page")
    assert len(moves(board)) == sent and board.sent.count("M108") == released
    do(table, action="park")                                            # a person starts something new
    assert board.sent.count("M108") == released + 1


def test_the_board_with_a_display_is_told_and_heard(table, board):  # noqa: F811
    board.version, board.clicks = "2.0.0", 0
    answer = board.write

    def write(data):
        if data == b"M71\n":
            board.queue.append(f"button:{board.clicks} stop:0\n".encode())
        answer(data)

    board.write = write
    start(table, all=True)
    until(table, "swap")
    assert any(l.startswith("M73 P0 R2 C1 D3") for l in board.sent) and "M70 S1" in board.sent
    table.lies = {"sees": "unsure"}
    time.sleep(1)
    board.clicks = 1
    until(table, "write")
    assert "M70 S2" in board.sent
    table.do({"action": "stop"})
    until(table, "homed", "page")


def test_the_sheets_of_a_paper_follow_one_another(table, board, monkeypatch):
    """A paper from the page editor has no text that goes on: its next sheet is planned, and nothing after the last."""
    sheets = []

    def document(path, folder, sheet, **more):
        sheets.append((sheet, more.get("felt")))
        assert sheet == 2 or more["after"] == {"minutes": 1, "words_through": 2}
        return {"minutes": 1, "words_through": sheet}

    monkeypatch.setattr(station, "prepare_document", document)
    monkeypatch.setattr(pages.feel, "feel", lambda folder, told: told(0, 9, 0, 7))
    do(table, action="plan", document={"items": [1]}, sheet=2, sheets=3, felt=True)
    assert table.state()["report"] and sheets == [(2, True)]
    table.lies = NEW
    start(table, all=True)
    for _ in range(300):
        time.sleep(0.05)
        if not table.doing:
            break
    assert table.stage() == "finished" and table.error == ""
    assert sheets == [(2, True), (3, True)] and table.pages.written == 2 and table.pages.state()["feeling"] is None


def test_what_the_pen_skipped_is_gone_over_and_told(table, monkeypatch):  # noqa: F811
    asked = []

    def go_over(folder, photo, told, stopped):
        asked.append(folder)
        told(3)
        return {"found": 3, "left": 1, "empty": False, "state": "done"}

    monkeypatch.setattr(pages.again, "go_over", go_over)
    (table.folder / "strokes.json").write_text('{"words": []}')
    start(table)
    until(table, "homed", "planned", "page")
    assert asked == [table.folder] and "1 places" in table.state()["said"]


def test_a_page_stays_written_if_going_over_it_fails(table, monkeypatch):  # noqa: F811
    def go_over(*rest):
        raise RuntimeError("no light")

    monkeypatch.setattr(pages.again, "go_over", go_over)
    (table.folder / "strokes.json").write_text('{"words": []}')
    start(table)
    until(table, "homed", "planned", "page")
    state = table.state()
    assert "no light" in state["said"] and not state["error"] and state["pages"]["written"] == 1
