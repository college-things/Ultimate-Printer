import numpy as np

from writemachine import simulate, tuning, verify
from writemachine.strokes import Stroke


def photographed(sheet, faults, offset_px=(310, 420), page=(3000, 2400)):
    """The sheet's ink as a photo would show it, somewhere on a larger page. `faults[row]` is how many millimetres
    late that row's pen came down (None: the row is whole)."""
    drawn = list(sheet.anchors)
    for row, late in zip(sheet.rows, faults):
        for s in row:
            if late and s.length > late + 0.5:
                along = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(s.points, axis=0), axis=1))])
                keep = along >= late
                # a dash keeps only its far end
                points = np.vstack([s.points[keep]]) if keep.sum() >= 2 else s.points[-2:]
                if keep.sum() < 2:
                    points = np.array([s.points[0] + (s.points[-1] - s.points[0]) * late / s.length, s.points[-1]])
                drawn.append(Stroke(points, np.full(len(points), 0.42), s.word))
            else:
                drawn.append(s)
    plan = sheet.plan()
    ink = simulate.render(drawn, plan.ink.shape, plan.pixels_per_mm, tip_mm=0.42)
    seen = np.zeros(page, dtype=np.float32)
    x, y = offset_px
    seen[y:y + ink.shape[0], x:x + ink.shape[1]] = ink
    return seen


def test_sheet_is_found_wherever_the_paper_lay():
    sheet = tuning.Sheet(tuning.ladder("press_mm", 0.2, 0.9))
    for offset in ((310, 420), (60, 900), (500, 40)):
        results, best, match = tuning.read(sheet, photographed(sheet, [None] * 8, offset))
        assert match > 0.8 and len(results) == 8
        assert max(r.missing for r in results) < 0.02


def test_lightest_whole_row_wins():
    sheet = tuning.Sheet(tuning.ladder("press_mm", 0.2, 0.9))
    # The three lightest rows start late; from the fourth on the line is whole.
    results, best, _ = tuning.read(sheet, photographed(sheet, [2.0, 2.0, 1.5, None, None, None, None, None]))
    assert best == 3
    assert results[0].late_starts > 0.3 and results[3].late_starts == 0
    assert sheet.variants[best]["press_mm"] == 0.5


def test_no_whole_row_gives_the_least_bad():
    sheet = tuning.Sheet(tuning.ladder("press_mm", 0.2, 0.9))
    results, best, _ = tuning.read(sheet, photographed(sheet, [2.5, 2.5, 2.5, 2.5, 2.5, 2.5, 0.8, 2.5]))
    assert best == 6


def test_a_photo_of_something_else_is_not_read():
    sheet = tuning.Sheet(tuning.ladder("press_mm", 0.2, 0.9))
    noise = (np.random.default_rng(1).random((3000, 2400)) > 0.995).astype(np.float32)
    results, best, match = tuning.read(sheet, noise)
    assert best is None and results == []


def test_hand_placed_page_is_found(page):
    seen = np.zeros((1400, 1700), dtype=np.float32)
    seen[530:530 + page.ink.shape[0], 700:700 + page.ink.shape[1]] = page.ink
    framed, match = verify.locate_anywhere(seen, page)
    assert match > 0.9
    report = verify.geometry(page, framed)
    assert abs(report.dx) < 0.3 and abs(report.dy) < 0.3


def test_blank_first_rows_do_not_shift_the_reading():
    # Rows that left no ink at all: without the anchor marks the sheet would be read some rows out.
    sheet = tuning.Sheet(tuning.ladder("pen_down_z", 0.9, 0.2))
    seen = photographed(sheet, [None] * 8)
    plan = sheet.plan()
    blank = simulate.render(sheet.anchors + [s for row in sheet.rows[3:] for s in row], plan.ink.shape, plan.pixels_per_mm, tip_mm=0.42)
    seen[:] = 0
    seen[420:420 + blank.shape[0], 310:310 + blank.shape[1]] = blank
    results, best, match = tuning.read(sheet, seen)
    assert [r.missing > 0.9 for r in results] == [True, True, True, False, False, False, False, False]
    assert best == 3


def test_anchors_are_written_first_and_firmest():
    from writemachine import legacy
    from writemachine.profile import Profile
    from writemachine.registration import FixedPlacement
    sheet = tuning.Sheet(tuning.ladder("pen_down_z", 0.9, 0.2))
    program = tuning.program(sheet, "old", FixedPlacement(origin=(25, 175)), Profile(), plotter=legacy.OldPlotter())
    downs = [l for l in program.lines if l.startswith("G1 Z0")]
    assert downs[0] == downs[1] == downs[2] == "G1 Z0.20 F600" and downs[3] == "G1 Z0.90 F600"


def test_a_turned_sheet_is_still_read_row_for_row():
    import cv2
    sheet = tuning.Sheet(tuning.ladder("press_mm", 0.2, 0.9))
    seen = photographed(sheet, [2.0, 2.0, None, None, None, None, None, None])
    turn = cv2.getRotationMatrix2D((1200, 1500), 2.0, 1.0)             # the paper lay two degrees askew
    seen = cv2.warpAffine(seen, turn, (seen.shape[1], seen.shape[0]))
    results, best, match = tuning.read(sheet, seen)
    assert best == 2 and match > 0.6
    assert results[0].late_starts > 0.3 and max(r.missing for r in results[2:]) < 0.03
