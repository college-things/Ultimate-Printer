import numpy as np
import pytest
from scipy import ndimage

from writemachine import pageturn, simulate, strokes, verify
from writemachine.gcode import Machine
from writemachine.profile import Profile
from writemachine.strokes import Stroke
from writemachine.style import Judge, Search


def written(page, found, shift_mm=(0.0, 0.0), tip=None):
    moved = [Stroke(s.points + np.array(shift_mm), s.width, s.word, s.closed, s.is_mark) for s in found]
    return simulate.render(moved, page.ink.shape, page.pixels_per_mm, tip_mm=tip or page.stroke_mm)


def test_offset_of_the_written_page_is_measured(page):
    found = strokes.extract(page)
    report = verify.geometry(page, written(page, found, (0.6, -0.4)))
    assert report.dx == pytest.approx(0.6, abs=0.08)
    assert report.dy == pytest.approx(-0.4, abs=0.08)
    changes = verify.advise(Profile(), report)
    assert changes["offset_x"] < 0 and changes["offset_y"] > 0


def test_whole_ink_asks_for_nothing(page):
    found = strokes.extract(page)
    seen = written(page, found)
    report = verify.ink(page, found, seen)
    assert report.missing < 0.01 and report.late_starts == 0
    assert verify.advise(Profile(), verify.geometry(page, seen), report) == {}


def test_late_starts_are_noticed_and_answered(page):
    found = strokes.extract(page)
    # The pen began every long stroke 2 mm late.
    clipped = []
    for s in found:
        if s.length > 4:
            along = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(s.points, axis=0), axis=1))])
            keep = along > 2.0
            clipped.append(Stroke(s.points[keep], s.width[keep], s.word, False, s.is_mark))
        else:
            clipped.append(s)
    report = verify.ink(page, found, simulate.render(clipped, page.ink.shape, page.pixels_per_mm, tip_mm=page.stroke_mm))
    assert report.late_starts > 0.5
    profile = Profile()
    changes = verify.advise(profile, None, report)
    assert changes["land_lead_mm"] > profile.land_lead_mm
    assert changes["press_mm"] > profile.press_mm


def test_plan_frame_follows_cell_numbering(page):
    padded = np.pad(page.ink, ((120, 0), (60, 0)))        # the photo's ink starts two rows and one column earlier
    assert np.array_equal(verify.to_plan_frame(padded, page, page.u0 - 1, page.v0 - 2), page.ink)


def test_page_turn_verdicts():
    assert pageturn.check(0.03, 0.0005, 0.03, 1).action == "continue"
    assert pageturn.check(0.0, 0.0005, 0.03, 1).action == "turn_back"      # two sheets went over
    assert pageturn.check(0.02, 0.03, 0.03, 1).action == "turn_again"      # nothing turned
    assert pageturn.check(0.0, 0.0005, 0.03, 2).action == "stop"


def test_page_turn_program_stays_inside_the_machine():
    from writemachine.gcode import parse
    program = pageturn.turn(pageturn.Notebook(), Machine())
    moves = parse(program.text())
    assert max(m["z"] for m in moves if m["z"] is not None) < Machine().z_max
    xs = [m["x"] for m in moves]
    assert min(xs) >= 0 and max(xs) <= Machine().x_max
    text = program.text()
    assert text.index("VACUUM_ON") < text.index("VACUUM_OFF") < text.index("CLAMP_LEFT_CLOSE")
    with pytest.raises(ValueError):
        pageturn.turn(pageturn.Notebook(), Machine(z_max=60))


def test_profile_changes_can_be_undone(tmp_path):
    profile = Profile()
    profile.change("test", press_mm=0.5, draw_speed=30.0)
    profile.save(tmp_path / "p.json")
    again = Profile.load(tmp_path / "p.json")
    assert again.press_mm == 0.5 and len(again.history) == 1
    again.undo()
    assert again.press_mm == Profile().press_mm and again.draw_speed == Profile().draw_speed


def test_judge_tells_even_ink_from_varied_ink(page):
    found = strokes.extract(page)
    rng = np.random.default_rng(3)
    def sample(varied):
        out = []
        for _ in range(12):
            tip = page.stroke_mm * (rng.uniform(0.8, 1.3) if varied else 1.0)
            ink = written(page, found, tip=tip)
            if varied:
                ink = ink * ndimage.gaussian_filter(rng.uniform(0.6, 1.0, ink.shape), 20) / 0.8
            out.append(np.clip(ink, 0, 1)[40:280, 40:280])
        return out
    judge = Judge()
    assert judge.fit(sample(True), sample(False), page.pixels_per_mm) > 0.9
    assert judge.score(sample(True), page.pixels_per_mm) > judge.score(sample(False), page.pixels_per_mm)


def test_search_moves_towards_what_scores_better():
    profile = Profile()
    search = Search(profile, keys=["draw_speed", "press_mm"], seed=2)
    target = {"draw_speed": 30.0, "press_mm": 0.6}
    def score(trial):
        return -((trial["draw_speed"] - 30) / 75) ** 2 - ((trial["press_mm"] - 0.6) / 1.1) ** 2
    first = score(search.ask())
    for _ in range(60):
        trial = search.ask()
        search.tell(trial, score(trial))
    assert search.best_score > first
    assert abs(search.best["draw_speed"] - target["draw_speed"]) < abs(Profile().draw_speed - target["draw_speed"])
    search.commit()
    assert profile.draw_speed == search.best["draw_speed"] and profile.history


def test_a_scan_numbered_a_cell_apart_is_still_lined_up(page):
    found = strokes.extract(page)
    seen = written(page, found)
    framed, shift = verify.locate(seen, page, page.u0 + 1, page.v0 - 1)     # the scan thinks it starts a cell off each way
    assert shift == (1, -1)
    assert verify.geometry(page, framed).dx == pytest.approx(0, abs=0.08)
