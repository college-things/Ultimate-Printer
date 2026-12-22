"""The pen head, as one printed part.

    .venv/bin/python cad/pen_head.py            writes cad/out/pen_head.stl and a preview picture

A back plate bolts to the X carriage. A fixed block on it carries two flat leaves; a moving block hangs on
their far ends, so it can only go straight up and down, with no slide to buy and no play. The pen sits in
the moving block, leaning like a hand holds it. A small servo in the cradle lifts the block with its horn.

Axes: X to the right along the beam, Y out towards the front, Z up. Millimetres.
Print in PETG, plate flat on the bed (the part as modelled lies on its back: Y is the print's Z), 4 walls,
40 % infill. The leaves then print as walls along their length, which is how they are strongest.

Every dimension is a parameter. The defaults suit an SG90 servo and a pen 11 mm across; measure yours.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from manifold3d import Manifold

from common import box, rod


@dataclass
class PenHead:
    pen_diameter: float = 11.0       # MEASURE the barrel where it will be clamped
    pen_fit: float = 0.25            # clearance on the bore
    pen_lean: float = 30.0           # degrees from upright: 30 is a pen at 60 degrees to the paper
    leaf_thickness: float = 1.0      # stiffness goes with its cube: 1.0 gives about 1.5 N per mm of press in PETG
    leaf_length: float = 32.0
    leaf_width: float = 12.0
    leaf_spacing: float = 31.0       # between the two leaves, centre to centre
    servo_body: tuple[float, float, float] = (22.7, 12.4, 15.5)   # SG90: length, width, depth up to its ears
    servo_shaft_from_end: float = 6.2
    plate: tuple[float, float] = (40.0, 52.0)                     # width, height of the back plate
    plate_thickness: float = 4.0
    bolt: float = 3.4                # M3 clearance

    def stiffness(self, modulus: float = 2000.0) -> float:
        """Newtons per millimetre of the two leaves together (modulus in MPa; about 2000 for PETG)."""
        return 2 * modulus * self.leaf_width * self.leaf_thickness ** 3 / self.leaf_length ** 3

    def stress(self, travel: float, modulus: float = 2000.0) -> float:
        """Peak bending stress in a leaf, MPa, when the block is moved `travel` mm."""
        return 3 * modulus * self.leaf_thickness * travel / self.leaf_length ** 2


def build(p: PenHead = PenHead()) -> dict[str, Manifold]:
    """The part's pieces by name. Their union is the print."""
    block_w = 14.0
    z_low, z_high = 10.0, 10.0 + p.leaf_spacing + 9.0          # blocks reach a little past the leaves
    leaf_y0, leaf_y1 = 6.0, 6.0 + p.leaf_width
    x_fixed1 = block_w
    x_moving0 = x_fixed1 + p.leaf_length
    x_moving1 = x_moving0 + 16.0
    leaf_z = [z_low + 4.0, z_low + 4.0 + p.leaf_spacing]

    plate_w, plate_h = p.plate
    plate = box(x_fixed1 - plate_w, x_fixed1, 0, p.plate_thickness, 4.0, 4.0 + plate_h)
    for x in (x_fixed1 - plate_w + 7.0, x_fixed1 - plate_w + 19.0):
        for z in (12.0, 4.0 + plate_h - 10.0):
            # Slots, so the head can be squared up on the carriage.
            plate -= Manifold.batch_hull([rod([x, -1, z - 2.5], [0, 1, 0], p.plate_thickness + 2, p.bolt),
                                          rod([x, -1, z + 2.5], [0, 1, 0], p.plate_thickness + 2, p.bolt)])

    fixed = box(0, x_fixed1, p.plate_thickness - 0.01, 20.0, z_low, z_high)
    leaves = [box(x_fixed1 - 1.0, x_moving0 + 1.0, leaf_y0, leaf_y1, z - p.leaf_thickness / 2, z + p.leaf_thickness / 2) for z in leaf_z]

    # The moving block stands 1.2 mm off the plate's plane so nothing rubs.
    moving = box(x_moving0, x_moving1, p.plate_thickness + 1.2, 22.0, z_low, z_high)

    # Pen boss: a sleeve leaning to the right, tied into the block.
    lean = np.radians(p.pen_lean)
    axis = np.array([np.sin(lean), 0.0, np.cos(lean)])
    boss_centre = np.array([x_moving1 + 9.0, 13.0, (z_low + z_high) / 2])
    boss_length = 34.0
    boss_start = boss_centre - axis * boss_length / 2
    boss = rod(boss_start, axis, boss_length, p.pen_diameter + 7.0)
    web = box(x_moving1 - 2.0, boss_centre[0] + 2.0, 6.5, 19.5, boss_centre[2] - 9.0, boss_centre[2] + 9.0)
    bore = rod(boss_centre - axis * 60, axis, 120, p.pen_diameter + p.pen_fit)
    # A screw from the front pinches the pen: M3 cutting its own thread in a 2.8 mm hole.
    pinch = rod(boss_centre + [0, 2.0, 0], [0, 1, 0], 20, 2.8)
    moving = (moving + boss + web) - bore - pinch

    # Lift tab: the servo horn comes up under this.
    sx, sy, sz = p.servo_body
    cradle_y0 = 21.0
    servo_x0 = x_fixed1 + 2.6
    servo_z0 = (leaf_z[0] + leaf_z[1]) / 2 - sy / 2
    shaft_x = servo_x0 + sx - p.servo_shaft_from_end
    shaft_z = servo_z0 + sy / 2
    tab_y0 = cradle_y0 + sz + 9.0             # in front of the servo's ears, where the horn swings
    tab = box(x_moving0 - 3.0, x_moving0 + 6.0, 20.0, tab_y0 + 5.0, shaft_z + 2.0, shaft_z + 5.0)
    # The tab hangs on the moving block; keep it clear of the cradle.
    moving += tab
    # Flag for the paper sensor, standing on top of the block.
    moving += box(x_moving0 + 4.0, x_moving0 + 7.0, 10.0, 11.2, z_high - 0.01, z_high + 14.0)

    # Servo cradle: holds the body from behind its ears, joined to the fixed block by an arm.
    wall = 2.4
    cradle = box(servo_x0 - wall, servo_x0 + sx + wall, cradle_y0, cradle_y0 + sz, servo_z0 - wall, servo_z0 + sy + wall)
    cradle -= box(servo_x0, servo_x0 + sx, cradle_y0 - 1, cradle_y0 + sz + 1, servo_z0, servo_z0 + sy)
    cradle -= box(servo_x0 + sx - 1, servo_x0 + sx + wall + 1, cradle_y0 + 5, cradle_y0 + sz + 1, servo_z0 + 3, servo_z0 + sy - 3)   # cable way
    arm = box(0, servo_x0 - wall + 0.5, 19.9, cradle_y0 + sz, servo_z0 - wall, servo_z0 + sy + wall)
    for dx in (-2.3, sx + 2.3):      # pilot holes for the ear screws
        cradle -= rod([servo_x0 + dx, cradle_y0 + sz - 8, shaft_z], [0, 1, 0], 10, 1.7)
        arm -= rod([servo_x0 + dx, cradle_y0 + sz - 8, shaft_z], [0, 1, 0], 10, 1.7)

    # Sensor arm over the top, slotted so the sensor can be slid to where the flag just leaves it.
    sensor_arm = box(0, x_moving0 + 12.0, 13.5, 21.0, z_high + 6.0, z_high + 10.0)
    sensor_arm -= Manifold.batch_hull([rod([x_moving0 - 10.0, 17.2, z_high + 5], [0, 0, 1], 6, 3.2),
                                       rod([x_moving0 + 8.0, 17.2, z_high + 5], [0, 0, 1], 6, 3.2)])
    post = box(0, x_fixed1, 13.5, 21.0, z_high - 0.01, z_high + 6.01)

    return {"plate": plate, "fixed": fixed + arm + cradle + post + sensor_arm, "leaf_low": leaves[0], "leaf_high": leaves[1],
            "moving": moving, "_shaft": rod([shaft_x, cradle_y0 + sz, shaft_z], [0, 1, 0], 12, 4.0)}


