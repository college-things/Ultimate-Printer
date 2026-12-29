"""Going over what the pen skipped. The paper is made up: a bright page, a rule or two, and lines drawn where the program sends the pen."""
import json

import cv2
import numpy as np
import pytest

from test_station import CAMERA, board, moves  # noqa: F401
from writemachine import again, feel, legacy, station
from writemachine.registration import apply_homography

PAPER = 3.0
PEN = station.Pen(dx=-9, dy=19, z_offset=6.2)


def pixels(bed):
    return apply_homography(np.linalg.inv(CAMERA.to_bed), feel.sight(np.asarray(bed, float), PAPER, CAMERA))


def draw(photo, bed, dark=70):
    cv2.polylines(photo, [np.round(pixels(bed) * 16).astype(np.int32)[:, None]], False, (dark, dark, dark + 20), 4, cv2.LINE_AA, 4)


def empty():
    photo = np.full((4032, 3024, 3), 190, np.uint8)
    for y in range(40, 200, 8):
        draw(photo, [[50, y], [215, y]], 140)
    return photo


@pytest.fixture
def page(board, tmp_path, monkeypatch):  # noqa: F811
    """Six rows of waves and one long line under them; `page.lines` are where they stand on the bed."""
    monkeypatch.setattr(station, "CAMERA", tmp_path / "camera.json")
    CAMERA.save(tmp_path / "camera.json")
    PEN.save()
    lines = [np.c_[np.linspace(x, x + 9, 25), y + 1.5 * np.sin(np.linspace(0, 9, 25))] for y in range(60, 120, 10) for x in range(70, 180, 14)]
    lines.append(np.c_[np.linspace(70, 180, 140), np.full(140, 131.0)])
    program = ["G90", "G1 Z14.700 F600"]
    for line in lines:
        sent = PEN.sent(line)
        program += [f"G0 X{sent[0][0]:.3f} Y{sent[0][1]:.3f} Z14.700 F6000", f"G0 X{sent[0][0]:.3f} Y{sent[0][1]:.3f} Z7.200 F600"]
        program += [f"G1 X{x:.3f} Y{y:.3f} Z7.200 F1500" for x, y in sent[1:]]
        program.append(f"G0 X{sent[-1][0]:.3f} Y{sent[-1][1]:.3f} Z14.700 F600")
    (tmp_path / "job.gcode").write_text("\n".join(program) + "\n")
    (tmp_path / "strokes.json").write_text(json.dumps({"words": [{"text": "м", "strokes": [np.c_[l, np.full(len(l), PAPER)].tolist()]} for l in lines]}))
    (tmp_path / "page.json").write_text(json.dumps({"corners_mm": [[50, 30], [215, 30], [215, 200], [50, 200]], "height_mm": PAPER}))
    cv2.imwrite(str(tmp_path / "bed.jpg"), empty())
    monkeypatch.setattr(station, "laid_over", lambda before, after: after)
    monkeypatch.setattr(station, "slid", lambda folder, photo: None)
    board.lines, board.folder = lines, tmp_path
    station.send("G28 X", "G28 Y", "G28 Z")
    board.sent.clear()
    return board


def written(lines, by=(0.0, 0.0)):
    photo = empty()
    for line in lines:
        draw(photo, line + np.asarray(by))
    return photo


def test_a_page_that_is_all_there_is_left_alone(page):
    gaps, share, _ = again.missing(page.folder, written(page.lines))
    assert gaps == [] and share == 0


def test_a_skipped_start_and_a_hole_in_a_line_are_found(page):
    long, wave = page.lines[-1], page.lines[20]
    there = page.lines[:20] + page.lines[21:-1] + [wave[8:], long[:60], long[70:]]
    gaps, share, wet = again.missing(page.folder, written(there, by=(0.4, -0.3)))
    assert len(gaps) == 2 and 0 < share < 0.05
    start, hole = sorted(gaps, key=lambda g: g.line)
    assert start.length == pytest.approx(4, abs=1.2) and hole.length == pytest.approx(8.7, abs=1.6)
    np.testing.assert_allclose(hole.place, (long[59] + long[70]) / 2, atol=0.6)
    # The pen comes from ink that is there: from behind to a start, and on both sides of a hole.
    np.testing.assert_allclose(PEN.tip(start.path[-1:, :2])[0], wave[0], atol=0.1)
    ends = PEN.tip(hole.path[[0, -1], :2])[:, 0]
    assert ends[0] < long[60][0] - 1 and ends[1] > long[70][0] + 1
    assert wet is not None and len(wet.path) > 10


