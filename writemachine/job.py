"""A whole job: text in, written pages out.

`prepare` needs no machine: it lays the text out with Inkwell, traces the strokes and saves previews.
`Session` runs the pages on the machine, photographing before and after each one. The session has been
exercised only against the dry-run driver; on real hardware every step still has to be proven.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path

import cv2
import numpy as np

from . import gcode, kinematics, pageturn, simulate, strokes as stroke_module, verify
from .plan import PagePlan
from .profile import Profile
from .registration import Camera, Mesh, Placement, apply_homography, page_to_machine_vector

ROOT = Path(__file__).resolve().parent.parent
INKPLAN = ROOT / "tools" / "inkplan" / "inkplan"


def run_inkplan(*arguments: str) -> str:
    if not INKPLAN.exists():
        raise FileNotFoundError(f"{INKPLAN} is not built: run tools/inkplan/build.sh")
    done = subprocess.run([str(INKPLAN), *arguments], capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(f"inkplan {arguments[0]} failed: {done.stderr.strip() or done.stdout.strip()}")
    return done.stdout.strip()


def plan_files(folder: str | Path) -> list[Path]:
    """The page plans in a folder, in page order (page1.json, page2.json, ...), leaving reports and strokes aside."""
    found = [p for p in Path(folder).glob("page*.json") if re.fullmatch(r"page\d+", p.stem)]
    return sorted(found, key=lambda p: int(p.stem[4:]))


def layout(text_path: str | Path, out: str | Path, pages: str = "grid-a,grid-e", hand: str = "handwriting", seed: int = 1,
           size: float = 1.0, check_words: bool = True) -> list[Path]:
    """Inkwell lays the text out. Returns the plan file of each page."""
    out = Path(out)
    arguments = ["plan", "--hand", hand, "--text", str(text_path), "--pages", pages, "--out", str(out), "--seed", str(seed), "--size", str(size)]
    if not check_words:
        arguments.append("--no-check")
    run_inkplan(*arguments)
    # Remember which page each plan was laid out on, so the machine can match cell numbering later.
    (out / "layout.json").write_text(json.dumps({"pages": pages.split(","), "hand": hand, "seed": seed, "size": size}, indent=2))
    return plan_files(out)


def layout_meshes(folder: str | Path, count: int) -> list[Mesh | None]:
    """The scanned grid behind each of `count` pages, where the layout used one. Inkwell takes the pages given
    to it in turn and starts again when they run out."""
    record = Path(folder) / "layout.json"
    if not record.exists():
        return [None] * count
    pages = json.loads(record.read_text())["pages"]
    meshes: list[Mesh | None] = []
    for name in pages:
        path = Path(name + ".json")
        meshes.append(Mesh.load(path) if "/" in name and path.exists() else None)
    return [meshes[i % len(meshes)] for i in range(count)]


@dataclass
class PageReport:
    page: int
    strokes: int
    seconds: float
    ink_mm: float
    recall: float
    precision: float
    weak_words: list[str] = field(default_factory=list)


def trace(plan_path: str | Path, profile: Profile, out: str | Path | None = None, weak_recall: float = 0.85):
    """Strokes and motion for one page, with a check that the pen's redrawing matches Inkwell's ink."""
    plan = PagePlan.load(plan_path)
    page_strokes = stroke_module.extract(plan)
    redrawn = simulate.render(page_strokes, plan.ink.shape, plan.pixels_per_mm, tip_mm=profile.tip_mm)
    score = simulate.fidelity(plan.ink, redrawn, plan.pixels_per_mm)
    weak = [w["text"] for w in simulate.per_word(plan, redrawn) if w["recall"] < weak_recall]
    motion = kinematics.plan_page(page_strokes, profile, seed=plan.index + 1)
    report = PageReport(plan.index + 1, len(page_strokes), motion.duration(profile), motion.ink_length(), score["recall"], score["precision"], weak)
    if out is not None:
        out = Path(out)
        out.mkdir(parents=True, exist_ok=True)
        name = f"page{plan.index + 1}"
        simulate.preview(plan, page_strokes, profile.tip_mm, str(out / f"{name}.pen.png"))
        simulate.preview(plan, page_strokes, profile.tip_mm, str(out / f"{name}.order.png"), order_colours=True)
        (out / f"{name}.strokes.json").write_text(json.dumps([
            {"word": s.word, "mark": s.is_mark, "closed": s.closed, "points": np.round(s.points, 3).tolist(),
             "width": np.round(s.width, 3).tolist()} for s in page_strokes]))
        (out / f"{name}.report.json").write_text(json.dumps(asdict(report), indent=2, ensure_ascii=False))
    return plan, page_strokes, motion, report


def unread_after_tracing(plan_path: str | Path, profile: Profile, out: str | Path) -> list[str]:
    """Words Inkwell's recogniser no longer reads once the pen has redrawn them. Tracing loses a little shape;
    this names the words that lost too much, so the page can be laid out again with another seed."""
    plan = PagePlan.load(plan_path)
    redrawn = simulate.render(stroke_module.extract(plan), plan.ink.shape, plan.pixels_per_mm, tip_mm=profile.tip_mm)
    out = Path(out)
    image = out / f"page{plan.index + 1}.redrawn.png"
    cv2.imwrite(str(image), (redrawn * 255).astype(np.uint8))
    return [w["text"] for w in verify.read_back(plan_path, image, out, INKPLAN)]


def best_layout(text_path: str | Path, out: str | Path, profile: Profile, tries: int, seed: int = 1, **layout_arguments) -> tuple[int, list[str]]:
    """Lays the text out `tries` times with different seeds (Inkwell then picks different samples of each word),
    reads every one back from the pen's redrawing, and keeps the one with the fewest unread words in `out`.
    Returns the seed kept and its unread words."""
    out = Path(out)
    results = []
    for attempt in range(tries):
        folder = out.parent / f"{out.name}.try{attempt + 1}"
        shutil.rmtree(folder, ignore_errors=True)
        plans = layout(text_path, folder, seed=seed + attempt, **layout_arguments)
        unread = [word for plan_path in plans for word in unread_after_tracing(plan_path, profile, folder)]
        results.append((len(unread), attempt, folder, unread))
        if not unread:
            break
    results.sort(key=lambda r: (r[0], r[1]))
    _, attempt, folder, unread = results[0]
    shutil.rmtree(out, ignore_errors=True)
    folder.rename(out)
    for _, _, other, _ in results[1:]:
        shutil.rmtree(other, ignore_errors=True)
    return seed + attempt, unread


def scan_variant(photo_path: str | Path, name: str, folder: str | Path, attempt: int = 0) -> None:
    """Inkwell's page scan. Its fit of the printed grid is sensitive to the exact picture: the same page cut a few
    pixels differently can come out with one side bent. `attempt` 0 scans the photo as it is; higher numbers trim a
    little off its edges, which gives a second and third opinion to choose between."""
    arguments = ["scan", "--photo", str(photo_path), "--name", name, "--out", str(folder)]
    if attempt:
        picture = cv2.imread(str(photo_path))
        if picture is not None:
            inset = 14 * attempt
            h, w = picture.shape[:2]
            arguments += ["--crop", f"{inset},{inset},{w - 2 * inset},{h - 2 * inset}"]
    run_inkplan(*arguments)


def scan_and_frame(photo_path: str | Path, plan: PagePlan, folder: str | Path, name: str = "seen", tries: int = 3):
    """Lays a photographed page's ink flat with Inkwell and lines it up with the plan. The photo is scanned up to
    `tries` times, each cut slightly differently (see `scan_variant`), and the scan in which the four quarters of
    the page agree best is kept. Returns (ink in the plan's frame, how it was lined up: 'grid', 'searched' or
    'not found')."""
    folder = Path(folder)
    kept = None
    for attempt in range(tries):
        scan_variant(photo_path, f"{name}.{attempt + 1}", folder, attempt)
        mesh = Mesh.load(folder / f"{name}.{attempt + 1}.json")
        raw = np.asarray(cv2.imread(str(folder / f"{name}.{attempt + 1}.ink.png"), cv2.IMREAD_GRAYSCALE), dtype=np.float32) / 255.0
        seen, how = verify.frame(raw, plan, mesh.u_range[0], mesh.v_range[0])
        if how == "not found":
            continue
        report = verify.geometry(plan, seen)
        # Sure of the match, and the quarters of the page tell the same story.
        quality = report.confidence - 0.2 * min(report.spread, 2.0)
        if kept is None or quality > kept[0]:
            kept = (quality, seen, how)
        if report.confidence > 0.7 and report.spread < 0.4:
            break
    return (kept[1], kept[2]) if kept else (np.zeros_like(plan.ink), "not found")


def cell_shift(plan_mesh: Mesh | None, seen: Mesh) -> tuple[float, float]:
    """Two scans of the same kind of page may number its cells from different places. Line them up by the
    red margin where there is one, otherwise by the page's edges."""
    if plan_mesh is None:
        return 0.0, 0.0
    if plan_mesh.margin_u is not None and seen.margin_u is not None:
        du = round(seen.margin_u - plan_mesh.margin_u)
    else:
        du = round(seen.u_range[0] - plan_mesh.u_range[0])
    return float(du), float(round(seen.v_range[0] - plan_mesh.v_range[0]))


