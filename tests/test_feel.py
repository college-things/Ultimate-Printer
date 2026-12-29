"""Feeling the paper on the lines that are about to be written. Nothing is plugged in: the paper is made up."""
import json

import cv2
import numpy as np
import pytest

from test_station import CAMERA, board, moves  # noqa: F401
from writemachine import feel, legacy, station


def arch(x, y):
    """A notebook with its fold on the right: 3 mm high at the left, 7.5 beside the fold."""
    return 3 + 4.5 * (np.asarray(x) - 60) ** 2 / 130 ** 2 + 0.004 * (np.asarray(y) - 100)


def true_heights(seen):
    """Height of the paper at places as the camera sees them."""
    h = np.full(len(seen), 4.0)
    for _ in range(12):
        h = arch(*feel.under(seen, h, CAMERA).T)
    return h


@pytest.fixture
def page(board, tmp_path, monkeypatch):  # noqa: F811
    """A page planned for paper that is 2 mm high everywhere, and a pen that leaves ink only where it reaches the real one."""
    monkeypatch.setattr(station, "CAMERA", tmp_path / "camera.json")
    CAMERA.save(tmp_path / "camera.json")
    monkeypatch.setattr(feel, "BIAS", tmp_path / "bias.json")
    pen = station.Pen(dx=-11, dy=19, z_offset=6.2)
    pen.save()
    words, lines = [], ["G90", "G1 Z10.700 F600"]
    for y in range(60, 180, 20):
        for x in range(65, 180, 14):
            line = np.c_[np.linspace(x, x + 9, 10), y + 2 * np.sin(np.linspace(0, 3, 10))]
            words.append({"text": "м", "row": 1, "strokes": [np.c_[line, np.full(10, 2.0)].tolist()]})
            sent = pen.sent(line)
            lines += [f"G0 X{sent[0][0]:.3f} Y{sent[0][1]:.3f} F6000", "G1 Z6.200 F600"]
            lines += [f"G1 X{a:.3f} Y{b:.3f} F1500" for a, b in sent[1:]] + ["G1 Z10.700 F600"]
    (tmp_path / "strokes.json").write_text(json.dumps({"words": words}))
    (tmp_path / "job.gcode").write_text("\n".join(lines) + "\n")
    page_photo = np.full((40, 30, 3), 200, np.uint8)

    def photograph(path):
        cv2.imwrite(str(path), page_photo)
        return page_photo

    tried, a_round = {}, feel._round

    def rounds(spots, *rest):
        tried.update((id(spot), height) for spot, height in spots)
        return a_round(spots, *rest)

    def ink(before, after, spot, camera):
        place = spot.seen.mean(axis=0)[None]
        return (30.0, 1.0) if tried[id(spot)] <= true_heights(place)[0] else (2.0, 1.0)

    monkeypatch.setattr(feel, "_round", rounds)
    monkeypatch.setattr(station, "photograph", photograph)
    monkeypatch.setattr(feel, "ink", ink)
    station.send("G28 X", "G28 Y", "G28 Z")
    return tmp_path


def test_the_arch_is_found_and_the_writing_follows_it(page, board):  # noqa: F811
    touches = feel.feel(page)
    assert len(touches) >= 6
    for x, y, height in touches:
        assert height == pytest.approx(arch(x, y) - feel.STEP / 2, abs=feel.STEP / 2 + 0.1)
    pen, x, y, z, down = station.Pen.load(), 0, 0, 0, []
    for line in station.check(page / "job.gcode"):
        if line[0] == "G" and " X" in line:
            x, y, z = (float(part[1:]) for part in line.split()[1:4])
            if line.startswith("G1") and len(line.split()) == 5:
                down.append((*pen.tip(np.array([[x, y]]))[0], z))
    down = np.array([d for d in down if d[2] - arch(d[0], d[1]) < 6])   # a lifted pen is 8 mm up
    # The pen is pressed 2 mm everywhere. Left on level paper it would have been 7 mm too low beside the fold, and gives 4.
    # Where the paper stands high it gives way, so there the pen goes deeper.
    paper = arch(down[:, 0], down[:, 1])
    deeper = np.array([feel._deeper(h - feel.STEP / 2, pen) for h in paper])
    assert deeper.max() > 1.2
    assert np.abs(down[:, 2] - pen.z_offset + 2 + deeper + feel.STEP / 2 - paper).max() < 0.75


