"""The engine between the window and the machine: what it refuses, what it reports. Nothing is plugged in."""
import json
import threading
import time
import urllib.error
import urllib.request

import cv2
import numpy as np
import pytest

from test_station import CAMERA, PAGE, board, moves, plate_photo  # noqa: F401
from writemachine import engine, feel, station
from writemachine.registration import apply_homography


@pytest.fixture
def desk(board, tmp_path, monkeypatch):  # noqa: F811
    page = np.array([[20, 12], [187, 12], [187, 215], [20, 215]], float)
    photo = plate_photo(page)
    monkeypatch.setattr(station, "CAMERA", tmp_path / "camera.json")
    CAMERA.save(tmp_path / "camera.json")

    def photograph(path):
        station.park()
        path.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(path), photo)
        return photo

    def inkplot(*ask):
        out = tmp_path / "job"
        (out / "page.json").write_text('{"height_mm": 5}')
        (out / "job.gcode").write_text(PAGE)
        (out / "report.json").write_text('{"strokes": 1}')

    monkeypatch.setattr(station, "photograph", photograph)
    monkeypatch.setattr(station, "_inkplot", inkplot)
    e = engine.Engine(tmp_path / "job")
    e.look()
    server = engine.serve(e, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    e.url, e.photo = f"http://127.0.0.1:{server.server_port}", photo
    yield e
    server.shutdown()
    server.server_close()


def shove(photo, pixels=9):
    """The notebook goes aside on the plate, which stays where it is."""
    page = apply_homography(np.linalg.inv(CAMERA.to_bed), np.array([[22, 14], [183, 14], [183, 213], [22, 213]], float))
    on_it = cv2.fillConvexPoly(np.zeros(photo.shape[:2], np.uint8), page.round().astype(np.int32), 1) > 0
    photo[on_it] = np.roll(photo, pixels, axis=1)[on_it]


def do(e, **ask):
    request = urllib.request.Request(e.url + "/do", json.dumps(ask).encode())
    urllib.request.urlopen(request, timeout=5).read()
    for _ in range(200):
        state = json.loads(urllib.request.urlopen(e.url + "/state", timeout=5).read())
        if state["stage"] != ask["action"]:
            return state
        time.sleep(0.05)
    raise AssertionError("still running")


def test_from_connected_to_written(desk, board):  # noqa: F811
    assert desk.stage() == "not_homed"
    assert do(desk, action="home", clear=True)["stage"] == "homed"
    assert do(desk, action="find")["page"] == {"height_mm": 5}
    assert do(desk, action="plan", text="hello")["stage"] == "planned"
    state = do(desk, action="write")
    assert state["error"] == "" and state["job"]["state"] == "done"
    assert "written" in state["pictures"] and state["stage"] == "page"
    assert "G1 X60.00 Y50.00 F1800" in board.sent


def test_the_window_is_told_what_the_pencil_needs(desk, board, monkeypatch):  # noqa: F811
    do(desk, action="home", clear=True)
    assert desk.state()["pencil"] == "none"
    assert do(desk, action="set_pen", paper=5)["pencil"] == "set"
    found = {"dx": 0.1, "dy": 0.2, "touch": None, "score": 1}
    monkeypatch.setattr(station, "test_strokes", lambda *a: dict(found))
    state = do(desk, action="test_pen", paper=5, x=75, y=170)
    assert "did not reach" in state["error"] and state["pencil"] == "set"
    found["touch"] = 0.25
    assert do(desk, action="test_pen", paper=5, x=75, y=170)["pencil"] == "learned"
    assert do(desk, action="set_pen", paper=5)["pencil"] == "set"        # taken out and put in again


def test_nothing_is_written_without_a_plan_or_twice(desk, board):  # noqa: F811
    do(desk, action="home", clear=True)
    with pytest.raises(urllib.error.HTTPError) as refused:
        do(desk, action="write")
    assert refused.value.code == 409 and "lay the text out" in refused.value.read().decode()


def test_home_needs_a_word_that_the_plate_is_free(desk, board):  # noqa: F811
    assert "free" in do(desk, action="home")["error"]
    assert moves(board) == []


def test_a_notebook_that_moved_is_not_written_on(desk, board):  # noqa: F811
    do(desk, action="home", clear=True)
    do(desk, action="plan", text="hello")
    shove(desk.photo)                                                   # 1.5 mm
    state = do(desk, action="write")
    assert "has moved" in state["error"]
    assert "G1 X60.00 Y50.00 F1800" not in board.sent


def test_a_phone_that_slipped_does_not_stop_the_page(desk, board):  # noqa: F811
    do(desk, action="home", clear=True)
    do(desk, action="plan", text="hello")
    desk.photo[:] = np.roll(desk.photo, 9, axis=1)                      # the plate went with the notebook
    assert not do(desk, action="write")["error"]
    assert "G1 X60.00 Y50.00 F1800" in board.sent


def test_the_layout_asked_for_reaches_every_page(desk, board, monkeypatch):  # noqa: F811
    asked = []
    prepare = station.prepare
    monkeypatch.setattr(station, "prepare", lambda *a, **k: asked.append(k) or prepare(*a, **k))
    do(desk, action="home", clear=True)
    do(desk, action="plan", text="hello", hand="handwriting", size=0.7, width=0.8, lines=0.5)
    wanted = {"hand": "handwriting", "size": 0.7, "width": 0.8, "lines": 0.5, "seed": 1}
    assert wanted.items() <= asked[0].items() and desk.laid_out == wanted
    do(desk, action="plan", text="hello", touches=[[88, 182, 0], [170, 182, 1]])
    assert asked[1]["touches"] == desk.laid_out["touches"] == [(88, 182, 0), (170, 182, 1)]


def test_plans_a_sheet_of_a_paper_from_the_page_editor(desk, board, monkeypatch):  # noqa: F811
    asked = []
    inkplot = station._inkplot
    monkeypatch.setattr(station, "_inkplot", lambda *a, **k: asked.append(a) or inkplot(*a, **k))
    do(desk, action="home", clear=True)
    paper = {"items": [{"kind": "text", "text": "Сила"}]}
    assert do(desk, action="plan", document=paper, sheet=2)["stage"] == "planned"
    told = asked[-1]
    assert told[told.index("--sheet") + 1] == "2" and "--text" not in told
    with open(told[told.index("--document") + 1]) as file:
        assert json.load(file) == paper
    assert do(desk, action="write")["stage"] in ("written", "finished", "homed", "stopped")
    assert desk.pages.state()["total"] == 1


def test_an_empty_paper_is_refused(desk, board):  # noqa: F811
    do(desk, action="home", clear=True)
    assert "empty" in do(desk, action="plan", document={"items": []})["error"]


def test_a_long_pen_goes_on_from_the_height_it_was_left_at(desk, board, monkeypatch):  # noqa: F811
    assert not desk.state()["long_pen"]
    pen = station.Pen.load()
    pen.touched_mm, pen.z_offset = 1.0, station.GIVES + 2
    pen.save()
    assert desk.state()["long_pen"]
    assert "take it out" in do(desk, action="home", clear=True)["error"]
    assert "nothing moved" in do(desk, action="resume")["error"]
    went = []
    monkeypatch.setattr(station, "resume", lambda: went.append(1))
    assert do(desk, action="resume", still=True)["error"] == "" and went


def test_sleeping_motors_mean_home_is_lost(desk, board):  # noqa: F811
    do(desk, action="home", clear=True)
    board.queue.append(b"// Steppers auto-disabled due to idle timeout.\n")
    desk.look()
    assert desk.stage() == "not_homed"
    assert do(desk, action="home", clear=True)["stage"] == "homed"


def test_the_state_can_be_read_while_things_are_written(desk):
    over, preview = threading.Event(), desk.folder / "preview.jpg"
    desk.folder.mkdir(parents=True, exist_ok=True)

    def write():
        while not over.is_set():
            station.Pen().save()
            preview.write_bytes(b"x")
            preview.unlink()

    writer = threading.Thread(target=write)
    writer.start()
    try:
        for _ in range(3000):
            desk.state()
    finally:
        over.set()
        writer.join()


def test_web_pages_are_turned_away(desk):
    request = urllib.request.Request(desk.url + "/do", b'{"action": "home", "clear": true}', {"Origin": "https://example.com"})
    with pytest.raises(urllib.error.HTTPError) as refused:
        urllib.request.urlopen(request, timeout=5)
    assert refused.value.code == 403


def test_a_plotter_that_is_plugged_in_is_connected_by_itself(desk, board, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(engine.legacy, "find_ports", lambda: ports)
    monkeypatch.setattr(desk, "do", lambda ask: asked.append(ask))
    desk.seen_plotter = {"connected": False, "homed": False}
    for ports, times in (([], 0), (["/dev/cu.usbserial-1"], 1), (["/dev/cu.usbserial-1"], 1), ([], 1), (["/dev/cu.usbserial-1"], 2)):
        desk.plugged_in()
        assert len(asked) == times and desk.state()["port"] == (ports or [""])[0]
    assert asked[0] == {"action": "connect", "port": "/dev/cu.usbserial-1"}


def test_the_paper_is_felt_before_a_page_only_when_asked(desk, board, monkeypatch):  # noqa: F811
    felt = []
    monkeypatch.setattr(feel, "feel", lambda folder, told: felt.append(folder))
    do(desk, action="home", clear=True)
    do(desk, action="plan", text="hello")
    do(desk, action="write")
    assert felt == []
    do(desk, action="plan", text="hello", felt=True)
    assert json.loads((desk.folder / "settings.json").read_text())["pen_up_mm"] >= station.Pen().lift_mm + station.ARCH
    assert do(desk, action="write")["job"]["state"] == "done" and felt == [desk.folder]


def test_a_stop_during_the_photo_ends_the_feeling(desk, board, monkeypatch):  # noqa: F811
    """No motion runs then that could be stopped, and the next round used to begin all the same."""
    rounds = []

    def feeling(folder, told):
        for number in range(8):
            told(number, 8, 0, 7)
            rounds.append(number)
            desk.do({"action": "stop"})                   # the pen is up and the phone takes its photo

    monkeypatch.setattr(feel, "feel", feeling)
    do(desk, action="home", clear=True)
    do(desk, action="plan", text="hello", felt=True)
    assert do(desk, action="write")["job"]["state"] == "stopped" and rounds == [0]



def test_a_photo_of_a_page_is_copied(desk, board, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(station, "copy", lambda path, folder, **more: asked.append((path.read_bytes(), more)) or {"strokes": 1})
    do(desk, action="home", clear=True)
    assert do(desk, action="copy", picture="data:image/jpeg;base64,AAEC", felt=True)["stage"] == "planned"
    assert asked == [(b"\0\1\2", {"felt": True})]
    assert "no picture" in do(desk, action="copy", picture="?!")["error"]
