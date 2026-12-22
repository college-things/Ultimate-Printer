import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "cad"))
pen_head = pytest.importorskip("pen_head")


def test_pen_head_prints_as_one_piece_and_moves_freely():
    assert pen_head.check(pen_head.build()) == []


def test_pen_head_check_catches_a_block_that_rubs():
    parts = pen_head.build()
    parts["moving"] = parts["moving"].translate([-0.6, 0, 0])     # the lift tab now nearly touches the servo cradle
    assert any("mm from the fixed parts" in p for p in pen_head.check(parts))


def test_spring_force_is_in_a_pens_range():
    head = pen_head.PenHead()
    assert 0.5 < head.stiffness() * 0.6 < 2.0          # newtons at the default press
    assert head.stress(3.0) < 25                       # well under what PETG takes


def test_every_printed_part_is_one_piece_and_fits_the_k1():
    import parts
    for name, (count, part, lay_on, purpose) in parts.catalogue().items():
        assert parts.problems(name, part) == [], name
        assert count >= 1 and lay_on in "xyz"


def test_bores_are_open():
    import parts
    from common import rod
    clamp = parts.rod_clamp()
    assert (clamp ^ rod([0, -5, 14.0], [0, 1, 0], 30, 7.9)).volume() < 1e-6         # an 8 mm rod passes through
    socket = parts.rod_socket(False)
    assert (socket ^ rod([0, 10, 4.2], [0, 0, 1], 30, 7.9)).volume() < 1e-6        # and stands in the socket
    assert (socket ^ rod([0, 10, 0], [0, 0, 1], 3.5, 7.9)).volume() > 50           # on a floor
    mount = parts.motor_mount()
    assert (mount ^ rod([23.15, 0, -5], [0, 0, 1], 20, 22.0)).volume() < 1e-6      # the motor's boss


def test_machine_fits_together():
    import machine
    m = machine.Machine()
    failed = [text for ok, text in m.checks() if not ok]
    assert failed == []
    reused, total, share = m.reuse()
    assert share >= 0.5


def test_machine_checks_catch_the_offset_pen_and_short_rods():
    import machine
    assert any(not ok for ok, _ in machine.Machine(pen_from_carriage_centre=55.0, x_rod=500.0).checks())
    assert any(not ok and "X travel" in text for ok, text in machine.Machine(x_rod=436.0).checks())


def test_software_defaults_match_the_machine_model():
    import machine
    from writemachine.gcode import Machine as Limits
    from writemachine.pageturn import Notebook
    m = machine.Machine()
    assert Limits().x_max <= m.x_travel and Limits().y_max <= m.y_travel and Limits().z_max <= m.z_travel
    n = Notebook()
    assert n.page_width == m.page_width and n.page_height == m.page_height
    assert n.spine_x - n.page_width + m.margin >= 0 and n.spine_x + n.page_width - m.margin <= Limits().x_max
    assert n.top_y <= Limits().y_max


def test_sheet_corners_hold_a_notebook_sheet_inside_the_plate():
    import parts
    from common import box, size
    corner = parts.sheet_corner()
    assert size(corner)[2] < 1.5                                             # the pencil holder passes over it
    assert (corner ^ box(0, 40, 0, 40, 0.81, 5)).volume() < 1e-6             # nothing where the sheet lies
    assert (corner ^ box(0, 40, 0, 40, 0, 0.8)).volume() > 50                # and a lip over it
    assert 205 + 2 * -corner.bounding_box()[0] < 220
