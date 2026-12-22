"""Checks the machine, writes every printed part as an STL and draws the assembly.

    .venv/bin/python cad/build.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import machine as machine_module
import parts
import pen_head
from common import save_stl, size

OUT = Path(__file__).resolve().parent / "out"


def assembly_picture(m: machine_module.Machine, path: Path) -> None:
    """The machine as plain blocks, to see where everything goes. Not a drawing to build from."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    e = m.extrusion
    half = m.frame_inner / 2
    front, back = -m.side_rail * 0.42, m.side_rail * 0.58          # the pen's line is nearer the front
    blocks = []   # (x0, x1, y0, y1, z0, z1, colour)

    def add(x0, x1, y0, y1, z0, z1, colour):
        blocks.append((x0, x1, y0, y1, z0, z1, colour))

    alu, steel, blue, wood, dark, red = "#b8bec6", "#70757c", "#3f7fbf", "#c9a36a", "#3a3f46", "#c0392b"
    for sx in (-1, 1):
        x0, x1 = sorted((sx * half, sx * (half + e)))
        add(x0, x1, front, back, 0, e, alu)                        # side rails
        add(x0, x1, -e / 2, e / 2, e, e + m.upright, alu)          # uprights
    for y in (front, -e / 2, back - e):
        add(-half, half, y, y + e, 0, e, alu)                      # cross members
    add(-half - e, half + e, -e / 2, e / 2, e + m.upright, 2 * e + m.upright, alu)     # top beam
    add(-e / 2, e / 2, e / 2, m.camera_behind + 60 - e / 2, m.upright, e + m.upright, alu)   # camera arm
    cam_y = m.camera_behind
    add(-14, 14, cam_y - 12, cam_y + 12, m.upright - 12, m.upright, dark)           # camera

    rod_z = e + m.rod_axis_height
    for x in (-85, 85):
        add(x - 4, x + 4, front, front + m.old_x_rod, rod_z - 4, rod_z + 4, steel)  # Y rods
    # Bed, drawn at the photo position (fully back).
    plate_z = rod_z + m.bed_carriage_height + m.plate_standoff
    plate_front = -m.photo_pen_on_plate
    cx = m.pen_from_carriage_centre
    add(cx - m.plate_width / 2, cx + m.plate_width / 2, plate_front, plate_front + m.plate_depth, plate_z, plate_z + m.plate_thickness, wood)
    page_y = plate_front + m.page_front
    for sx in (-1, 1):
        x0, x1 = sorted((cx, cx + sx * m.page_width))
        add(x0 + 1, x1 - 1, page_y, page_y + m.page_height, plate_z + m.plate_thickness, m.paper_height, "#f4f1e6")
        edge = cx + sx * m.plate_width / 2
        x0, x1 = sorted((edge, edge + sx * m.clamp_outside))
        add(x0, x1, page_y + m.page_height / 2 - 8, page_y + m.page_height / 2 + 8, plate_z - 14, plate_z + 20, red)   # page clamps

    beam_z = m.paper_height + 60
    zs = m.z_rod_spacing / 2
    for sx in (-1, 1):
        add(sx * zs - 4, sx * zs + 4, -4, 4, e, e + m.z_rod, steel)                # Z rods
        add(sx * (zs - 18) - 4, sx * (zs - 18) + 4, -4, 4, e + 60, e + 60 + m.lead_screw, "#8a6d3b")   # screws
        add(sx * (zs - 18) - 21, sx * (zs - 18) + 21, -21, 21, e + 2, e + 2 + m.motor_height, dark)    # Z motors
        add(sx * zs - 20, sx * zs + 20, -18, 18, beam_z - 30, beam_z + 30, dark)   # X ends
    for dz in (-23, 23):
        add(-zs, zs, 8, 16, beam_z + dz - 4, beam_z + dz + 4, steel)               # X rods
    add(-31, 31, -8, 20, beam_z - 32, beam_z + 32, dark)                           # carriage
    add(-66, 46, -62, -8, beam_z - 30, beam_z + 30, blue)                          # pen head
    add(cx - 3, cx + 3, -30, -24, m.paper_height + 3, beam_z - 20, "#1d3c8f")      # pen
    add(-21, 21, back - e - 44, back - e, e, e + 42, dark)                         # Y motor

    figure = plt.figure(figsize=(14, 7))
    light = np.array([0.35, -0.5, 0.8])
    for index, (elevation, azimuth) in enumerate([(22, -58), (18, 40)]):
        axes = figure.add_subplot(1, 2, index + 1, projection="3d")
        for x0, x1, y0, y1, z0, z1, colour in blocks:
            c = np.array([[x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0], [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]])
            faces = [[0, 1, 2, 3], [4, 5, 6, 7], [0, 1, 5, 4], [2, 3, 7, 6], [1, 2, 6, 5], [0, 3, 7, 4]]
            normals = [[0, 0, -1], [0, 0, 1], [0, -1, 0], [0, 1, 0], [1, 0, 0], [-1, 0, 0]]
            base = np.array(matplotlib.colors.to_rgb(colour))
            shades = [np.clip(base * (0.55 + 0.45 * max(0.0, float(np.dot(n, light)))), 0, 1) for n in normals]
            axes.add_collection3d(Poly3DCollection([c[f] for f in faces], facecolors=shades, edgecolors="none"))
        reach = max(half + 2 * e, m.side_rail * 0.6)
        axes.set_xlim(-reach, reach); axes.set_ylim(front - 20, front - 20 + 2 * reach); axes.set_zlim(0, 2 * reach)
        axes.set_box_aspect((1, 1, 1)); axes.view_init(elevation, azimuth); axes.set_axis_off()
    figure.tight_layout()
    figure.savefig(path, dpi=110)


def main() -> int:
    m = machine_module.Machine.load()
    ok = machine_module.report(m)
    print("\nPrinted parts")
    for name, (count, part, lay_on, purpose) in parts.catalogue().items():
        found = parts.problems(name, part)
        ok &= not found
        save_stl(part, OUT / f"{name}.stl", lay_on)
        x, y, z = size(part)
        print(f"  {count} x {name:16s} {x:5.0f} x {y:3.0f} x {z:3.0f} mm  {part.volume() / 1000:5.1f} cm3  {purpose}")
        for problem in found:
            print("    PROBLEM:", problem)
    head = pen_head.build()
    found = pen_head.check(head)
    ok &= not found
    pen_head.export(head, OUT)
    pen_head.picture(head, OUT / "pen_head.png")
    print("  1 x pen_head         (see cad/pen_head.py)")
    for problem in found:
        print("    PROBLEM:", problem)
    assembly_picture(m, OUT / "machine.png")
    print(f"\nSTL files and pictures are in {OUT}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