def test_the_pen_goes_where_it_went_the_first_time_and_with_the_ink(page):
    """The table of 2026-12-29: its right line seemed to stand 1 mm aside in the photo, and the hole was filled 1.2 mm beside it."""
    long, there = page.lines[-1], page.lines[:-1] + [page.lines[-1][:60], page.lines[-1][70:]]
    first = written(there, by=(0.9, 0.0))                 # aside in the photo, for whatever reason
    (page.folder / "slides.json").write_text(json.dumps([{"line": 0, "mm": [0.0, 0.0]}, {"line": 400, "mm": [0.3, 0.1]}]))
    gap, = again.missing(page.folder, first)[0]
    looks = again.Looks(page.folder, station.check(page.folder / "job.gcode"), first, CAMERA)
    np.testing.assert_allclose(looks.by(gap, first), [0.3, 0.1])
    np.testing.assert_allclose(looks.by(gap, written(there, by=(1.4, 0.0))), [0.8, 0.1], atol=0.12)     # it has slid since
    lines = again.program([gap], [np.array([0.3, 0.1])], 14.7)
    drawn = np.array([[float(part[1:]) for part in l.split()[1:3]] for l in lines if l.startswith("G1")])
    np.testing.assert_allclose(drawn, gap.path[:, :2] + [0.3, 0.1], atol=0.001)


def test_ink_that_came_out_beside_its_gap_is_not_drawn_a_second_time(page, monkeypatch):
    long, photos = page.lines[-1], []
    there = page.lines[:-1] + [long[:60], long[70:]]

    def photograph(path):
        photos.append(path)
        return written(there + [long[57:73] + [0, 1.4]])

    monkeypatch.setattr(station, "photograph", photograph)
    again.go_over(page.folder, written(there))
    assert len(photos) == 1


def test_the_gaps_are_drawn_until_they_are_gone(page, monkeypatch):
    long, photos = page.lines[-1], []
    there = page.lines[:-1] + [long[:60], long[70:]]

    def photograph(path):
        photos.append(path)
        return written(there if len(photos) == 1 else page.lines)

    monkeypatch.setattr(station, "photograph", photograph)
    what = again.go_over(page.folder, written(there))
    assert what == {"found": 1, "left": 0, "empty": False, "state": "done"} and len(photos) == 2
    drawn = [l for l in moves(page) if l.startswith("G1 X")]
    assert drawn and all(float(l.split("Z")[1].split()[0]) == 7.2 for l in drawn)
    assert (page.folder / "written.jpg").exists()


def test_an_empty_page_is_not_written_twice(page):
    what = again.go_over(page.folder, written(page.lines[:20]))
    assert what["empty"] and moves(page) == []
    assert again.go_over(page.folder, empty())["empty"] and moves(page) == []


def test_what_the_head_hides_is_not_drawn_again(page):
    photo = written(page.lines[1:])
    x, y = pixels([[90, 70]])[0].astype(int)
    before = empty()
    for picture in (photo, before):                       # it is parked at the same place for both
        picture[:y, :x] = 15
    cv2.imwrite(str(page.folder / "bed.jpg"), before)
    assert again.missing(page.folder, photo)[0] == []


def test_a_stop_ends_it(page, monkeypatch):
    what = again.go_over(page.folder, written(page.lines[:-1] + [page.lines[-1][:60]]), stopped=lambda: True)
    assert what["left"] == what["found"] >= 1 and moves(page) == []


def test_a_failed_motion_is_told(page, monkeypatch):
    monkeypatch.setattr(station, "_run", lambda *a, **k: {"state": "failed", "error": "lost"})
    monkeypatch.setattr(station, "photograph", lambda path: empty())
    with pytest.raises(legacy.PlotterError, match="lost"):
        again.go_over(page.folder, written(page.lines[:-1] + [page.lines[-1][:120]]))