def test_light_ends_of_strokes_get_the_whole_extra_on_high_paper(board, tmp_path):  # noqa: F811
    """A light end that got only its share of the extra depth left no ink there, and an x lost its leg."""
    pen = station.Pen(dx=-11, dy=19, z_offset=6.2)
    asked = [2.0, 1.0, 0.5]                                              # mm of press along one stroke, ever lighter
    lines = ["G90", "G1 Z12.000 F600", "G0 X80.000 Y80.000 F6000"]
    lines += [f"G1 X{81 + i}.000 Y80.000 Z{pen.touch(2) - press:.3f} F900" for i, press in enumerate(asked)]
    (tmp_path / "job.gcode").write_text("\n".join(lines + ["G1 Z12.000 F600"]) + "\n")
    level = lambda height: lambda seen: np.full(len(np.atleast_2d(seen)), float(height))  # noqa: E731
    feel.bend(tmp_path, level(2), level(5), pen, CAMERA)
    after = [float(line.split("Z")[1].split()[0]) for line in station.check(tmp_path / "job.gcode") if " X" in line and line.startswith("G1")][:3]
    assert [pen.touch(5) - z for z in after] == pytest.approx([press + feel._deeper(5, pen) for press in asked], abs=0.01)


def places(lines, pen):
    """Where the tip is taken along the page by moves that write."""
    return pen.tip(np.array([[float(part[1:]) for part in line.split()[1:3]] for line in lines if line.startswith("G1 X")]))


def test_the_felt_height_moves_nothing_aside(page, board):  # noqa: F811
    """Lower paper used to take every letter along the camera's line of sight: 2 mm off its line in the corner of a real page."""
    pen = station.Pen.load()
    planned = places([line.replace("G0", "G1") for line in station.check(page / "job.gcode")], pen)
    feel.feel(page)
    felt = places(station.check(page / "job.gcode"), pen)
    assert len(felt) >= len(planned) and np.hypot(*(felt[:, None] - planned[None]).transpose(2, 0, 1)).min(axis=1).max() < 0.002


def test_marks_lie_inside_the_letters(page, board):  # noqa: F811
    """At whatever height the pen meets the paper, it is where the letter will be."""
    pen, strokes = station.Pen.load(), feel._strokes(page)
    letters = np.vstack(strokes)[:, :2]
    for spot in feel.choose(feel.pieces(strokes, CAMERA)):
        for height in (6.0, 2.0, 0.4):
            mark = places(feel._round([(spot, height)], None, pen, CAMERA), pen)
            assert np.hypot(*(mark[:, None] - letters[None]).transpose(2, 0, 1)).min(axis=1).max() < 0.6      # a point every mm


def test_a_pen_that_leaves_nothing_stops_the_page(page, monkeypatch):
    before = (page / "job.gcode").read_text()
    monkeypatch.setattr(feel, "ink", lambda *a: (1.0, 1.0))
    with pytest.raises(ValueError, match="is it open"):
        feel.feel(page)
    assert (page / "job.gcode").read_text() == before


def test_a_stop_is_a_stop(page, monkeypatch):
    monkeypatch.setattr(station, "_run", lambda *a, **k: {"state": "stopped"})
    with pytest.raises(legacy.Stopped):
        feel.feel(page)


def test_places_are_spread_over_the_page(page):
    places = np.array([s.seen.mean(axis=0) for s in feel.choose(feel.pieces(feel._strokes(page), CAMERA))])
    assert len(places) == feel.SPOTS and np.ptp(places[:, 0]) > 90 and np.ptp(places[:, 1]) > 80


def test_ink_is_told_from_paper(board):  # noqa: F811
    """Drawn on a picture of squared paper: a line that is there, and one that is not."""
    paper = np.full((2400, 1800), 205, np.uint8)
    paper[::60] = paper[:, ::60] = 170
    paper = cv2.cvtColor(cv2.GaussianBlur(paper, (0, 0), 1.5), cv2.COLOR_GRAY2BGR)
    spot = feel.Spot(feel.sight(np.c_[np.linspace(100, 103, 13), np.full(13, 100.0)], 3.0, CAMERA), 3.0)
    from writemachine.registration import apply_homography
    there = apply_homography(np.linalg.inv(CAMERA.to_bed), spot.seen)
    drawn = paper.copy()
    cv2.polylines(drawn, [np.round(there * 16).astype(np.int32)[:, None]], False, (120, 70, 60), 4, cv2.LINE_AA, 4)
    assert feel.ink(paper, drawn, spot, CAMERA)[0] > feel.INK * 2
    assert feel.ink(paper, paper, spot, CAMERA)[0] < feel.INK / 2


