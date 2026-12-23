"""The printed parts other than the pen head.

Each function returns one solid with its mounting face on Z = 0. Brackets bolt to 2020 extrusion with M5
bolts and T-nuts and can be slid along it before tightening, so the positions that differ between Anet A8
batches (rod spacing, where the Z screw sits beside its rod) are set at assembly with the printer's own
parts as the gauge, not modelled here.

    .venv/bin/python cad/build.py      writes every STL to cad/out/
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from manifold3d import CrossSection, Manifold

from common import M3, M5, box, rod, slot

ROD = 8.0             # the Anet's smooth rods
ROD_FIT = 0.15        # added to a bore so a rod pushes in by hand and the screw holds it
NEMA_HOLES = 31.0     # NEMA 17 bolt square
NEMA_BODY = 42.3


@dataclass
class Servo:
    """SG90 micro servo. MEASURE yours: clones differ by a few tenths."""
    length: float = 22.7
    width: float = 12.4
    depth: float = 15.5          # from the back of the body to the underside of its ears
    ear: float = 2.3             # ear screw centre beyond each end of the body
    shaft_from_end: float = 6.2
    spline: float = 4.8


def rod_clamp(axis_height: float = 14.0) -> Manifold:
    """Holds a rod lying across the extrusion it sits on (the Y rods on the front and back cross members)."""
    top = axis_height + 10.0
    part = box(-22, 22, 0, 20, 0, top)
    part -= rod([0, -1, axis_height], [0, 1, 0], 22, ROD + ROD_FIT)
    part -= box(-0.8, 0.8, -1, 21, axis_height, top + 1)                      # the slit that lets it pinch
    part -= rod([-12, 10, axis_height + 6.5], [1, 0, 0], 24, M3)              # pinch screw, M3 x 20 with a nut
    for x in (-16, 16):
        part -= rod([x, 10, -1], [0, 0, 1], top + 2, M5)
        part -= rod([x, 10, 7], [0, 0, 1], top, 9.6)                          # room for the bolt head
    return part


# Sheets in the notebook: length between the hooks, and how many notches on the tab tell the pair apart. A notebook folded
# cover to back is taken as 0.1 mm a sheet and 0.5 for the covers; the strap is about 1 % shorter than its way over it.
STRAPS = {22: (218.4, 1), 40: (220.4, 2), 60: (223.4, 3), 90: (227.4, 4)}


def notebook_strap(length: float = 227.4, marks: int = 0, plate_thickness: float = 3.0, width: float = 8.0, thickness: float = 1.2) -> Manifold:
    """A TPU band that holds a notebook on the old plotter's plate: hooked on the back edge, pulled over the page's
    margin, hooked on the front edge. Two are used, one by the fold and one on the outer margin; any thickness fits.

    They run front to back because beside the plate there are only 18 to 19 mm to the Z motors. The band is printed on
    its edge, so its layers run the whole length. `length` is between the hooks, lying loose. The first pair was 213.4,
    for a plate of 220, and in 90A TPU could not be pulled over both edges. `STRAPS` has a length for each thickness of notebook.

    Under the plate there are about 10 mm to the carriage, but springs stand 8 mm from its corners: the straps go at
    X 30 or more and X 220 or less on the machine."""
    long = length
    wall, lip, under = 3.2, 4.5, 3.6                     # thick enough for soft TPU (90A) not to unroll
    top, low = thickness, -plate_thickness - 0.3
    band = CrossSection([[(-wall, 0), (long + wall, 0), (long + wall, top), (-wall, top)]])
    for edge, out in ((0.0, -1), (long, 1)):
        side = sorted((edge, edge + out * wall))
        foot = sorted((edge + out * wall, edge - out * lip))
        band += CrossSection([[(side[0], low - under), (side[1], low - under), (side[1], top), (side[0], top)]])
        # The lip leans a little towards the plate: under tension it opens, and then it lies flat.
        a, b = (foot[0], foot[1]) if out < 0 else (foot[1], foot[0])
        hook = [(a, low - under), (b, low - under + 0.8), (b, low + 0.5), (edge, low), (a, low)]
        band += CrossSection([hook if out < 0 else hook[::-1]])
    band += CrossSection([[(long, low - under), (long + 14, low - under - 2), (long + 14, low - under), (long + wall, low + 1.5), (long, low + 1.5)]])   # a tab to pull
    for k in range(marks):                               # notches in the tab's upper face
        x = long + 5.0 + 2.6 * k
        y = low + 1.5 - (x - long - wall) * (under + 1.5) / (14 - wall)
        band -= CrossSection([[(x - 0.8, y + 1.0), (x, y - 1.0), (x + 0.8, y + 1.0)]])
    return band.extrude(width)


def rod_socket(through: bool = False) -> Manifold:
    """Holds the end of an upright rod (the Z rods: one below on the middle cross member, one above under the top beam)."""
    part = box(-26, 26, 0, 20, 0, 22)
    part -= rod([0, 10, -1 if through else 4], [0, 0, 1], 30, ROD + ROD_FIT)
    part -= rod([0, -1, 13], [0, 1, 0], 11, 2.8)                              # M3 grub or screw cuts its own thread
    for x in (-18, 18):
        part -= rod([x, 10, -1], [0, 0, 1], 30, M5)
        part -= rod([x, 10, 8], [0, 0, 1], 20, 9.6)
    return part


def motor_mount(reach: float = 14.0) -> Manifold:
    """An L bracket for a NEMA 17. The foot bolts to an extrusion; the motor hangs under the plate with its
    shaft through it. Its bolt holes are slots `reach` mm long, so the motor can be moved to line the Z screw
    up with the nut in the Anet's X end, or to tension the Y belt."""
    half = NEMA_BODY / 2 + 2.0
    length = NEMA_BODY + reach + 4.0
    plate = box(0, length, -half, half, 0, 5)
    centre = NEMA_BODY / 2 + 2.0
    plate -= slot([centre, 0, -1], [centre + reach, 0, -1], [0, 0, 1], 7, 23.0)
    for dx in (-NEMA_HOLES / 2, NEMA_HOLES / 2):
        for dy in (-NEMA_HOLES / 2, NEMA_HOLES / 2):
            plate -= slot([centre + dx, dy, -1], [centre + dx + reach, dy, -1], [0, 0, 1], 7, M3)
    foot = box(-6, 0, -half, half, -34, 34)
    for z in (-22, 22):
        foot -= rod([-7, 0, z], [1, 0, 0], 8, M5)
    # Ribs above the plate, outside the motor's bolt heads.
    ribs = Manifold()
    for y0, y1 in ((-half, -half + 2.6), (half - 2.6, half)):
        ribs += Manifold.batch_hull([box(-0.1, 0, y0, y1, 5, 34), box(0, 30, y0, y1, 5, 5.2)])
    return plate + foot + ribs


