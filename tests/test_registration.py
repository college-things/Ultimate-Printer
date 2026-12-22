import cv2
import numpy as np

from writemachine import registration
from writemachine.registration import Camera, Mesh, Placement

# A camera looking down a little askew: bed millimetres to photo pixels.
TRUE = np.array([[5.2, 0.15, 180.0], [-0.1, -5.1, 1450.0], [0.00002, 0.00001, 1.0]])


def photo_of(dots, size=(1600, 2300)):
    photo = np.full((*size, 3), 235, dtype=np.uint8)
    for x, y in registration.apply_homography(TRUE, dots):
        cv2.circle(photo, (int(round(x * 8)), int(round(y * 8))), 4 * 8, (40, 30, 30), -1, cv2.LINE_AA, 3)
    return photo


def test_homography_is_recovered():
    source = np.random.default_rng(1).uniform(0, 300, (20, 2))
    fitted = registration.fit_homography(source, registration.apply_homography(TRUE, source))
    assert np.allclose(fitted, TRUE / TRUE[2, 2], atol=1e-6)


def test_calibration_from_a_photo_of_dots():
    dots = registration.calibration_dots()
    camera, error = registration.calibrate(photo_of(np.vstack([dots, registration.key_dot()])))
    assert error < 0.1
    probe = np.array([[200.0, 100.0], [60.0, 180.0]])
    seen = camera.machine(registration.apply_homography(TRUE, probe))
    assert np.abs(seen - probe).max() < 0.15


def test_text_lands_on_the_grid_of_a_crooked_page(page):
    # The page lies on the bed turned by 3 degrees with its cell (1, 8) at bed (190, 205).
    angle = np.radians(3)
    def cell_to_bed(cells):
        local = (np.asarray(cells, float) - [1, 8]) * 5.0 * [1, -1]
        turn = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
        return local @ turn.T + [190, 205]
    cells = np.array([[u, v] for u in range(1, 34, 2) for v in range(8, 48, 2)], float)
    mesh = Mesh.fit(cells, registration.apply_homography(TRUE, cell_to_bed(cells)), 2300, 1600)
    camera = Camera(np.linalg.inv(TRUE) / np.linalg.inv(TRUE)[2, 2])
    placement = Placement(page, mesh, camera)
    points = np.array([[0.0, 0.0], [25.0, 10.0], [140.0, 190.0]])
    assert np.abs(placement.machine(points) - cell_to_bed(page.to_cells(points))).max() < 0.05


def test_paper_above_the_bed_is_seen_smaller():
    camera = Camera(np.eye(3), height_mm=400, centre=(100.0, 100.0))
    assert np.allclose(camera.machine(np.array([[300.0, 100.0]]), surface_mm=8.0), [[296.0, 100.0]])


def test_calibration_needs_the_key_dot():
    import pytest
    with pytest.raises(ValueError):
        registration.calibrate(photo_of(registration.calibration_dots()))


def test_an_error_seen_on_the_page_is_turned_into_machine_axes():
    from writemachine.registration import FixedPlacement, page_to_machine_vector
    square = FixedPlacement(origin=(20, 200))                      # page y runs against the bed's Y
    assert np.allclose(page_to_machine_vector(square, (50, 50), (0.5, 0.3)), (0.5, -0.3))
    quarter = FixedPlacement(origin=(20, 200), angle_degrees=90, flip_y=False)
    assert np.allclose(page_to_machine_vector(quarter, (50, 50), (0.5, 0.0)), (0.0, 0.5), atol=1e-9)