def check(parts: dict[str, Manifold]) -> list[str]:
    """Things that would make the print useless, caught before printing."""
    problems = []
    still = parts["plate"] + parts["fixed"]
    moving = parts["moving"]
    if len(still.decompose()) != 1:
        problems.append("the plate and the fixed block are not one piece")
    if len(moving.decompose()) != 1:
        problems.append("the moving block is in pieces")
    # The moving block must touch the rest only through the leaves, with room to travel.
    gap = moving.min_gap(still, 5.0)
    if gap < 1.0:
        problems.append(f"moving block is {gap:.2f} mm from the fixed parts; it needs 1 mm")
    for travel in (2.0, 3.0):
        if (moving.translate([0, 0, travel]) ^ still).volume() > 1e-6:
            problems.append(f"moving block hits the fixed parts when lifted {travel} mm")
    if (moving.translate([0, 0, -1.5]) ^ still).volume() > 1e-6:
        problems.append("moving block hits the fixed parts when pressed 1.5 mm")
    for name in ("leaf_low", "leaf_high"):
        if (parts[name] ^ still).volume() < 1.0 or (parts[name] ^ moving).volume() < 1.0:
            problems.append(f"{name} does not join both blocks")
    whole = still + moving + parts["leaf_low"] + parts["leaf_high"]
    if len(whole.decompose()) != 1:
        problems.append("the print is not one piece")
    return problems