def y_idler(axle: float = M3, gap: float = 10.0, axle_height: float = 22.0) -> Manifold:
    """A fork for the Y belt's idler on the front cross member. MEASURE the Anet's idler: bearing width and bolt."""
    part = box(-24, 24, 0, 20, 0, 6)
    for x in (-17, 17):
        part -= rod([x, 10, -1], [0, 0, 1], 8, M5)
    for sign in (-1, 1):
        x0, x1 = sorted((sign * gap / 2, sign * (gap / 2 + 4.5)))
        part += box(x0, x1, 0, 20, 5.9, axle_height + 8)
    part -= rod([-12, 10, axle_height], [1, 0, 0], 24, axle)
    return part


def camera_mount() -> Manifold:
    """A plate under the end of the camera arm. Raspberry Pi Camera Module 3: holes 21 x 12.5 mm, M2."""
    part = box(-19, 19, 0, 64, 0, 4)
    for y in (10, 30):
        part -= rod([0, y, -1], [0, 0, 1], 6, M5)                             # into the arm's T-slot above
    cx, cy = 0.0, 50.0
    for dx in (-10.5, 10.5):
        for dy in (-6.25, 6.25):
            part += rod([cx + dx, cy + dy, -3], [0, 0, 1], 3.01, 5.0)         # standoffs on the underside
            part -= rod([cx + dx, cy + dy, -4], [0, 0, 1], 9, 1.8)            # M2 cuts its own thread
    return part


