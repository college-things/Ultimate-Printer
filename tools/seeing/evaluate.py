"""How well `writemachine.seeing.look` does on made-up photos it was not trained on.

    python tools/seeing/evaluate.py --beds beds --use z45,homed --hands hands_test.npz --count 300

Prints the confusion table of `sees`, the corners' error, and what else can be counted. `beds` is as in train.py, but
from other photos; the hands are other hands. With --over DIR the pages are real photos of the bed kept outside the
repository (photo.jpg and camera.json in each folder), and only the hands are pasted in.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent.parent)]
import classical
import scenes
from writemachine import seeing
from writemachine.registration import Camera, fit_homography

K = 5
WANTED = ["empty"] * 4 + ["page"] * 8 + ["hand"] * 8 + ["dark"] * 1 + ["cover"] * 1
_stock: dict = {}


def photograph(rng, view: np.ndarray, k: float, scale: float = 1.0) -> tuple[np.ndarray, Camera]:
    """The bed view as a 3024 x 4032 photo, or a smaller one, from a camera hung a little askew."""
    plate = np.array([[14, 3], [234, 3], [234, 223], [14, 223]], float)
    seen = np.array([[330, 1190], [2775, 1190], [2800, 3625], [335, 3650]], float) + rng.normal(0, 18, (4, 2)) + rng.normal(0, 25, 2)
    h = fit_homography((seen + 0.5) * scale - 0.5, plate)
    to_view = np.array([[k, 0, -scenes.X0 * k - 0.5], [0, k, -scenes.Y0 * k - 0.5], [0, 0, 1.0]])
    photo = cv2.warpPerspective(view, np.linalg.inv(to_view @ h), (int(3024 * scale), int(4032 * scale)), flags=cv2.INTER_LINEAR)
    return photo, Camera(h, height_mm=scenes.LENS, centre=tuple(scenes.CENTRE))


def stock(a) -> dict:
    if not _stock:
        packed = np.load(a["hands"])
        _stock.update(hands=[packed[k] for k in packed.files], beds=[dict(np.load(Path(a["beds"]) / f"{n}.npz")) for n in a["use"].split(",")])
    return _stock


def one(job) -> dict:
    a, i = job
    cv2.setNumThreads(1)
    if a["model"]:
        seeing.MODEL = Path(a["model"])
    s, rng = stock(a), np.random.default_rng([a["seed"], i])
    if a["over"]:
        folders = sorted(p.parent for p in Path(a["over"]).glob("*/photo.jpg"))
        folder = folders[i % len(folders)]
        photo, camera = cv2.imread(str(folder / "photo.jpg")), Camera.load(folder / "camera.json")
        photo, truth = with_hand(rng, photo, camera, s["hands"], a["moving"])
    else:
        scene = scenes.make(rng, s["beds"], s["hands"], K, "hand" if a["moving"] else WANTED[i % len(WANTED)], **({"moving": a["moving"]} if a["moving"] else {}))
        photo, camera = photograph(rng, scene.image, K)
        truth = scene.truth
    start = time.time()
    seen = (classical if a["classical"] else seeing).look(photo, camera)
    took = time.time() - start
    result = {"i": i, "truth": truth["sees"], "sees": seen["sees"], "sure": seen["sure"], "took": took, "why": seen.detail.why, "kind": truth.get("kind"), "seen_kind": seen["kind"],
              "hand_mm2": truth.get("hand_mm2")}
    if truth.get("apparent") and seen["sees"] == "page":
        result.update(edge=np.linalg.norm(np.array(truth["apparent"]) - seen.detail.outline, axis=1).tolist(),
                      corner=np.linalg.norm(np.array(truth["corners"]) - np.array(seen["corners"]), axis=1).tolist(),
                      turned=seen["turned"] - truth["turned"], written=(truth["written"], seen["written"]), height=(truth["height"], seen.detail.height))
    if a["save"] and (seen["sees"] != truth["sees"] or a["all"]):
        Path(a["save"]).mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(Path(a["save"]) / f"{i:04d}_{truth['sees']}_{seen['sees']}.jpg"), cv2.resize(seeing.draw(photo, seen), (756, 1008), interpolation=cv2.INTER_AREA))
    return result


def pair(job) -> dict:
    """Two photos: the same page again, moved a little and with more writing, or another page."""
    a, i = job
    cv2.setNumThreads(1)
    if a["model"]:
        seeing.MODEL = Path(a["model"])
    s, rng = stock(a), np.random.default_rng([a["seed"], 1, i])
    same, first = i % 2 == 0, float(rng.choice([0.15, 0.4, 0.7]))
    fixed = dict(kind=str(rng.choice(["squared", "squared", "ruled", "plain"])), size=(float(rng.uniform(150, 172)), float(rng.uniform(195, 208))),
                 margin=[None, "left", "right"][rng.integers(3)], facing=["left", "right", None][rng.integers(3)], straps="two", turned=float(rng.normal(0, 1.5)))
    leaf = int(rng.integers(1 << 30))
    pictures = []
    for rows, number in ((first, leaf), (min(1.0, first + float(rng.choice([0, 0.3]))), leaf) if same else (float(rng.choice([0, 0.2, 0.6])), leaf + 1)):
        fixed["turned"] += float(rng.normal(0, 0.7))
        state = np.random.default_rng([a["seed"], 2, i, len(pictures)])
        scene = scenes.make(state, s["beds"], s["hands"], K, "page", rows=rows, leaf=number, **fixed)
        pictures.append(photograph(np.random.default_rng([a["seed"], 3, i]), scene.image, K))
    then = seeing.look(*pictures[0])
    now = seeing.look(*pictures[1], before=then)
    return {"i": i, "same": same, "said": now["same_as_before"], "sees": (then["sees"], now["sees"]), "rows": first}


def with_hand(rng, photo, camera, hands, moving=0.0) -> tuple[np.ndarray, dict]:
    """A real photo of the bed with a hand laid over it, in the photo's own light."""
    fine = cv2.warpPerspective(photo, np.array([[K, 0, -scenes.X0 * K - 0.5], [0, K, -scenes.Y0 * K - 0.5], [0, 0, 1.0]]) @ camera.to_bed, (scenes.SIZE * K,) * 2, flags=cv2.INTER_LINEAR)
    image = fine.astype(np.float32) / 255
    labels = np.zeros(image.shape[:2], np.uint8)
    light = np.ones_like(image) * np.percentile(image[200:-200, 200:-200], 85, axis=(0, 1)).astype(np.float32)
    area = 0
    while area < 150:
        labels[:], image[:] = 0, fine.astype(np.float32) / 255
        side = rng.choice(["front", "left", "right"], p=[0.5, 0.25, 0.25])
        deep = rng.uniform(-45, 110)
        at, toward = {"front": ([rng.uniform(5, 245), 223 - deep], [rng.normal(0, 0.5), -1]), "left": ([14 + deep, rng.uniform(20, 230)], [1, rng.normal(-0.3, 0.5)]),
                      "right": ([234 - deep, rng.uniform(20, 230)], [-1, rng.normal(-0.3, 0.5)])}[side]
        scenes._hand(rng, image, labels, K, light, hands, np.array(at, float), toward, moving or None)
        area = (labels[35 * K:255 * K, 38 * K:258 * K] == scenes.HAND).sum() / K ** 2
    image = np.clip(image * 255 + rng.normal(0, 2, image.shape), 0, 255).astype(np.uint8)
    to_view = np.array([[K, 0, -scenes.X0 * K - 0.5], [0, K, -scenes.Y0 * K - 0.5], [0, 0, 1.0]]) @ camera.to_bed
    return cv2.warpPerspective(image, np.linalg.inv(to_view), (photo.shape[1], photo.shape[0]), flags=cv2.INTER_LINEAR), {"sees": "hand", "hand_mm2": float(area)}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--beds", required=True); p.add_argument("--use", required=True); p.add_argument("--hands", required=True); p.add_argument("--over", default="")
    p.add_argument("--count", type=int, default=220); p.add_argument("--seed", type=int, default=7); p.add_argument("--workers", type=int, default=3)
    p.add_argument("--model", default=""); p.add_argument("--save", default="", help="folder for pictures of the mistakes"); p.add_argument("--all", action="store_true")
    p.add_argument("--moving", type=float, default=0.0, help="only hands, each smeared over so many mm, as in a long exposure")
    p.add_argument("--json", default=""); p.add_argument("--classical", action="store_true"); p.add_argument("--pairs", action="store_true", help="photos two by two: the same page or another")
    a = vars(p.parse_args())
    if a["pairs"]:
        with ProcessPoolExecutor(a["workers"]) as pool:
            results = list(pool.map(pair, [(a, i) for i in range(a["count"])], chunksize=4))
        both = [r for r in results if r["sees"] == ("page", "page")]
        print(f"{len(both)} of {len(results)} pairs where both photos show a page")
        for same in (True, False):
            mine = [r for r in both if r["same"] == same]
            print("the same page" if same else "another page ", len(mine), "called the same", sum(r["said"] for r in mine), "wrong:", [r["i"] for r in mine if r["said"] != same])
        return
    with ProcessPoolExecutor(a["workers"]) as pool:
        results = list(pool.map(one, [(a, i) for i in range(a["count"])], chunksize=4))
    if a["json"]:
        Path(a["json"]).write_text(json.dumps(results))
    names = ["empty", "page", "hand", "dark", "unsure"]
    table = Counter((r["truth"], r["sees"]) for r in results)
    print("truth \\ seen " + "".join(f"{n:>8}" for n in names))
    for t in names:
        print(f"{t:12s} " + "".join(f"{table[t, n]:8d}" for n in names))
    good = [r for r in results if "edge" in r]
    if good:
        edge, corner = np.array([r["edge"] for r in good]), np.array([r["corner"] for r in good])
        print(f"pages found {len(good)}; corners on the photo: median {np.median(edge):.2f}, 95% {np.percentile(edge, 95):.2f}, worst {edge.max():.2f} mm")
        for kind in ("squared", "ruled", "plain"):
            mine = np.array([r["kind"] == kind for r in good])
            if mine.any():
                print(f"  {kind:8s} n {mine.sum():3d}, kind right {np.mean([r['seen_kind'] == kind for r in good if r['kind'] == kind]):.2f}, corners on the bed median {np.median(corner[mine]):.2f}, 95% {np.percentile(corner[mine], 95):.2f} mm")
        turned = np.abs([r["turned"] for r in good]); written = np.array([r["written"] for r in good])
        print(f"turned off by median {np.median(turned):.2f}, worst {turned.max():.2f} degrees; written off by median {np.median(np.abs(np.diff(written))):.3f}, 90% {np.percentile(np.abs(np.diff(written)), 90):.3f}")
        height = np.array([[r["height"][0], r["height"][1]] for r in good if r["height"][1] is not None and r["kind"] == "squared"])
        if len(height):
            print(f"height of squared pages off by median {np.median(np.abs(np.diff(height))):.2f} mm")
    print(f"time {np.median([r['took'] for r in results]):.2f} s on one thread")


if __name__ == "__main__":
    main()
