import numpy as np
import pytest

from writemachine import gcode, kinematics, strokes
from writemachine.profile import Profile
from writemachine.registration import FixedPlacement
from writemachine.strokes import Stroke


def bend():
    """A straight run, a tight turn, another straight run."""
    arc = np.column_stack([20 + 1.0 * np.sin(np.linspace(0, np.pi, 30)), 1.0 - 1.0 * np.cos(np.linspace(0, np.pi, 30))])
    points = np.vstack([np.column_stack([np.linspace(0, 20, 60), np.zeros(60)]), arc, np.column_stack([np.linspace(20, 0, 60), np.full(60, 2.0)])])
    return Stroke(points, np.full(len(points), 0.42))


def test_slow_in_turns_fast_on_straights():
    profile = Profile()
    planned = kinematics.plan_stroke(bend(), profile)
    x = planned.points[:, 0]
    assert planned.speed[(x > 5) & (x < 15)].max() == pytest.approx(profile.draw_speed)
    assert planned.speed[x > 20.5].max() < profile.draw_speed * 0.6
    assert planned.speed.min() >= 1.0


def test_never_asks_for_more_than_the_machine_can_accelerate():
    profile = Profile()
    planned = kinematics.plan_stroke(bend(), profile)
    steps = np.linalg.norm(np.diff(planned.points, axis=0), axis=1)
    body = slice(planned.down_at, planned.up_at)
    gained = np.diff(planned.speed ** 2)[body] / (2 * np.maximum(steps[body], 1e-9))
    assert np.abs(gained).max() <= profile.accel * 1.01


def test_lands_before_the_stroke_and_lifts_before_its_end():
    profile = Profile()
    stroke = bend()
    planned = kinematics.plan_stroke(stroke, profile)
    assert planned.down_at == 1
    assert np.linalg.norm(planned.points[0] - stroke.points[0]) == pytest.approx(profile.land_lead_mm, abs=0.05)
    assert np.allclose(planned.points[1], stroke.points[0])
    tail = np.linalg.norm(planned.points[planned.up_at - 1] - stroke.points[-1])
    assert tail <= profile.lift_tail_mm + 0.25
    assert np.linalg.norm(planned.points[-1] - stroke.points[-1]) == pytest.approx(profile.follow_mm, abs=0.05)


def test_page_program_round_trip(page):
    profile = Profile()
    found = strokes.extract(page)
    motion = kinematics.plan_page(found, profile)
    machine = gcode.Machine()
    program = gcode.write_page(motion, FixedPlacement(origin=(100, 150)), profile, machine)
    moves = gcode.parse(program.text())
    down = np.array([[m["x"], m["y"]] for m in moves if m["pen"]])
    # Every stroke point is written by some pen-down move, in machine coordinates.
    placer = FixedPlacement(origin=(100, 150))
    for stroke in found:
        target = placer.machine(stroke.points)
        distance = np.min(np.linalg.norm(target[:, None, :] - down[None, :, :], axis=2), axis=1)
        assert distance.max() < 0.75
    z = [m["z"] for m in moves if m["pen"]]
    assert max(z) < machine.z_contact and min(z) > machine.z_contact - 1.0
    assert program.text().count("PEN_DOWN") == len(found)
    assert program.seconds > 0


def test_refuses_a_page_off_the_bed(page):
    profile = Profile()
    motion = kinematics.plan_page(strokes.extract(page), profile)
    with pytest.raises(gcode.OutOfReach):
        gcode.write_page(motion, FixedPlacement(origin=(390, 150)), profile, gcode.Machine())


def test_pauses_between_words_not_inside_them(page):
    motion = kinematics.plan_page(strokes.extract(page), Profile())
    words = [p.word for p in motion.passes]
    for previous, current, planned in zip(words, words[1:], motion.passes[1:]):
        assert (planned.pause_before > 0) == (previous != current)
