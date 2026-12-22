import numpy as np

from writemachine import simulate, strokes


def test_redrawing_matches_the_ink(page):
    found = strokes.extract(page)
    redrawn = simulate.render(found, page.ink.shape, page.pixels_per_mm, tip_mm=page.stroke_mm)
    score = simulate.fidelity(page.ink, redrawn, page.pixels_per_mm)
    assert score["recall"] > 0.97
    assert score["precision"] > 0.97


def test_a_cross_is_two_strokes_and_a_ring_is_closed(page):
    found = strokes.extract(page)
    cross = [s for s in found if s.word == 2]
    assert len(cross) == 2
    assert all(s.length > 10 for s in cross)      # each runs straight through the crossing
    ring = [s for s in found if s.word == 3]
    assert len(ring) == 1 and ring[0].closed


def test_words_in_order_letters_before_dots_left_to_right(page):
    found = strokes.extract(page)
    assert [s.word for s in found] == sorted(s.word for s in found)
    first = [s for s in found if s.word == 0]
    assert not first[0].is_mark and first[-1].is_mark
    line = first[0]
    assert line.points[0, 0] < line.points[-1, 0]


def test_no_whiskers(page):
    found = strokes.extract(page)
    assert len(found) == 7    # two lines, two dots, two strokes of the cross, one ring


def test_filled_loop_is_gone_round():
    from conftest import PPMM, draw
    from writemachine.plan import PagePlan
    import cv2
    ink = draw([[(60, 120), (340, 120)]], size=(240, 400))
    disc = np.zeros(ink.shape, dtype=np.uint8)
    cv2.circle(disc, (200, 120), 9, 255, -1, cv2.LINE_AA)       # a loop that filled in: far wider than one line
    ink = np.maximum(ink, disc.astype(np.float32) / 255.0)
    plan = PagePlan(ink=ink, pixels_per_mm=PPMM, cell_mm=5.0, u0=0, v0=0, stroke_mm=5 / PPMM)
    thin = simulate.render(strokes.extract(plan, fill_factor=99), ink.shape, PPMM, tip_mm=5 / PPMM)
    round_it = simulate.render(strokes.extract(plan), ink.shape, PPMM, tip_mm=5 / PPMM)
    assert simulate.fidelity(ink, round_it, PPMM, 0.1)["recall"] > simulate.fidelity(ink, thin, PPMM, 0.1)["recall"]