def phone_tray(phone: tuple[float, float, float] = (152.2, 71.8, 8.9), window: tuple[float, float] = (38.0, 72.0)) -> Manifold:
    """A tray for a phone used as the machine's camera, bolted on top of the end of the camera arm. The phone lies
    across the arm, screen up, with its cameras over the window. Defaults are a Pixel 6a: MEASURE yours, case and all,
    and where its main lens sits from the top edge (`window` is from the phone's middle towards its top)."""
    length, width, thick = phone[0] + 1.0, phone[1] + 1.0, phone[2]
    part = box(-length / 2 - 2, length / 2 + 2, -width / 2 - 2, width / 2 + 2, 0, 5 + min(thick, 6.0))
    part -= box(-length / 2, length / 2, -width / 2, width / 2, 5, 30)                  # the phone's bed
    part -= box(window[0], window[1], -width / 2 + 4, width / 2 - 4, -1, 6)             # the lenses look down through this
    part -= box(-length / 2 - 3, -length / 2 + 1, -8, 8, 5, 30)                         # charging cable
    part -= box(-20, 30, width / 2 - 1, width / 2 + 3, 5, 30)                           # side buttons stay free
    for y in (-24, 24):                                                                 # into the arm's top slot
        part -= rod([0, y, -1], [0, 0, 1], 7, M5)
        part -= rod([0, y, 1.8], [0, 0, 1], 6, 9.8)                                     # heads sit below the phone
    return part


def clamp_base(servo: Servo = Servo(), tongue: float = 22.0) -> Manifold:
    """Holds a page clamp's servo just outside the bed plate's edge. The tongue lies on the plate (plate edge at
    X = 0, plate top at Z = 0); the servo hangs beside the plate with its shaft along Y, a little above the paper."""
    wall = 2.4
    shaft_z = 7.0
    body_top = shaft_z + servo.shaft_from_end
    body_bottom = body_top - servo.length
    x0, x1 = 1.0, 1.0 + servo.width + 2 * wall
    cradle = box(x0, x1, 0, servo.depth, body_bottom - 6.0, body_top + 6.0)
    cradle -= box(x0 + wall, x1 - wall, -1, servo.depth + 1, body_bottom, body_top)
    cradle -= box(x0 + wall + 3, x1 - wall - 3, -1, 6, body_bottom - 7, body_bottom + 1)      # cable way
    for z in (body_top + servo.ear, body_bottom - servo.ear):
        cradle -= rod([(x0 + x1) / 2, servo.depth - 8, z], [0, 1, 0], 10, 1.7)
    part = cradle + box(-tongue, x0 + 0.1, 0, servo.depth + 14, 0, 3)
    for y in (6, servo.depth + 8):
        part -= rod([-tongue / 2 - 2, y, -1], [0, 0, 1], 5, M3)
    return part


def clamp_finger(servo: Servo = Servo(), length: float = 52.0) -> Manifold:
    """The blade a clamp servo turns down onto the page's edge. Pushes onto the servo's shaft; glue a strip of
    felt or silicone under the tip."""
    hub = rod([0, 0, 0], [0, 0, 1], 6, 12.0)
    blade = Manifold.batch_hull([rod([0, 0, 0], [0, 0, 1], 2.5, 9.0), rod([-length, 0, 0], [0, 0, 1], 2.5, 7.0)])
    part = hub + blade
    part -= rod([0, 0, 2.2], [0, 0, 1], 5, servo.spline - 0.1)                # the shaft's splines bite into this
    part -= rod([0, 0, -1], [0, 0, 1], 8, 2.2)                                # the servo's own screw
    return part


def tool_bracket(servo: Servo = Servo()) -> Manifold:
    """Carries the cup-and-roller servo on the X carriage, beside the pen head. Shaft along Y, pointing forward."""
    wall = 2.4
    plate = box(-18, 18, 0, 4, 0, 46)
    for x in (-10, 10):
        plate -= slot([x, -1, 9], [x, -1, 15], [0, 1, 0], 6, M3)
        plate -= slot([x, -1, 32], [x, -1, 38], [0, 1, 0], 6, M3)
    end = 5.0                                                                  # thick end walls take the ear screws
    x0, x1 = -servo.length / 2 - end, servo.length / 2 + end
    z0 = -servo.width - 2 * wall
    cradle = box(x0, x1, 0, servo.depth + 4, z0, 0.1)
    cradle -= box(-servo.length / 2, servo.length / 2, 4, servo.depth + 5, z0 + wall, -wall)
    for x in (-servo.length / 2 - servo.ear, servo.length / 2 + servo.ear):
        cradle -= rod([x, servo.depth - 4, z0 + wall + servo.width / 2], [0, 1, 0], 10, 1.7)
    return plate + cradle