@dataclass
class Session:
    """Writes prepared pages on the machine, one after another."""
    driver: object                       # Moonraker or DryRun
    camera: Camera
    profile: Profile
    profile_path: Path
    machine: gcode.Machine
    notebook: pageturn.Notebook
    work: Path
    start_side: str = "right"
    park: str = "PARK_FOR_PHOTO"
    learn: bool = True
    bed_z: float = 0.0                   # what FIND_PAPER reports on the bare bed plate
    surface_mm: float = 4.0              # paper height above the plate, used when the machine cannot report it
    log: list[dict] = field(default_factory=list)

    def _page_crop(self, side: str, photo_shape: tuple[int, int]) -> tuple[int, int, int, int]:
        """The part of the photo holding one page, from the notebook's place on the bed."""
        n = self.notebook
        x0, x1 = (n.spine_x, n.spine_x + n.page_width) if side == "right" else (n.spine_x - n.page_width, n.spine_x)
        corners = np.array([[x0, n.top_y], [x1, n.top_y], [x1, n.top_y - n.page_height], [x0, n.top_y - n.page_height]])
        # Bed millimetres back to photo pixels; a few millimetres of margin cover the paper's height.
        pixels = apply_homography(np.linalg.inv(self.camera.to_bed), corners)
        pad = 40
        left, top = np.floor(pixels.min(axis=0)).astype(int) - pad
        right, bottom = np.ceil(pixels.max(axis=0)).astype(int) + pad
        left, top = max(0, left), max(0, top)
        right, bottom = min(photo_shape[1], right), min(photo_shape[0], bottom)
        return int(left), int(top), int(right - left), int(bottom - top)

    def look(self, side: str, name: str) -> tuple[Mesh, Path]:
        """Photographs the spread and finds the grid of one page. Returns its mesh and its flat ink."""
        self.driver.gcode(self.park)
        photo_path = self.driver.snapshot(self.work / f"{name}.photo.jpg")
        photo = cv2.imread(str(photo_path))
        if photo is None:
            raise RuntimeError(f"could not read the photo {photo_path}")
        crop = self._page_crop(side, photo.shape[:2])
        run_inkplan("scan", "--photo", str(photo_path), "--crop", ",".join(map(str, crop)), "--name", name, "--out", str(self.work))
        return Mesh.load(self.work / f"{name}.json"), self.work / f"{name}.ink.png"

    def write(self, plan_path: Path, side: str, plan_mesh: Mesh | None = None) -> dict:
        plan, page_strokes, motion, report = trace(plan_path, self.profile, self.work)
        name = f"page{plan.index + 1}"
        mesh, _ = self.look(side, f"{name}.before")
        if (mesh.writing_coverage or 0) > 0.004:
            raise RuntimeError(f"{name}: the page to write on is not blank")
        # Touch the page with the pen so Klipper knows this page's height, then read that height back for the camera's sums.
        n = self.notebook
        middle_x = n.spine_x + (0.5 if side == "right" else -0.5) * n.page_width
        self.driver.gcode(f"FIND_PAPER X={middle_x:.1f} Y={n.top_y - n.page_height / 2:.1f}")
        paper_z = self.driver.paper_z()
        surface = (paper_z - self.bed_z) if paper_z is not None else self.surface_mm
        placement = Placement(plan, mesh, self.camera, surface_mm=surface,
                              offset=(self.profile.offset_x, self.profile.offset_y), cell_shift=cell_shift(plan_mesh, mesh))
        program = gcode.write_page(motion, placement, self.profile, self.machine, title=name)
        self.driver.run_file(f"{name}.gcode", program.text(), limit_s=program.seconds * 3 + 300)

        seen_mesh, seen_ink_path = self.look(side, f"{name}.after")
        seen = np.asarray(cv2.imread(str(seen_ink_path), cv2.IMREAD_GRAYSCALE), dtype=np.float32) / 255.0
        # The second scan may number the page's cells differently from the first.
        shift = np.array(placement.cell_shift) + np.array(cell_shift(mesh, seen_mesh))
        seen, _ = verify.locate(seen, plan, seen_mesh.u_range[0] - shift[0], seen_mesh.v_range[0] - shift[1])
        geometry_report = verify.geometry(plan, seen)
        ink_report = verify.ink(plan, page_strokes, seen, shift_mm=(geometry_report.dx, geometry_report.dy))
        centre = (plan.size_mm[0] / 2, plan.size_mm[1] / 2)
        machine_error = page_to_machine_vector(placement, centre, (geometry_report.dx, geometry_report.dy))
        changes = verify.advise(self.profile, geometry_report, ink_report, machine_error=machine_error)
        if self.learn and changes:
            self.profile.change(f"{name}: camera check", **changes)
            self.profile.save(self.profile_path)
        entry = {"page": plan.index + 1, "side": side, "report": asdict(report), "geometry": asdict(geometry_report),
                 "ink": asdict(ink_report), "changes": changes, "written_coverage": seen_mesh.writing_coverage}
        self.log.append(entry)
        (self.work / "session.json").write_text(json.dumps(self.log, indent=2, ensure_ascii=False))
        return entry

    def turn(self, expected_written: float) -> None:
        """Turns one page and checks the new spread. Tries again or turns back as the check says; stops after two failures."""
        attempts = 0
        forward = True
        while True:
            attempts += 1
            self.driver.run_file("turn.gcode", pageturn.turn(self.notebook, self.machine, forward=forward).text(), limit_s=120)
            left, _ = self.look("left", f"turn{len(self.log)}.{attempts}.left")
            right, _ = self.look("right", f"turn{len(self.log)}.{attempts}.right")
            verdict = pageturn.check(left.writing_coverage or 0.0, right.writing_coverage or 0.0, expected_written, attempts)
            self.log.append({"turn": attempts, "verdict": asdict(verdict)})
            if verdict.ok:
                return
            if verdict.action == "stop":
                raise RuntimeError(f"page turn: {verdict.reason}")
            forward = verdict.action != "turn_back"

    def run(self, plan_paths: list[Path], plan_meshes: list[Mesh | None] | None = None) -> None:
        """`plan_meshes` holds, for each page, the scanned grid it was laid out on (None for a gallery page)."""
        side = self.start_side
        for number, plan_path in enumerate(plan_paths):
            entry = self.write(plan_path, side, plan_meshes[number] if plan_meshes else None)
            if side == "right":
                if plan_path != plan_paths[-1]:
                    self.turn(entry.get("written_coverage") or 0.01)
                side = "left"
            else:
                side = "right"
