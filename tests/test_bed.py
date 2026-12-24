"""The phone's view of the bed."""
import cv2
import numpy as np
import pytest

from writemachine import bed
from writemachine.registration import apply_homography


def test_the_camera_is_calibrated_by_scratches_while_a_notebook_covers_the_plate():
    rng = np.random.default_rng(5)
    plate = bed.Plate()
    empty = np.full((1600, 1200, 3), 90, np.uint8)
    corner = np.array([150.0, 450.0])                                   # of the plate on the photo; 4 px a mm
    cv2.rectangle(empty, (150, 450), (1030, 1330), (185, 190, 190), -1)
    for _ in range(900):
        a = corner + rng.uniform(8, 872, 2)
        b = np.clip(a + rng.normal(0, 14, 2), corner + 4, corner + 876)
        cv2.line(empty, tuple(a.astype(int)), tuple(b.astype(int)), tuple(int(v) for v in rng.integers(30, 160, 3)), int(rng.integers(1, 4)), cv2.LINE_AA)
    known, off = bed.calibrate_from_plate(empty)
    assert off < 0.4

    page = empty.copy()
    cv2.rectangle(page, (310, 520), (930, 1300), (250, 250, 250), -1)
    for k in range(310, 930, 20):
        cv2.line(page, (k, 520), (k, 1300), (220, 170, 150), 1)
    for k in range(520, 1300, 20):
        cv2.line(page, (310, k), (930, k), (220, 170, 150), 1)
    for knock in ([[0.9995, 0.012, 9.0], [-0.012, 0.9995, -14.0], [0, 0, 1]], [[0.995, 0.02, 24.0], [-0.02, 0.995, 34.0], [0, 0, 1]]):
        knock = np.array(knock)
        photo = cv2.convertScaleAbs(cv2.warpPerspective(page, knock, (1200, 1600), borderValue=(90, 90, 90)), alpha=0.7, beta=5)

        camera, miss = bed.calibrate_from_known(photo, empty, known)
        pixels = apply_homography(knock, apply_homography(np.linalg.inv(known.to_bed), plate.corners()))
        assert miss < 0.4 and np.linalg.norm(camera.machine(pixels) - plate.corners(), axis=1).max() < 0.4

    with pytest.raises(ValueError, match="too little"):
        bed.calibrate_from_known(np.full_like(empty, 128), empty, known)