def tool_arm(servo: Servo = Servo(), reach: float = 46.0, cup_stem: float = M5) -> Manifold:
    """One arm, two tools. Level, both are stowed. Turned a quarter one way the suction cup points down; the
    other way, the roller. `reach` is from the shaft to the cup's seat: set it so the cup's lip is level with
    the pen tip when down."""
    hub = rod([0, 0, 0], [0, 0, 1], 7, 13.0)
    beam = box(-reach, reach, -4, 4, 0, 5)
    # Cup end: a block with a hole along the arm for the cup's hollow stem, and a flat for its nut.
    cup = box(-reach - 10, -reach + 2, -6, 6, 0, 12)
    cup -= rod([-reach - 11, 0, 6], [1, 0, 0], 14, cup_stem)
    # Roller end: a fork for a short roller on an M3 bolt, across the arm.
    fork = box(reach - 2, reach + 12, -11, 11, 0, 9) - box(reach + 2, reach + 13, -8, 8, -1, 10)
    fork -= rod([reach + 7, -12, 4.5], [0, 1, 0], 24, M3)
    part = hub + beam + cup + fork
    part -= rod([0, 0, 2.6], [0, 0, 1], 6, servo.spline - 0.1)
    part -= rod([0, 0, -1], [0, 0, 1], 9, 2.2)
    return part


def head_adapter(width: float = 106.0, height: float = 52.0) -> Manifold:
    """A flat plate between the X carriage and the pen head. The head bolts to its left end, which puts the pen
    tip within about 5 mm of the carriage's middle instead of 55 mm to one side, so the bed can sit central
    between the Z towers. In the pen head's own axes: this plate is X -26..80, Y -6..0, Z 4..56.
    The long slots take whatever bolt pattern the Anet's carriage has: MEASURE it and use two or more."""
    part = box(-26, -26 + width, -6, 0, 4, 4 + height)
    for x in (-19, -7):                                   # the pen head's four bolts; M3 nuts in the back
        for z in (12, 46):
            part -= rod([x, -7, z], [0, 1, 0], 8, M3)
            part -= rod([x, -7, z], [0, 1, 0], 3.4, 6.6)  # nut pocket (round: glue the nut, or use a washer and nut)
    for z in (20, 32, 44):
        part -= slot([18, -7, z], [72, -7, z], [0, 1, 0], 8, M3)
    return part


# name: (how many, the solid, which model axis points up on the printer, what it is for)
def catalogue() -> dict[str, tuple[int, Manifold, str, str]]:
    return {
        **{f"notebook_strap_{sheets}": (2, notebook_strap(length, marks), "z", f"TPU: holds a notebook of {sheets} sheets on the old plotter's plate, over its margins")
           for sheets, (length, marks) in STRAPS.items()},
        "rod_clamp": (4, rod_clamp(), "y", "Y rods on the front and back cross members"),
        "rod_socket_low": (2, rod_socket(False), "z", "foot of each Z rod, on the middle cross member"),
        "rod_socket_top": (2, rod_socket(True), "z", "top of each Z rod, under the top beam"),
        "motor_mount": (3, motor_mount(), "y", "two Z motors on the uprights, the Y motor on the back cross member"),
        "y_idler": (1, y_idler(), "z", "Y belt idler on the front cross member"),
        "camera_mount": (1, camera_mount(), "z", "Raspberry Pi camera under the end of its arm (only if no phone is used)"),
        "phone_tray": (1, phone_tray(), "z", "phone as the camera, on top of the end of the camera arm"),
        "clamp_base": (2, clamp_base(), "y", "page clamp servos at the bed plate's side edges"),
        "clamp_finger": (2, clamp_finger(), "z", "page clamp blades"),
        "head_adapter": (1, head_adapter(), "y", "between the X carriage and the pen head; centres the pen"),
        "tool_bracket": (1, tool_bracket(), "y", "cup and roller servo on the X carriage"),
        "tool_arm": (1, tool_arm(), "z", "suction cup at one end, roller at the other"),
    }


def problems(name: str, part: Manifold, bed=(220.0, 220.0, 250.0)) -> list[str]:
    """What would stop a part from printing or working."""
    found = []
    if len(part.decompose()) != 1:
        found.append(f"{name} is in {len(part.decompose())} pieces")
    box_ = part.bounding_box()
    extent = sorted(np.array(box_[3:]) - np.array(box_[:3]))
    if any(a > b for a, b in zip(extent, sorted(bed))):
        found.append(f"{name} does not fit the printer: {extent}")
    if part.volume() < 500:
        found.append(f"{name} is nearly empty")
    return found
