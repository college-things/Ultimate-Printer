"""The head's height from a photo: a made-up head over a made-up bed, seen by a camera above."""
import cv2
import numpy as np
import pytest

from writemachine import height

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
