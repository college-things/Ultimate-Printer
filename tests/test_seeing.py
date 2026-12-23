"""The eyes, on small pictures drawn here: no photo of the real bed, no real writing."""
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

from writemachine import seeing

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools" / "seeing"))
import scenes                                            # noqa: E402
from evaluate import photograph                          # noqa: E402

KEYS = {"sees", "sure", "kind", "corners", "written", "turned", "same_as_before"}
K = 4


def shoot(seed, want, light=1.0, **fixed):
    """A drawn photo, a quarter of the phone's pixels, with its camera and the truth. Same daylight each time."""
    rng = np.random.default_rng(seed)
    scene = scenes.make(rng, [scenes.drawn_bed(np.random.default_rng(3))], [], K, want, easy=True, raw=True, **fixed)
    view = np.clip(scene.image * 215 * light + rng.normal(0, 1.5, scene.image.shape), 0, 255).astype(np.uint8)
    photo, camera = photograph(np.random.default_rng(5), view, K, 0.5)
    return photo, camera, scene.truth


PAGE = dict(size=(165.0, 204.0), facing=None, straps="two", turned=1.5, leaf=11, margin="right")


@pytest.fixture(scope="module")
def written():
    photo, camera, truth = shoot(23, "page", kind="squared", rows=0.5, **PAGE)
    return photo, camera, truth, seeing.look(photo, camera)


def test_the_answer_is_what_the_contract_says(written):
    seen = written[3]
    assert set(seen) == KEYS
    assert json.loads(json.dumps(seen)) == seen
    assert seen["sees"] == "page" and seen["kind"] == "squared" and seen["same_as_before"] is False
    assert 0.5 < seen["sure"] <= 1


def test_the_page_is_measured(written):
    _, _, truth, seen = written
    off = np.linalg.norm(np.array(seen["corners"]) - truth["corners"], axis=1)
    assert off.max() < 1.5
    assert abs(seen["turned"] - truth["turned"]) < 0.3
    assert abs(seen["written"] - truth["written"]) < 0.12
    assert abs(seen.detail.height - truth["height"]) < 1.5       # 1 mm is a third of a percent of the squares' size


def test_a_page_at_the_plates_edge_is_measured_less_well():
    """A bare strip of a few millimetres between a page's side and the plate's edge may be taken for paper."""
    photo, camera, truth = shoot(21, "page", kind="squared", rows=0.5, **PAGE)
    seen = seeing.look(photo, camera)
    assert seen["sees"] == "page" and np.linalg.norm(np.array(seen["corners"]) - truth["corners"], axis=1).max() < 4


def test_it_is_quick(written):
    photo, camera = written[:2]
    start = time.time()
    seeing.look(photo, camera)
    assert time.time() - start < 0.5


@pytest.mark.parametrize("kind", ["ruled", "plain"])
def test_other_paper(kind):
    photo, camera, truth = shoot(22, "page", kind=kind, rows=0.0, **PAGE | {"margin": None})
    seen = seeing.look(photo, camera)
    assert (seen["sees"], seen["kind"]) == ("page", kind)
    assert seen["written"] < 0.05


@pytest.mark.parametrize("seed", [31, 32, 33])
def test_an_empty_bed(seed):
    photo, camera, _ = shoot(seed, "empty")
    seen = seeing.look(photo, camera)
    assert seen["sees"] == "empty" and seen["corners"] is None and seen["kind"] is None


@pytest.mark.parametrize("seed", range(40, 46))
def test_a_hand_is_never_a_page(seed):
    photo, camera, truth = shoot(seed, "hand", kind="squared", rows=0.3)
    assert truth["sees"] == "hand"
    assert seeing.look(photo, camera)["sees"] in ("hand", "unsure")


def test_a_screen_shining_beside_the_bed_is_no_hand(written):
    photo, camera = written[0].copy(), written[1]
    corner = np.array([[240.0, 226], [262, 220], [262, 250], [238, 250]])
    at = cv2.perspectiveTransform(corner[None], np.linalg.inv(camera.to_bed))[0]
    cv2.fillPoly(photo, [np.round(at).astype(np.int32)], (250, 70, 60))
    assert seeing.look(photo, camera)["sees"] == "page"


def test_a_dark_room():
    photo, camera, _ = shoot(21, "page", light=0.03, kind="squared", rows=0.5, **PAGE)
    assert seeing.look(photo, camera)["sees"] == "dark"


def test_the_same_page_with_more_writing(written):
    before = written[0]
    after, camera, _ = shoot(21, "page", kind="squared", rows=0.8, **PAGE | {"turned": 2.3})
    assert seeing.look(after, camera, before)["same_as_before"] is True
    assert seeing.look(after, camera, written[3])["same_as_before"] is True      # the earlier answer does as well


def test_another_page(written):
    after, camera, _ = shoot(21, "page", kind="squared", rows=0.5, **PAGE | {"leaf": 12})
    seen = seeing.look(after, camera, written[0])
    assert seen["sees"] == "page" and seen["same_as_before"] is False


def test_a_full_page_is_not_taken_for_another_full_one():
    """Rows of any two pages lie over each other, so their overlap must not be enough."""
    sheets = [seeing.look(*shoot(21, "page", kind="ruled", rows=1.0, **PAGE | {"leaf": leaf})[:2]) for leaf in (31, 32, 33)]
    for i, a in enumerate(sheets):
        for j, b in enumerate(sheets):
            assert seeing._same(a.detail, b.detail, 0.0) is (i == j)


def test_a_page_that_was_blank_is_known_by_its_place():
    blank = shoot(21, "page", kind="squared", rows=0.0, **PAGE)
    assert seeing.look(blank[0], blank[1], blank[0])["same_as_before"] is True
    after, camera, _ = shoot(21, "page", kind="squared", rows=0.0, **PAGE | {"turned": -2.5})
    assert seeing.look(after, camera, blank[0])["same_as_before"] is False


@pytest.mark.parametrize("seed", range(50, 54))
def test_a_hand_smeared_by_a_long_exposure_is_never_a_page(seed):
    photo, camera, truth = shoot(seed, "hand", kind="squared", rows=0.3, moving=40.0)
    assert truth["sees"] == "hand"
    assert seeing.look(photo, camera)["sees"] in ("hand", "unsure")


def test_drawing_leaves_the_photo_alone(written):
    photo, camera, _, seen = written
    kept = photo.copy()
    picture = seeing.draw(photo, seen)
    assert picture.shape == photo.shape and np.array_equal(photo, kept) and not np.array_equal(picture, photo)
    again = seeing.draw(photo, json.loads(json.dumps(seen)), camera)             # what came through JSON can be drawn too
    assert not np.array_equal(again, photo)


def test_rows_between_lines_count_as_used():
    assert seeing.written_share([True, False, True, False, False, True, False]) == pytest.approx(4 / 7)
    assert seeing.written_share([]) == 0
