"""Shared shapes for the printed parts. Millimetres throughout."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from manifold3d import Manifold, set_circular_segments

set_circular_segments(64)

K1_BED = (220.0, 220.0, 250.0)      # what the Creality K1 can print
M5, M4, M3 = 5.3, 4.3, 3.4          # clearance holes
SLOT_20 = 20.0                      # 2020 extrusion


def box(x0, x1, y0, y1, z0, z1) -> Manifold:
    return Manifold.cube([x1 - x0, y1 - y0, z1 - z0]).translate([x0, y0, z0])


def rod(start, direction, length, diameter) -> Manifold:
    """A cylinder from `start` along `direction`."""
    direction = np.array(direction, float) / np.linalg.norm(direction)
    cylinder = Manifold.cylinder(length, diameter / 2)
    z = np.array([0.0, 0.0, 1.0])
    axis = np.cross(z, direction)
    if np.linalg.norm(axis) > 1e-9:
        angle = np.degrees(np.arccos(np.clip(np.dot(z, direction), -1, 1)))
        axis = axis / np.linalg.norm(axis)
        # Rotation about an arbitrary axis, as a matrix (Rodrigues).
        a = np.radians(angle)
        k = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
        r = np.eye(3) + np.sin(a) * k + (1 - np.cos(a)) * k @ k
        cylinder = cylinder.transform(np.column_stack([r, np.zeros(3)]))
    return cylinder.translate(list(start))



def slot(start, end, direction, length, diameter) -> Manifold:
    """A hole stretched from `start` to `end`, so the part can be slid before it is tightened."""
    return Manifold.batch_hull([rod(start, direction, length, diameter), rod(end, direction, length, diameter)])


def size(part: Manifold) -> np.ndarray:
    b = part.bounding_box()
    return np.array(b[3:]) - np.array(b[:3])


def fits_printer(part: Manifold, bed=K1_BED) -> bool:
    """True if the part fits the printer turned some way up."""
    return all(a <= b for a, b in zip(sorted(size(part)), sorted(bed)))


# The named axis ends up pointing up; "-y" stands a part on its front. All are turns: swapping two axes would give the
# part's mirror image, which prints without a word of complaint.
TURNS = {"z": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "y": [[1, 0, 0], [0, 0, -1], [0, 1, 0]],
         "-y": [[1, 0, 0], [0, 0, 1], [0, -1, 0]], "x": [[0, 0, -1], [0, 1, 0], [1, 0, 0]]}


def save_stl(part: Manifold, path: Path, lay_on: str = "z") -> Path:
    """Writes an STL. `lay_on` names the model axis that should point up on the printer."""
    import trimesh
    mesh = part.to_mesh()
    solid = trimesh.Trimesh(vertices=np.array(mesh.vert_properties[:, :3]), faces=np.array(mesh.tri_verts))
    turn = np.eye(4)
    turn[:3, :3] = TURNS[lay_on]
    solid.apply_transform(turn)
    solid.apply_translation(-solid.bounds[0])
    solid.fix_normals()
    path.parent.mkdir(parents=True, exist_ok=True)
    solid.export(path)
    return path
