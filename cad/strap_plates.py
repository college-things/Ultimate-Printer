"""Two plates for the K1, each with the strap pairs for two notebooks: they only fit across the bed's diagonal."""
from pathlib import Path

from common import save_stl, size
from manifold3d import Manifold
from parts import STRAPS, notebook_strap

PITCH = 13.0


def plate(inner: int, outer: int) -> Manifold:
    """The longer pair in the middle, the shorter one outside, where the diagonal leaves less room."""
    out = Manifold()
    for slot, sheets in enumerate((outer, inner, inner, outer)):
        strap = notebook_strap(*STRAPS[sheets])
        low = strap.bounding_box()
        strap = strap.translate([-(low[0] + low[3]) / 2, -(low[1] + low[4]) / 2, 0]).rotate([0, 0, 180 * (slot % 2)])
        out += strap.translate([0, (slot - 1.5) * PITCH, 0])
    return out.rotate([0, 0, 45])


if __name__ == "__main__":
    for inner, outer in ((40, 22), (90, 60)):
        part = plate(inner, outer)
        print(save_stl(part, Path(__file__).resolve().parent / "out" / f"straps_{outer}_{inner}.stl"), size(part), len(part.decompose()), "straps")
