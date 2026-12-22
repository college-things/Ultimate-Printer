"""Writes SHOPPING.md from the machine model, so the list follows your measurements.

    .venv/bin/python cad/shopping.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import machine

m = machine.Machine.load()
phone = m.camera != "pi3"
rows = lambda items: ["| Count | Item | Note |", "|---|---|---|"] + [f"| {c} | {i} | {n} |" for c, i, n in items]
out = ["# Shopping list", "",
       "Written by `cad/shopping.py` from `config/measurements.json`. **Do the measuring in BUILD.md stage 0 before buying "
       "extrusion or rods**: their lengths follow from your printer's own parts.", "",
       "## To write today on the old plotter", "", "Nothing. A pen and grid paper.", "",
       "## For stages 1 to 4 (Klipper, pen head, camera, on the Anet as it stands)", ""]
out += rows([
    (1, "Raspberry Pi 4 or Zero 2 W, with supply and SD card", "runs Klipper"),
    (2, "TMC2209 stepper drivers", "X and Y"),
    *([] if phone else [(1, "Raspberry Pi Camera Module 3, with a 300 mm ribbon", "standard lens, not wide"), (1, "LED ring, 12 V", "camera light")]),
    *([(1, "the IP Webcam app on the phone", "free; the phone is the camera"), (1, "USB charger and cable for the phone", "it stays on the arm, powered")] if phone else []),
    (1, "SG90 servo", "pen lift"),
    (1, "optical endstop", "paper sensor, unless the old plotter has a spare"),
    (1, "5 V 3 A regulator (UBEC)", "servo power"),
    (1, "PETG filament, 1 kg", "all printed parts, about 450 g"),
    ("", "M3 screws and nuts, assorted", "pen head, adapter"),
])
out += ["", "## For the wide frame (stage 5)", ""]
out += rows([*[(c, f"2020 extrusion, {l:.0f} mm", p) for c, l, p in m.cut_list()],
             (16, "2020 corner brackets", "with M5 bolts and T-nuts"),
             (30, "M5 x 10 bolts and T-nuts", "for the printed brackets"),
             (2, f"8 mm hardened rod, {m.x_rod:.0f} mm", "new X rods"),
             (1, "GT2 belt, 6 mm wide, 1.3 m", "X axis"),
             (1, f"plate {m.plate_width:.0f} x {m.plate_depth:.0f} x {m.plate_thickness:.0f} mm", "aluminium composite or plywood"),
             (4, "standoffs, 10 mm, M3", "plate on the bed carriage")])
out += ["", "## For the page turner (stage 6)", ""]
out += rows([(3, "SG90 servos", "two clamps, one tool arm"), (1, "12 V mini vacuum pump", "diaphragm type"),
             (1, "12 V solenoid air valve, normally closed", "vents the cup"), (1, "bellows suction cup, 10 to 15 mm, hollow M5 stem", ""),
             (1, "silicone tube, 4 mm bore, 1 m, and a T piece", ""), (2, "1N4007 diodes", "across pump and valve"),
             (1, "short soft roller", "silicone tube over an M3 x 25 bolt"), ("", "felt or silicone strip", "under the clamp fingers")])
total = "90 to 130" if phone else "110 to 160"
out += ["", f"Rough total for everything new: {total} USD (an estimate; the Pi and extrusion are most of it).", ""]
(Path(__file__).resolve().parent.parent / "SHOPPING.md").write_text("\n".join(out))
print("SHOPPING.md written")
