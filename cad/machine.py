"""The whole machine as numbers: where everything sits, what to cut, what to buy, and whether it can work.

Axes: X across the machine (0 at its centre), Y from the front (negative) to the back, with the pen's line
at Y = 0, Z up from the table. The bed carries the notebook under the pen's line; the camera hangs behind it.

    .venv/bin/python cad/machine.py      prints the checks, the cut list and the parts count

Change a number in `Machine`, run again, and the checks say what no longer fits.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, fields
from pathlib import Path

MEASUREMENTS = Path(__file__).resolve().parent.parent / "config" / "measurements.json"

# name: (degrees seen along the long side and the short side, pixels along the long side,
#        lens to the side of the arm's centre line, lens above the top beam's underside)
CAMERAS = {
    "pixel6a": ((64.0, 50.0), 4032, 55.0, 28.0),     # phone lying across the arm on its printed tray, lens down
    "pi3": ((66.0, 41.0), 4608, 0.0, 8.0),           # Raspberry Pi Camera Module 3 under the arm
}


@dataclass
class Machine:
    # The notebook, lying open. MEASURE yours.
    page_width: float = 170.0
    page_height: float = 205.0
    notebook_thickness: float = 8.0        # both stacks together, at the thicker side
    margin: float = 8.0                    # nearest the pen writes to a page's outer edge

    # From the Anet A8. MEASURE: batches differ.
    old_x_rod: float = 436.0               # becomes a Y rod here
    z_rod: float = 380.0
    lead_screw: float = 345.0
    x_end_height: float = 60.0             # the moulded X end, along its Z rod
    x_end_depth: float = 22.0              # how far a new X rod pushes into each X end
    x_end_inboard: float = 30.0            # from the Z rod's centre to where the carriage must stop
    carriage_width: float = 62.0           # the Anet's X carriage, along the rods
    bed_bearing_span: float = 125.0        # outer faces of the bed carriage's bearings, along Y
    bed_carriage_height: float = 18.0      # Y rod centre to the top of the carriage plate
    motor_height: float = 40.0

    # New.
    x_rod: float = 550.0
    plate_width: float = 380.0
    plate_depth: float = 280.0
    plate_thickness: float = 6.0
    plate_standoff: float = 10.0
    page_front: float = 65.0               # plate's front edge to the notebook's bottom edge
    clamp_outside: float = 20.0            # how far a page clamp's servo stands out beyond the plate's edge
    upright: float = 440.0
    side_rail: float = 480.0
    extrusion: float = 20.0
    rod_axis_height: float = 14.0          # rod_clamp: rod centre above the extrusion
    camera_behind: float = 135.0           # camera's distance behind the pen's line
    camera: str = "pixel6a"                # which camera: see CAMERAS

    # The pen head and the turn.
    pen_from_carriage_centre: float = 6.0   # with the head adapter; without it the tip is 55 mm to the right
    beam_back: float = 40.0                # rearmost part of the X beam behind the pen's line
    beam_above_paper_at_photo: float = 70.0
    grab_from_spine: float = 100.0
    turn_lift: float = 0.85                # arc height as a share of the grab distance (pageturn.py)

    @classmethod
    def load(cls, path: Path = MEASUREMENTS) -> "Machine":
        """The machine with your own measurements, from config/measurements.json. Anything not in the file keeps
        its default; a name the model does not know is an error, so a typing slip cannot pass unnoticed."""
        if not path.exists():
            return cls()
        values = {k: v for k, v in json.loads(path.read_text()).items() if not k.startswith("_")}
        unknown = set(values) - {f.name for f in fields(cls)}
        if unknown:
            raise ValueError(f"{path.name}: unknown measurement(s) {sorted(unknown)}")
        return cls(**values)

    @property
    def camera_fov(self) -> tuple[float, float]:
        return CAMERAS[self.camera][0]

    @property
    def camera_pixels(self) -> int:
        return CAMERAS[self.camera][1]

    @property
    def camera_aside(self) -> float:
        return CAMERAS[self.camera][2]

    # ---- derived ----
    @property
    def spread(self) -> float:
        return 2 * self.page_width

    @property
    def frame_inner(self) -> float:
        """Clear width between the two uprights."""
        return self.z_rod_spacing + 2 * 34.0      # each Z rod stands about 34 mm inside its upright

    @property
    def z_rod_spacing(self) -> float:
        return self.x_rod - 2 * self.x_end_depth + 2 * 12.0     # Z rods sit about 12 mm outboard of the X rods' ends

    @property
    def x_travel(self) -> float:
        return self.z_rod_spacing - 2 * self.x_end_inboard - self.carriage_width

    @property
    def y_travel(self) -> float:
        return self.old_x_rod - 2 * 20.0 - self.bed_bearing_span      # 20 mm of each end is in a clamp

    @property
    def y_needed(self) -> float:
        return self.page_height + 2 * 5.0 + 20.0     # the page, 5 mm past each end, and room to park for a photo

    @property
    def paper_height(self) -> float:
        """Top of the notebook above the table."""
        return (self.extrusion + self.rod_axis_height + self.bed_carriage_height + self.plate_standoff
                + self.plate_thickness + self.notebook_thickness)

    @property
    def z_travel(self) -> float:
        return self.z_rod - 2 * 15.0 - self.x_end_height

    @property
    def z_needed(self) -> float:
        return self.grab_from_spine * self.turn_lift + 25.0

    @property
    def camera_height(self) -> float:
        """Lens above the paper."""
        return self.upright + CAMERAS[self.camera][3] - self.paper_height

    @property
    def camera_view(self) -> tuple[float, float]:
        return tuple(2 * self.camera_height * math.tan(math.radians(a / 2)) for a in self.camera_fov)

    @property
    def hidden_strip(self) -> float:
        """How far behind the pen's line the paper stays hidden under the X beam, seen from the camera."""
        h, H, c = self.beam_above_paper_at_photo, self.camera_height, self.camera_behind
        return (self.beam_back - c * h / H) / (1 - h / H)

    def checks(self) -> list[tuple[bool, str]]:
        m = self
        out = []
        need_x = m.spread - 2 * m.margin
        out.append((m.x_travel >= need_x, f"X travel {m.x_travel:.0f} mm; both pages need {need_x:.0f}"))
        # The pen is off-centre on the carriage, so its reach is shifted, not the bed.
        reach_left = -m.x_travel / 2 + m.pen_from_carriage_centre
        reach_right = m.x_travel / 2 + m.pen_from_carriage_centre
        shift = (reach_left + reach_right) / 2
        out.append((abs(shift) <= (m.frame_inner - m.plate_width - 2 * m.clamp_outside) / 2,
                    f"pen reaches X {reach_left:.0f}..{reach_right:.0f}: the bed plate sits {shift:.0f} mm right of centre"))
        clear = m.z_rod_spacing - 2 * 20.0 - (m.plate_width + 2 * m.clamp_outside) - 2 * abs(shift)
        out.append((clear >= 10, f"bed plate with clamps passes between the Z towers with {clear / 2:.0f} mm a side"))
        out.append((m.plate_width >= m.spread + 2 * 15, f"plate {m.plate_width:.0f} mm wide; notebook {m.spread:.0f} plus 15 mm a side for the clamps' tongues"))
        out.append((m.y_travel >= m.y_needed, f"Y travel {m.y_travel:.0f} mm on the old X rods; needed {m.y_needed:.0f}"))
        out.append((m.plate_depth >= m.page_front + m.page_height + 8, f"plate {m.plate_depth:.0f} mm deep; needs {m.page_front + m.page_height + 8:.0f}"))
        out.append((m.z_travel >= m.z_needed, f"Z travel {m.z_travel:.0f} mm; a page turn needs {m.z_needed:.0f}"))
        screw_reach = m.lead_screw - 20.0
        out.append((screw_reach >= m.z_needed + m.x_end_height / 2, f"Z screws lift {screw_reach:.0f} mm from the couplers; needed {m.z_needed + m.x_end_height / 2:.0f}"))
        beam_top = m.paper_height + m.z_needed + m.x_end_height
        out.append((beam_top <= m.upright - 5, f"beam's top reaches {beam_top:.0f} mm in a turn; top beam is at {m.upright:.0f}"))
        view = m.camera_view
        need_view = m.spread + 20 + 2 * m.camera_aside
        out.append((view[0] >= need_view and view[1] >= m.page_height + 20,
                    f"{m.camera} at {m.camera_height:.0f} mm sees {view[0]:.0f} x {view[1]:.0f} mm; the spread needs {need_view:.0f} x {m.page_height + 20:.0f}"
                    + (f" (lens {m.camera_aside:.0f} mm off centre)" if m.camera_aside else "")))
        density = m.camera_pixels / view[0]
        out.append((density >= 8, f"{density:.1f} camera pixels per mm ({0.42 * density:.1f} across a pen line)"))
        # At the photo position the page's bottom edge must be clear of the strip the beam hides.
        page_front_at_photo = m.page_front - self.photo_pen_on_plate
        out.append((page_front_at_photo >= m.hidden_strip + 3,
                    f"beam hides {m.hidden_strip:.0f} mm behind the pen's line; the page starts {page_front_at_photo:.0f} mm behind it at the photo position"))
        view_back = m.camera_behind + view[1] / 2
        out.append((page_front_at_photo + m.page_height <= view_back - 5,
                    f"page's top edge is {page_front_at_photo + m.page_height:.0f} mm behind the line; the camera sees to {view_back:.0f}"))
        # The lifted page must not reach the camera.
        out.append((m.camera_height - m.grab_from_spine > 60, f"a lifted page stays {m.camera_height - m.grab_from_spine:.0f} mm below the camera"))
        return out

    @property
    def photo_pen_on_plate(self) -> float:
        """With the bed fully back, the pen stands this far in from the plate's front edge."""
        return self.page_front - 5.0 - 20.0         # y = 0 is 20 mm in front of the lowest line the pen writes

    def cut_list(self) -> list[tuple[int, float, str]]:
        m = self
        cross = m.frame_inner
        return [
            (2, m.side_rail, "side rails, front to back"),
            (3, cross, "cross members: front (Y idler), middle (Z rod feet), back (Y motor)"),
            (2, m.upright, "uprights, on the side rails at the pen's line"),
            (1, cross + 2 * m.extrusion, "top beam, across the uprights"),
            (1, m.camera_behind + 60.0, "camera arm, back from the top beam"),
        ]

    def parts(self) -> dict[str, list[tuple[int, str]]]:
        """Every part, one line each. Screws, nuts and washers are left out everywhere."""
        return {
            "from the Anet A8": [
                (4, "NEMA 17 motors (X, Y, two Z)"), (4, "motor cables"), (1, "MKS Gen v1.4 board"), (2, "stepper drivers (Z)"),
                (1, "power supply"), (1, "mains lead and switch"), (1, "LCD with encoder"), (2, "LCD ribbon cables"),
                (3, "endstops (X, Y, Z)"), (3, "endstop cables"),
                (2, "X ends"), (1, "X carriage"), (1, "bed carriage plate with belt clamp"),
                (11, "LM8UU bearings (4 in the X ends, 3 or 4 each in the two carriages: COUNT yours)"),
                (2, "Z rods"), (2, "old X rods, now the Y rods"), (2, "lead screws"), (2, "lead screw nuts"), (2, "Z couplers"),
                (2, "GT2 pulleys"), (2, "belt idlers"), (1, "Y belt"), (1, "cable chain"), (1, "USB cable"),
            ],
            "new, bought": [
                (9, "pieces of 2020 extrusion (see the cut list)"), (2, f"8 mm rods, {self.x_rod:.0f} mm"),
                (1, "GT2 belt, 1.3 m, for X"), (1, "bed plate"), (2, "TMC2209 drivers"), (4, "SG90 servos"), (1, "12 V vacuum pump"),
                (1, "12 V solenoid valve"), (1, "bellows suction cup with tube"), (1, "Raspberry Pi"),
                (1, "optical sensor for the pen's paper flag"),
                *([(1, "Camera Module 3 with cable"), (1, "LED ring")] if self.camera == "pi3" else []),
            ],
            "new, printed": [
                (1, "pen head"), (1, "head adapter"), (4, "rod clamps"), (4, "rod sockets"), (3, "motor mounts"), (1, "Y idler fork"),
                (1, "camera mount" if self.camera == "pi3" else "phone tray"), (2, "page clamp bases"), (2, "page clamp fingers"), (1, "tool bracket"), (1, "tool arm"),
            ],
            "frame joints (fastening hardware)": [(16, "2020 corner brackets")],
        }

    def reuse(self, count_joints: bool = False) -> tuple[int, int, float]:
        """(reused, total, share) by count of parts. Corner brackets are fastening hardware like the screws;
        `count_joints` counts them as parts anyway."""
        groups = self.parts()
        reused = sum(n for n, _ in groups["from the Anet A8"])
        total = sum(n for name, group in groups.items() for n, _ in group if count_joints or not name.startswith("frame joints"))
        return reused, total, reused / total


def report(machine: Machine | None = None) -> bool:
    machine = machine or Machine.load()
    ok = True
    print("Checks")
    for passed, text in machine.checks():
        ok &= passed
        print(f"  {'ok  ' if passed else 'FAIL'} {text}")
    print("\n2020 extrusion")
    total = 0.0
    for count, length, purpose in machine.cut_list():
        total += count * length
        print(f"  {count} x {length:.0f} mm  {purpose}")
    print(f"  total {total / 1000:.2f} m")
    print()
    for group, items in machine.parts().items():
        print(f"{group}: {sum(n for n, _ in items)}")
        for count, name in items:
            print(f"  {count} x {name}")
    reused, total_parts, share = machine.reuse()
    _, with_joints, strict = machine.reuse(count_joints=True)
    print(f"\n{reused} of {total_parts} parts come from the Anet A8: {share:.0%} "
          f"({strict:.0%} of {with_joints} if the frame's corner brackets are counted as parts too)")
    return ok


if __name__ == "__main__":
    import sys
    sys.exit(0 if report() else 1)
