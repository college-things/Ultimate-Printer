"""A sheet that creeps under its straps while it is written on: the rest of the page follows it. Nothing is plugged in."""
import json

import cv2
import numpy as np
import pytest

from test_feel import CAMERA
from test_station import board, moves  # noqa: F401
from writemachine import carry_on, daemon, feel, slide, station
from writemachine.registration import apply_homography

CORNERS = np.array([[60, 40], [190, 40], [190, 190], [60, 190]], float)
HEIGHT = 4.0


def pixels(points):
    return apply_homography(np.linalg.inv(CAMERA.to_bed), feel.sight(np.asarray(points, float), HEIGHT, CAMERA))


def photo(by=(0.0, 0.0), ink=(), ruled=True):
    """The plate with a ruled sheet of grainy paper that lies `by` mm from its place, and lines of ink on it."""
    rng = np.random.default_rng(7)
    paper = np.full((4000, 3000), 205, np.float32) + 6 * cv2.GaussianBlur(rng.normal(size=(4000, 3000)).astype(np.float32), (0, 0), 2) * 4
    for x, y in rng.uniform([200, 200], [2800, 3800], (900, 2)):
        cv2.circle(paper, (int(x), int(y)), 2, 150, -1)
    for y in np.arange(44, 190, 8.0) if ruled else ():
        cv2.polylines(paper, [np.round(pixels([[60, y], [190, y]])).astype(np.int32)], False, 150, 3)
    for line in ink:
        cv2.polylines(paper, [np.round(pixels(line)).astype(np.int32)], False, 70, 5)
    here, there = pixels([[125, 115]])[0], pixels([[125 + by[0], 115 + by[1]]])[0]
    moved = cv2.warpAffine(paper, np.float32([[1, 0, there[0] - here[0]], [0, 1, there[1] - here[1]]]), (3000, 4000), borderMode=cv2.BORDER_REPLICATE)
    noise = np.random.default_rng(int(1000 * abs(by[0]) + len(ink))).normal(size=moved.shape)
    return cv2.cvtColor(np.clip(moved + noise, 0, 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)


@pytest.mark.parametrize("by", [(0, 0), (0.95, -0.04), (-0.4, 0.6), (2.6, 0)])
def test_the_paper_says_how_far_it_went(by):
    ink = [np.c_[np.linspace(70, 180, 60), y + np.sin(np.linspace(0, 60, 60))] for y in (60, 68, 76, 84)]
    found = slide.measure(photo(), photo(by, ink), CORNERS, HEIGHT, CAMERA, ink)
    assert found == pytest.approx(by, abs=0.05)


def test_another_sheet_tells_nothing():
    other = photo()[::-1, ::-1].copy()
    assert slide.measure(photo(ruled=False), other, CORNERS, HEIGHT, CAMERA) is None


def program(rows=12):
    lines = ["G90", "G1 Z15.000 F600"]
    for row in range(rows):
        for word in range(5):
            x, y = 85.0 + 18 * word, 30.0 + 8 * row
            lines += [f"G0 X{x:.3f} Y{y:.3f} Z15.000 F6000", f"G0 X{x:.3f} Y{y:.3f} Z8.000 F600"]
            lines += [f"G1 X{x + k:.3f} Y{y + k % 2:.3f} Z8.000 F900" for k in range(1, 15)] + [f"G0 X{x + 15:.3f} Y{y:.3f} Z15.000 F600"]
    return lines + ["M400"]


def test_the_pen_is_lifted_between_two_lines_of_text():
    lines = program()
    first = slide.pause(lines, 0, 80)
    assert lines[first].startswith("G0 X85.000") and lines[first].endswith("F6000")
    assert slide.pause(lines, first, 1e6) is None and slide.pause(lines, len(lines) - 20, 80) is None


def test_the_pen_wakes_on_its_own_ink():
    lines = program()
    end = slide.pause(lines, 0, 80)
    again = slide.once_more(lines, end)
    assert again[0].endswith("Z15.000 F6000") and again[1].endswith("Z8.000 F600") and again[-1] == lines[end - 1]
    drawn = [l for l in again if l.startswith("G1")]
    assert 4 <= len(drawn) <= 7 and all(l in lines for l in drawn)          # its end, not the whole word again
    assert slide.once_more(lines, 0) == []


@pytest.fixture
def sheet(board, tmp_path, monkeypatch):  # noqa: F811
    """A page laid out on a sheet that lies as many mm from its place at each photo of its writing as `lies` is told."""
    board.version = "2.0.3"
    monkeypatch.setattr(station, "CAMERA", tmp_path / "camera.json")
    CAMERA.save(tmp_path / "camera.json")
    station.Pen(dx=-11, dy=19, z_offset=6.2).save()
    (tmp_path / "job.gcode").write_text("\n".join(program()) + "\n")
    (tmp_path / "report.json").write_text('{"minutes": 3}')
    (tmp_path / "page.json").write_text(json.dumps({"corners_mm": CORNERS.tolist(), "height_mm": HEIGHT}))
    cv2.imwrite(str(tmp_path / "bed.jpg"), np.zeros((40, 30, 3), np.uint8))
    station.home()
    monkeypatch.setattr(station, "photograph", lambda path: cv2.imwrite(str(path), np.zeros((40, 30, 3), np.uint8)))
    monkeypatch.setattr(station, "moved", lambda *a: 0.0)
    monkeypatch.setattr(station, "laid_over", lambda before, after: after)
    board.sent.clear()

    def lies(*ways):
        rest = list(ways)
        monkeypatch.setattr(slide, "measure", lambda *a: np.array(rest.pop(0) if len(rest) > 1 else rest[0], float) if rest[0] is not None else None)
    return tmp_path, lies


def words(board):  # noqa: F811
    """Where each word was begun. After a photo the last one is written over once more, on its own ink: that is left out."""
    begun = [[float(v[1:]) for v in l.split()[1:3]] for l in board.sent if l.startswith("G0 X") and "Z8.000" in l]
    return np.array([w for i, w in enumerate(begun) if not i or not 5 < w[0] - begun[i - 1][0] < 15])


PLAN = np.array([[85.0 + 18 * word, 30.0 + 8 * row] for row in range(12) for word in range(5)])


def test_the_page_follows_the_sheet(sheet, board):  # noqa: F811
    folder, lies = sheet
    lies((0, 0), (0.9, 0.0), (0.95, -0.1))
    told = []
    state = station.write(folder / "job.gcode", lambda job: told.append((job["state"], job["percent"])))
    went = words(board) - PLAN                            # every word once, in its order
    assert state["state"] == "done" and state["percent"] == 100
    assert went[0] == pytest.approx([0, 0]) and went[-1] == pytest.approx([0.95, -0.1])
    steps = np.unique(went.round(3), axis=0)
    assert len(steps) == 3 and (np.diff(went[:, 0]) > -1e-6).all()
    assert [p for _, p in told] == sorted(p for _, p in told) and all(s == "writing" for s, p in told if p < 99)
    assert carry_on.waiting() is None
    assert json.loads((folder / "slides.json").read_text())[-1]["mm"] == [0.95, -0.1]


def test_a_sheet_that_lies_still_is_written_as_planned(sheet, board):  # noqa: F811
    folder, lies = sheet
    lies((0.04, -0.05))
    station.write(folder / "job.gcode")
    assert words(board) == pytest.approx(PLAN)


def test_what_the_photo_does_not_tell_changes_nothing(sheet, board):  # noqa: F811
    folder, lies = sheet
    lies(None)
    assert station.write(folder / "job.gcode")["state"] == "done" and words(board) == pytest.approx(PLAN)


def test_a_loose_sheet_is_not_written_on(sheet, board):  # noqa: F811
    folder, lies = sheet
    lies((0, 0), (3.4, 0.5))
    with pytest.raises(RuntimeError, match="slid"):
        station.write(folder / "job.gcode")
    assert 0 < len(words(board)) < 20 and moves(board)[-1] == "G0 X234.0 Y0 F6000"
    # What is left can still be written once the sheet is held again.
    kept = json.loads(carry_on._file().read_text())["lines"]
    begun = [l for l in kept if "Z8.000 F600" in l]
    assert carry_on.waiting() == 0 and len(begun) == 60 - len(words(board)) + 1 and begun[-1].startswith("G0 X160.400 Y118.500")
    assert [l for l in carry_on.rest(kept, 0) if "Z8.000 F600" in l] == begun


def test_a_page_does_not_go_on_by_itself_after_the_motors_were_let_go(sheet, board, monkeypatch):  # noqa: F811
    """The Mac slept between two parts of a page. When it woke, the sheet might have been gone."""
    folder, lies = sheet
    lies((0, 0))
    run = station._run

    def and_sleep(*a, **k):
        state = run(*a, **k)
        monkeypatch.setattr(station, "homed", lambda: False)
        return state
    monkeypatch.setattr(station, "_run", and_sleep)
    with pytest.raises(RuntimeError, match="let go"):
        station.write(folder / "job.gcode")
    written, kept = len(words(board)), json.loads(carry_on._file().read_text())["lines"]
    assert 0 < written < 20 and moves(board)[-1] == "G0 X234.0 Y0 F6000"
    assert carry_on.waiting() == 0 and sum("Z8.000 F600" in l for l in kept) == 60 - written


def test_a_stop_during_the_photo_counts(sheet, board):  # noqa: F811
    folder, lies = sheet
    lies((0, 0))
    assert station.write(folder / "job.gcode", stopped=lambda: True)["state"] == "stopped"
    assert 0 < len(words(board)) < 20 and carry_on.waiting() is None


def test_the_pen_stays_within_its_reach(sheet, board):  # noqa: F811
    folder, lies = sheet
    edge = station.plotter().x_max
    (folder / "job.gcode").write_text("\n".join(program()).replace("X172.000", f"X{edge:.3f}") + "\n")
    lies((0, 0), (0.9, 0))
    assert station.write(folder / "job.gcode")["state"] == "done"
    assert words(board)[:, 0].max() <= edge


def test_a_slid_sheet_does_not_move_the_pens_place(tmp_path, monkeypatch, board):  # noqa: F811
    station.Pen(dx=-11, dy=19, z_offset=6.2).save()
    monkeypatch.setattr(station, "CAMERA", tmp_path / "camera.json")
    CAMERA.save(tmp_path / "camera.json")
    lines = [np.c_[np.linspace(x, x + 9, 10), y + 2 * np.sin(np.linspace(0, 3, 10)), np.full(10, 3.0)] for y in range(60, 180, 20) for x in range(65, 180, 14)]
    (tmp_path / "strokes.json").write_text(json.dumps({"words": [{"strokes": [l.tolist()]} for l in lines]}))
    (tmp_path / "touches.json").write_text("[[100, 100, 3.0]]")
    paper = np.full((4000, 3000, 3), 205, np.uint8)
    drawn = paper.copy()
    for spot in feel.pieces(feel._strokes(tmp_path), CAMERA):
        there = apply_homography(np.linalg.inv(CAMERA.to_bed), feel.sight(spot.at(CAMERA) + [0.9, 0.0], spot.guess, CAMERA))
        cv2.polylines(drawn, [np.round(there * 16).astype(np.int32)[:, None]], False, (120, 70, 60), 4, cv2.LINE_AA, 4)
    cv2.imwrite(str(tmp_path / "feel-0.jpg"), paper)
    assert feel.settle(tmp_path, drawn, (0.9, 0.0)) == pytest.approx((0, 0), abs=0.16)
    assert station.Pen.load().dx == -11


def test_a_slide_that_the_full_page_does_not_tell_is_the_last_one_seen(tmp_path, monkeypatch):
    """A page left 0.36 mm of the sheet's own slide in the pen's place, because its last photo told nothing."""
    monkeypatch.setattr(station, "CAMERA", tmp_path / "camera.json")
    CAMERA.save(tmp_path / "camera.json")
    monkeypatch.setattr(station, "PEN", tmp_path / "pen.json")
    (tmp_path / "job.gcode").write_text("G90\n")

    class Blind:
        seen = False
        wrote = look = lambda self, *ask: np.zeros(2)

    monkeypatch.setattr(slide.Watch, "of", classmethod(lambda cls, *ask: Blind()))
    photo = np.zeros((8, 8, 3), np.uint8)
    assert station.slid(tmp_path, photo) is None
    (tmp_path / "slides.json").write_text(json.dumps([{"line": 0, "mm": [0, 0], "seen": True}, {"line": 90, "mm": [0.36, 0.03], "seen": True}]))
    assert station.slid(tmp_path, photo) == pytest.approx([0.36, 0.03])
    (tmp_path / "slides.json").write_text(json.dumps([{"line": 90, "mm": [0.36, 0.03], "seen": False}]))
    assert station.slid(tmp_path, photo) is None
