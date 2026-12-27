"""The head's height from a photo: a made-up head over a made-up bed, seen by a camera above."""
import cv2
import numpy as np
import pytest

from writemachine import bed, height, station
from writemachine.registration import Camera

W, H, CAMERA = 1512, 2016, 400.0


def _grain(seed, fine):
    noise = np.random.default_rng(seed).normal(size=(H, W)).astype(np.float32)
    noise = cv2.GaussianBlur(noise, (0, 0), fine)
    return np.uint8(np.clip(128 + 45 * noise / noise.std(), 0, 255))


BED, HEAD = _grain(1, 5), _grain(2, 9)


def photo(mm, aside=0.0, bed=0.0):
    """The head this much higher than when its height was known."""
    zoom = CAMERA / (CAMERA - mm)
    middle = np.array([W / 2, H / 2])
    head = cv2.warpAffine(HEAD, np.float32([[zoom, 0, middle[0] * (1 - zoom) + aside], [0, zoom, middle[1] * (1 - zoom)]]), (W, H))
    out = cv2.warpAffine(BED, np.float32([[1, 0, bed], [0, 1, 0]]), (W, H))
    out[:int(0.45 * H), int(0.62 * W):] = head[:int(0.45 * H), int(0.62 * W):]
    return cv2.cvtColor(out, cv2.COLOR_GRAY2BGR)


@pytest.mark.parametrize("off", [-5.0, 0.0, 0.7, 2.9, 8.0, 15.0])
def test_a_head_is_brought_down_to_the_height_of_the_photo(off):
    at = [off]
    lowered = height.lower_to_known(photo(0), lambda: photo(at[0]), lambda mm: at.__setitem__(0, at[0] - mm))
    assert abs(at[0]) < 0.2 and lowered == pytest.approx(off - at[0])


def test_what_does_not_look_like_the_head_is_not_measured():
    went = []
    with pytest.raises(ValueError, match="not seen well"):
        height.lower_to_known(photo(0), lambda: cv2.cvtColor(BED, cv2.COLOR_GRAY2BGR), went.append)
    with pytest.raises(ValueError, match="phone or the bed"):
        height.lower_to_known(photo(0), lambda: photo(2, bed=15), went.append)
    assert went == []


def test_a_head_that_does_not_go_down_or_stands_aside_is_given_up():
    with pytest.raises(ValueError, match="cannot be told"):
        height.lower_to_known(photo(0), lambda: photo(4), lambda mm: None)
    at, went = [2.0], []
    with pytest.raises(ValueError, match="height"):
        height.lower_to_known(photo(0), lambda: photo(at[0], aside=10), lambda mm: (went.append(mm), at.__setitem__(0, at[0] - mm)))
    assert sum(went) <= height.MOST


LENS = np.array([0.36 * W, 0.42 * H])


def slipped(mm, slip=(0.0, 0.0), more=(0.0, 0.0)):
    """The same head after the phone went aside: the plate moved in the photo by `slip` pixels, the head by `more` besides."""
    rise = CAMERA - height.HEAD
    zoom = rise / (rise - mm)
    aside = np.array(slip) + more + LENS * (1 - zoom)
    head = cv2.warpAffine(HEAD, np.float32([[zoom, 0, aside[0]], [0, zoom, aside[1]]]), (W, H))
    out = cv2.warpAffine(BED, np.float32([[1, 0, slip[0]], [0, 1, slip[1]]]), (W, H))
    out[:int(0.45 * H), int(0.62 * W):] = head[:int(0.45 * H), int(0.62 * W):]
    return cv2.cvtColor(out, cv2.COLOR_GRAY2BGR)


def lens():
    to_bed = np.diag([0.2, 0.2, 1.0])
    return Camera(to_bed, CAMERA, tuple(LENS * 0.2))


@pytest.mark.parametrize("off", [-3.0, 0.0, 2.0, 6.0])
def test_the_height_is_told_though_the_phone_has_slipped(off):
    at = [off]
    look = lambda: slipped(at[0], (6.0, 4.0), (3.0, -2.0))
    with pytest.raises(ValueError, match="phone or the bed"):
        height.shifts(slipped(0), look())
    moved = height.lower_over_a_slip(slipped(0), lens(), look, lambda mm: at.__setitem__(0, at[0] - mm))
    assert abs(at[0]) < 0.5 and moved == pytest.approx(off - at[0])


def test_a_bed_that_is_another_one_gives_no_height():
    went = []
    with pytest.raises(ValueError, match="phone or the bed"):
        height.lower_over_a_slip(slipped(0), lens(), lambda: cv2.cvtColor(_grain(7, 5), cv2.COLOR_GRAY2BGR), went.append)
    assert went == []


@pytest.mark.parametrize("slip", [(6.0, 4.0), (-26.0, -6.0)])   # a mm, and the 5 mm it was found aside by one day
def test_the_map_of_the_bed_follows_the_phone(slip):
    camera, went = bed.follow(slipped(0), slipped(0, slip), lens())
    spot = np.array([[300.0, 900.0], [1200.0, 1700.0]])
    assert np.abs(camera.machine(spot + slip) - lens().machine(spot)).max() < 0.05
    assert went == pytest.approx(np.hypot(*slip), abs=0.3)


def test_a_phone_that_slipped_did_not_move_the_notebook():
    before, after = slipped(0), slipped(0, (9.0, 5.0))
    assert station.moved(before, after, lens()) < 0.15    # 2 mm in the photo
    assert np.abs(station.laid_over(before, after)[900:1500, 300:900].astype(float) - before[900:1500, 300:900]).mean() < 4
    assert station.laid_over(before, before) is before    # as sharp as it was


def test_a_notebook_that_moved_is_noticed_though_the_phone_slipped_too():
    after = slipped(0, (9.0, 5.0))
    left, right, top, bottom = int(0.25 * W), int(0.8 * W), int(0.3 * H), int(0.8 * H)
    after[top:bottom, left:right] = np.roll(after, 8, axis=0)[top:bottom, left:right]
    assert station.moved(slipped(0), after, lens()) > 1
