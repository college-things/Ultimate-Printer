"""The old plotter's head with a floating pencil, in place of the plain holder.

    .venv/bin/python cad/float_holder.py        writes cad/out/float_holder.stl and a preview picture

The back is the plain holder's own: the same 31 mm base with 4 mm holes 23 mm apart, and the same arm that finds the
X switch. In front of it a frame carries two thin leaves; the block on their far ends holds the pencil and can only move
straight up and down, without play. Coins in the pocket press the pencil down with their weight, the same on a hard
cover and on a soft page. When the pen is lifted, the block's finger rests on the frame; when the tip touches, the
finger leaves it.

The frame, leaves and block are one outline pushed through 18 mm, so the head prints lying on its front with the leaves
standing as single walls. The base and the arm need support.

Origin: the plain holder's bore axis, at its lower face. X right, Y front, Z up, as the machine counts. Millimetres.
Seen as x, y, z that is a LEFT-handed frame, and an STL is read as a right-handed one: `printable` turns it over.

It goes on with three of the four screws; the block stands in front of the lower left hole.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from manifold3d import CrossSection, Manifold

from common import box, rod, save_stl, size


@dataclass
class FloatHolder:
    pencil_flats: float = 7.7       # across the flats, with room; a hexagonal pencil is 6.9 to 7.4
    leaf: float = 0.45              # one line of a 0.4 nozzle
    leaf_length: float = 34.0
    leaf_z: tuple[float, float] = (-24.5, -12.0)
    front: float = 26.0
    back: float = 8.0               # of the leaves and the block
    gap: float = 0.4                # under the finger as printed; it settles by this much
    travel: float = 4.0
    pocket: float = 26.4            # a 2 euro coin is 25.75
    pocket_floor: float = -20.5     # 9.5 above the plate when Z is at its switch: a notebook may lie under the pocket
    pencil: tuple[float, float] = (-12.0, 17.0)

    def stiffness(self, modulus: float = 2800.0) -> float:
        """N per mm, both leaves."""
        return 2 * modulus * (self.front - self.back) * self.leaf ** 3 / self.leaf_length ** 3

    def strain(self) -> float:
        return 3 * self.leaf * self.travel / self.leaf_length ** 2


def _slab(outline, y0, y1) -> Manifold:
    """An outline in X and Z, from y0 to y1."""
    return CrossSection([outline]).extrude(y1 - y0).transform(np.array([[1, 0, 0, 0], [0, 0, -1, y1], [0, 1, 0, 0]], float))


def _rect(x0, x1, z0, z1):
    return [(x0, z0), (x1, z0), (x1, z1), (x0, z1)]


BASE = (-15.5, 15.5, -12.5, -7.5, 0.0, 31.0)
SCREWS = [(11.5, 4.0), (-11.5, 27.0), (11.5, 27.0)]      # X and Z; the plain holder has one more at -11.5, 4


def plain_head() -> Manifold:
    """What the head keeps of the plain holder: base, body without its bore, and the arm for the X switch."""
    body = CrossSection([[(-7.5, -7.6), (7.5, -7.6), (7.5, 5.25), (4.25, 8.5), (-4.25, 8.5), (-7.5, 5.25)]]).extrude(31.0)
    side = [(-12.5, 0.1), (-12.5, -7.0), (-2.5, -7.0), (-2.5, -5.5), (-4.13, -5.5), (-7.5, -2.81), (-7.5, 0.1)]      # Y and Z
    root = CrossSection([side]).extrude(8.0).transform(np.array([[0, 0, 1, 7.5], [1, 0, 0, 0], [0, 1, 0, 0]], float))
    return box(*BASE) + body + root + box(7.5, 36.5, -6.5, -2.5, -7.0, -5.5)


def build(p: FloatHolder = FloatHolder()) -> dict[str, Manifold]:
    px, py = p.pencil
    low, high = p.leaf_z
    right = px + 7.5                                    # the block's right side, where the leaves start
    fixed_x = right + p.leaf_length
    above = 11.0                                        # features above the lower face stay in front of the holder

    # Frame: a rail over the upper leaf, the block the leaves hang from, and the head above.
    rail_low, rail_top = -5.0, 3.0
    frame = _slab(_rect(right - 3.0, fixed_x + 7.0, rail_low, -0.7), p.back, p.front)
    frame += _slab(_rect(right + 1.5, fixed_x + 7.0, rail_low, rail_top), above, p.front)
    frame += _slab(_rect(right - 3.0, right + 2.0, rail_low, -0.7), above, p.front)
    frame += _slab(_rect(fixed_x, fixed_x + 7.0, low - 2.0, rail_top), above, p.front) + _slab(_rect(fixed_x, fixed_x + 7.0, low - 2.0, -0.7), p.back, p.front)
    # The plain head stands on the rail; the web behind the block's top carries it out to the front.
    frame += plain_head() + box(-7.5, 15.5, -7.6, 8.6, rail_low, 0.01) + box(-7.5, 15.5, 8.5, p.front, rail_low, -0.7) + box(-2.0, 7.5, 5.0, p.front, rail_low, 31.0)
    frame -= box(-16, -7.5, -13, -7.4, -1, 10)          # over the block this corner would print in the air, and its hole is no use
    for x, z in SCREWS:
        frame -= rod([x, -13, z], [0, 1, 0], 10, 4.0) + rod([x, -7.5, z], [0, 1, 0], 50, 7.6)      # and the way of the driver

    leaves = {name: box(right - 1.0, fixed_x + 1.0, p.back, p.front, z - p.leaf / 2, z + p.leaf / 2) for name, z in (("leaf_low", low), ("leaf_high", high))}

    # Block: pencil, finger, pocket for coins.
    left = px - 7.5
    block_top = 8.0
    block = _slab(_rect(left, right, low - 2.0, -0.7), p.back, p.front) + _slab(_rect(left, right, -0.71, block_top), above, p.front)
    # The frame's end stands over the leaf's root, so the block is cut back there.
    room = 1.2
    block -= box(right - 3.0 - room, right + 1, 0, p.front + 1, rail_low - p.travel - 0.8, -0.7 + p.gap)
    finger_z = -0.7 + p.gap
    block += _slab(_rect(right - 6.0, right + 0.5, finger_z, block_top), above, p.front)
    wall = 1.6
    cup_x0 = left - p.pocket - wall
    cup_back = p.front - p.pocket - 2 * wall
    cup = box(cup_x0, left + 0.01, cup_back, p.front, p.pocket_floor, -4.0)
    cup -= box(cup_x0 + wall, left, cup_back + wall, p.front - wall, p.pocket_floor + 1.6, 10)
    cup += box(left - 0.01, left + 0.01, p.back, p.front, low - 2, -4)
    block += cup
    # Hexagonal bore with a flat to the front: the screw pushes the pencil into the two flats behind.
    corners = [(p.pencil_flats / np.sqrt(3) * np.cos(np.radians(60 * k)), p.pencil_flats / np.sqrt(3) * np.sin(np.radians(60 * k))) for k in range(6)]
    block -= CrossSection([corners]).extrude(80).translate([px, py, -50])
    for z in (low + 5.0, 2.0):
        block -= rod([px, py, z], [0, 1, 0], 20, 2.7)   # an M3 screw cuts its own thread
    return {"frame": frame, **leaves, "block": block}


def carriage() -> Manifold:
    """What the head is screwed to, for collision checks: measured with the phone over the bed, 2026-12-22."""
    return box(-35, 35, -30, BASE[2], -6, 50)


def printable(parts: dict[str, Manifold]) -> Manifold:
    """The head as an STL has to hold it: X right, Y to the BACK, Z up."""
    return whole(parts).mirror([0, 1, 0])


def whole(parts) -> Manifold:
    out = Manifold()
    for part in parts.values():
        out += part
    return out


def check(parts: dict[str, Manifold], p: FloatHolder = FloatHolder()) -> list[str]:
    problems = []
    frame, block, there = parts["frame"], parts["block"], carriage()
    for name, part in (("frame", frame), ("block", block), ("print", whole(parts))):
        if len(part.decompose()) != 1:
            problems.append(f"the {name} is in {len(part.decompose())} pieces")
    for lift in np.arange(-p.gap + 0.05, p.travel + 0.01, 0.5):
        moved = block.translate([0, 0, lift])
        if (moved ^ frame).volume() > 1e-6:
            problems.append(f"the block hits the frame when moved {lift:.1f} mm")
        if (moved ^ there).volume() > 1e-6:
            problems.append(f"the block hits the carriage when moved {lift:.1f} mm")
    if (block.translate([0, 0, -p.gap - 0.3]) ^ frame).volume() < 0.05:
        problems.append("nothing stops the block from below")
    if (frame ^ there).volume() > 1e-6:
        problems.append("the frame does not fit the carriage")
    for name in ("leaf_low", "leaf_high"):
        for other in (frame, block):
            if (parts[name] ^ other).volume() < 5:
                problems.append(f"{name} does not join both sides")
    return problems


def picture(parts: dict[str, Manifold], path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    colours = {"frame": "#8a97a5", "leaf_low": "#e0a030", "leaf_high": "#e0a030", "block": "#3f7fbf", "there": "#d0d0d0"}
    figure = plt.figure(figsize=(17, 8))
    shown = dict(parts, there=carriage() ^ box(-60, 60, -20, 40, -20, 40))
    for index, (elevation, azimuth, names) in enumerate([(12, -75, parts), (20, -120, parts), (15, -60, shown)]):
        axes = figure.add_subplot(1, 3, index + 1, projection="3d")
        for name in names:
            mesh = shown[name].mirror([0, 1, 0]).to_mesh()
            triangles = np.array(mesh.vert_properties[:, :3])[np.array(mesh.tri_verts)]
            normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
            normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-9)
            shade = 0.55 + 0.45 * np.clip(normals @ np.array([0.3, -0.6, 0.7]), 0, 1)
            colour = np.clip(np.array(matplotlib.colors.to_rgb(colours[name]))[None] * shade[:, None], 0, 1)
            axes.add_collection3d(Poly3DCollection(triangles, facecolor=np.c_[colour, np.full(len(colour), 0.35 if name == "there" else 1)], edgecolor="none"))
        axes.set_xlim(-50, 45); axes.set_ylim(-60, 35); axes.set_zlim(-50, 45)
        axes.set_box_aspect((1, 1, 1)); axes.view_init(elevation, azimuth)
        axes.set_xlabel("X"); axes.set_ylabel("Y (back)"); axes.set_zlabel("Z")
    figure.tight_layout()
    figure.savefig(path, dpi=80)


if __name__ == "__main__":
    p = FloatHolder()
    parts = build(p)
    print("\n".join(check(parts, p)) or "no problems found")
    out = Path(__file__).resolve().parent / "out"
    part = printable(parts)
    path = save_stl(part, out / "float_holder.stl", lay_on="y")
    picture(parts, out / "float_holder.png")
    print(path, size(part).round(1), f"{part.volume() / 1000:.1f} cm3, block {parts['block'].volume() / 1000 * 1.24:.0f} g solid")
    print(f"leaves {p.stiffness():.2f} N/mm, strain at full travel {100 * p.strain():.2f} %")