def export(parts: dict[str, Manifold], folder: Path) -> Path:
    import trimesh
    folder.mkdir(parents=True, exist_ok=True)
    whole = parts["plate"] + parts["fixed"] + parts["moving"] + parts["leaf_low"] + parts["leaf_high"]
    mesh = whole.to_mesh()
    solid = trimesh.Trimesh(vertices=mesh.vert_properties[:, :3], faces=mesh.tri_verts)
    # Lay it on its back for printing: the model's Y becomes the printer's Z.
    solid.apply_transform(np.array([[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0], [0, 0, 0, 1.0]]))
    solid.fix_normals()
    path = folder / "pen_head.stl"
    solid.export(path)
    return path


def picture(parts: dict[str, Manifold], path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    colours = {"plate": "#9aa3ad", "fixed": "#6f7c8a", "leaf_low": "#e0a030", "leaf_high": "#e0a030", "moving": "#3f7fbf", "_shaft": "#c0392b"}
    figure = plt.figure(figsize=(13, 6))
    for index, (elevation, azimuth) in enumerate([(18, -62), (12, 35)]):
        axes = figure.add_subplot(1, 2, index + 1, projection="3d")
        for name, part in parts.items():
            mesh = part.to_mesh()
            vertices, faces = mesh.vert_properties[:, :3], mesh.tri_verts
            collection = Poly3DCollection(vertices[faces], facecolor=colours[name], edgecolor="none", alpha=1.0)
            normals = np.cross(vertices[faces][:, 1] - vertices[faces][:, 0], vertices[faces][:, 2] - vertices[faces][:, 0])
            normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-9)
            shade = 0.55 + 0.45 * np.clip(normals @ np.array([0.3, -0.5, 0.8]), 0, 1)
            base = np.array(matplotlib.colors.to_rgb(colours[name]))
            collection.set_facecolor(np.clip(base[None, :] * shade[:, None], 0, 1))
            axes.add_collection3d(collection)
        axes.set_xlim(-30, 80); axes.set_ylim(-20, 90); axes.set_zlim(-10, 100)
        axes.set_box_aspect((1, 1, 1)); axes.view_init(elevation, azimuth)
        axes.set_xlabel("X"); axes.set_ylabel("Y"); axes.set_zlabel("Z")
    figure.tight_layout()
    figure.savefig(path, dpi=110)


if __name__ == "__main__":
    head = PenHead()
    parts = build(head)
    problems = check(parts)
    out = Path(__file__).resolve().parent / "out"
    stl = export(parts, out)
    picture(parts, out / "pen_head.png")
    whole = parts["plate"] + parts["fixed"] + parts["moving"] + parts["leaf_low"] + parts["leaf_high"]
    low, high = np.array(whole.bounding_box()[:3]), np.array(whole.bounding_box()[3:])
    print(f"{stl}: {whole.volume() / 1000:.1f} cm3, {high[0] - low[0]:.0f} x {high[1] - low[1]:.0f} x {high[2] - low[2]:.0f} mm")
    print(f"spring: {head.stiffness():.2f} N/mm; leaf stress {head.stress(3.0):.0f} MPa at 3 mm of lift (PETG yields near 50)")
    for problem in problems:
        print("PROBLEM:", problem)
    sys.exit(1 if problems else 0)
