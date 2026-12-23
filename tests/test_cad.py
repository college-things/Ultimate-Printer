import sys
import numpy as np
import pytest
from pathlib import Path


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


@pytest.mark.parametrize("sheets", [22, 40, 60, 90])
def test_notebook_strap_hooks_on_the_plate_and_lies_low(sheets):
    import parts
    from common import box, size
    relaxed, marks = parts.STRAPS[sheets]
    strap = parts.notebook_strap(relaxed, marks)
    assert len(strap.decompose()) == 1
    # Tight on its notebook, but not so tight that it cannot be pulled over the edge.
    way = 206.4 + 2 * np.hypot(6.8, 0.5 + 0.1 * sheets)
    assert 0.005 < way / relaxed - 1 < 0.02 and (way + 4.5) / relaxed - 1 < 0.04
    # Outline is in X and Y, the width in Z. Nothing where the plate (3 mm) and the paper are:
    assert (strap ^ box(4.6, relaxed - 4.6, -3.0, -0.01, -1, 9)).volume() < 1e-6
    # but something under the plate at both ends, and only 1.2 mm above the paper for the pencil to pass over.
    for x0, x1 in ((0.1, 4.4), (relaxed - 4.4, relaxed - 0.1)):
        assert (strap ^ box(x0, x1, -7, -3.0, 0, 8)).volume() > 20
    assert strap.bounding_box()[4] <= 1.21
    assert size(strap)[0] < 311 - 60                                         # printed across the K1's bed


def test_floating_holder_moves_freely_and_fits_the_carriage():
    import float_holder
    p = float_holder.FloatHolder()
    assert float_holder.check(float_holder.build(p), p) == []
    # With Z at its switch the holder's lower face is 30 mm above the plate; the coins' pocket hangs over the notebook.
    from common import box
    over_page = float_holder.whole(float_holder.build(p)) ^ box(-60, p.pencil[0] - 8, -30, 30, -40, 10)
    assert over_page.bounding_box()[2] + 30 > 9
    assert p.stiffness() < 0.3 and p.strain() < 0.006                        # the coins press, not the leaves


def test_the_head_is_not_its_own_mirror_image():
    """Seen from the front with Z up the X switch's arm is on the right, as on the holder that is on the machine."""
    import float_holder
    head = float_holder.printable(float_holder.build())
    right, back, up = np.eye(3)
    from common import box
    assert np.dot(np.cross(right, back), up) == 1                            # the frame an STL is read in
    arm = head ^ box(20, 60, 0, 12, -7.1, -5.4)                              # behind the front parts, Y to the back
    assert arm.volume() > 90
    assert (head ^ box(-60, -20, 5, 12, -7.1, -5.4)).volume() == 0
    holes = [(head ^ box(x - 1, x + 1, 7.6, 12.4, z - 1, z + 1)).volume() for x, z in float_holder.SCREWS]
    assert holes == [0, 0, 0]


def test_parts_are_turned_for_printing_not_mirrored():
    from common import TURNS
    for axis, turn in TURNS.items():
        assert np.linalg.det(np.array(turn, float)) == pytest.approx(1), axis
        up = np.array(turn, float) @ np.eye(3)["xyz".index(axis[-1])]
        np.testing.assert_allclose(up, [0, 0, -1 if axis[0] == "-" else 1])