def test_the_written_page_tells_how_far_the_pen_slipped(page):
    """The whole text stands 1.05 mm to the right and 0.75 lower than it should: the next page is put right by that."""
    from writemachine.registration import apply_homography
    paper = np.full((4000, 3000, 3), 205, np.uint8)
    drawn = paper.copy()
    for spot in feel.pieces(feel._strokes(page), CAMERA):
        there = feel.sight(spot.at(CAMERA) + [1.05, 0.75], spot.guess, CAMERA)
        line = apply_homography(np.linalg.inv(CAMERA.to_bed), there)
        cv2.polylines(drawn, [np.round(line * 16).astype(np.int32)[:, None]], False, (120, 70, 60), 4, cv2.LINE_AA, 4)
    cv2.imwrite(str(page / "feel-0.jpg"), paper)
    (page / "touches.json").write_text(json.dumps([[100, 100, 3.0]]))
    assert feel.settle(page, paper) is None and station.Pen.load().dx == -11
    assert feel.settle(page, drawn) == pytest.approx((1.05, 0.75), abs=0.16)
    assert (station.Pen.load().dx, station.Pen.load().dy) == pytest.approx((-9.95, 19.75), abs=0.16)


def test_the_next_page_is_felt_for_from_nearer(page, monkeypatch):
    """What the first page taught about the photo's error saves rounds on the second, and finds the same heights."""
    rounds, first = [], feel.feel(page)
    monkeypatch.setattr(feel, "BIAS", page / "known.json")
    feel.BIAS.write_text("1.0")                           # here the paper lies higher than the photo said
    again = feel.feel(page, lambda number, *_: rounds.append(number))
    assert len(again) >= 6
    for x, y, height in again:
        near = min(first, key=lambda t: np.hypot(t[0] - x, t[1] - y))
        assert height == pytest.approx(near[2], abs=feel.STEP + 0.6)


def test_a_graph_is_not_touched_where_letters_are_near(page):
    letters = feel._strokes(page)
    near = np.c_[np.linspace(65, 175, 60), np.full(60, 110.0), np.full(60, 2.0)]
    apart = near + [0, 90, 0]
    spots = feel.hiding([*letters, near, apart], CAMERA)
    rows = np.array([s.at(CAMERA).mean(axis=0)[1] for s in spots])
    assert not (np.abs(rows - 110) < 0.5).any() and (np.abs(rows - 200) < 0.5).any()
    assert feel.hiding([near], CAMERA)                    # a page with nothing but a drawing is felt all the same


def test_a_short_line_at_the_top_is_felt_too():
    """A date over the middle of a page: seven places far from one another left it out, and it was written in the air."""
    rows = [(y, x) for y in range(56, 176, 8) for x in range(72, 186, 9)] + [(39, x) for x in (113, 122, 131)]
    spots = [feel.Spot(np.c_[np.linspace(x, x + 3, 13), np.full(13, float(y))], 4.0) for y, x in rows]
    chosen = np.array([s.seen.mean(axis=0) for s in feel.choose(spots)])
    assert len(chosen) == feel.SPOTS and chosen[:, 1].min() == 39 and chosen[:, 1].max() > 160
    assert min(np.hypot(*(a - b)) for i, a in enumerate(chosen) for b in chosen[:i]) >= feel.APART
    # The photo has the paper 2 mm too high at the top and right at the bottom: every line gets its height all the same.
    places = np.array([s.seen.mean(axis=0) for s in spots])
    truth = lambda p: 4.0 - 2.0 * np.clip((170 - p[:, 1]) / 130, 0, 1) ** 2
    felt = feel.choose(spots)
    for spot in felt:
        spot.found = float(truth(spot.seen.mean(axis=0)[None])[0])
    flat = feel.Surface.of(places, np.full(len(places), 4.0))
    assert np.abs(flat.through(felt)(places) - truth(places)).max() < 0.5
