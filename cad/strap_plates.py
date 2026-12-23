"""Plates of notebook straps for the K1: one of each size to try, and the pairs. They only fit across the bed's diagonal."""
from pathlib import Path

from common import save_stl, size
from manifold3d import Manifold
from parts import STRAPS, notebook_strap

PITCH = 13.0


def plate(*sheets: int) -> Manifold:
    """Four straps side by side; the longer two go in the middle, where the diagonal leaves more room."""
    out = Manifold()
    for slot, size_ in enumerate(sheets):
        strap = notebook_strap(*STRAPS[size_])
        low = strap.bounding_box()
        strap = strap.translate([-(low[0] + low[3]) / 2, -(low[1] + low[4]) / 2, 0]).rotate([0, 0, 180 * (slot % 2)])
        out += strap.translate([0, (slot - 1.5) * PITCH, 0])
    return out.rotate([0, 0, 45])


if __name__ == "__main__":
    for name, sheets in {"each": (22, 60, 90, 40), "22_40": (22, 40, 40, 22), "60_90": (60, 90, 90, 60)}.items():
        part = plate(*sheets)
        print(save_stl(part, Path(__file__).resolve().parent / "out" / f"straps_{name}.stl"), size(part), len(part.decompose()), "straps")
