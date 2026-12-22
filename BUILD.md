# Building and starting the machine

Start with "Today" below: it needs nothing new. Then do the numbered stages in order. Each ends with a check; do not go on until it passes. Stages 1 to 4 use the Anet A8 as it stands and write one page at a time. The wide frame and page turner come last.

Nothing below has been done on real hardware yet. Values marked MEASURE or VERIFY in `klipper/printer.cfg`, `klipper/macros.cfg` and `config/*.json` are starting points.

## Connecting the machine to Claude

Claude drives the machine through a connector in this folder (`.mcp.json`, `writemachine/mcp_server.py`). Open this folder in Claude Code, approve the `write-machine` server when asked, and say what you want written. Claude then has tools to prepare a page, show it to you, home, run the pen round the text's edge with the pen up, write, stop, and check a photo of the result.

| Machine | How it connects | Say to Claude |
|---|---|---|
| Nothing plugged in | simulation: commands are accepted and recorded | "connect to the simulated machine" |
| The old plotter as it stands | USB cable to this Mac | "connect to the old plotter" |
| The rebuilt machine | the Pi on your network, running Klipper and Moonraker | "connect to the machine at http://<pi address>" |

The choice is kept in `config/connection.json`. Tools that move the machine refuse until it is homed, refuse anything outside its travel, and Claude Code asks you before each one unless you allow them for good. `scripts/try_connector.py` runs the whole conversation against the simulation.

Proven so far: the connector over the real protocol with the simulated machine. Not yet with a plotter on the cable.

## Today: write on the plotter as it stands

No new parts, no firmware change, no camera. The old SimplePlotter firmware stays on the board and the pen is lifted by the Z screw. It is slower and plainer than the rebuilt machine will be: the firmware stops at the end of every segment and the pen cannot land while moving. What it answers is the first question that matters: does Inkwell's handwriting, drawn by a real pen, look like handwriting.

Never run on the real plotter yet; tested against a stand-in that answers like the firmware.

Either ask Claude ("connect to the old plotter and write this: ...") or use the commands below yourself.

1. Plug the plotter into this Mac and switch it on. `wm ports` should list one port.
2. `wm prepare --text samples/notes.txt --pages grid-a --out out/job --tries 4`. Keep the text to about a third of a page: the old bed is 234 x 191 mm.
3. Tape grid paper flat on the bed. Fit the pen so it just touches the paper at Z 0.5 and clears it at Z 3 (the firmware's own pen heights; `--pen-down` and `--pen-up` change them).
4. `wm plot out/job/page1.json --port <port> --origin 30,170`. It says where it will write, homes, runs the pen round the edge of the text with the pen **up**, and asks before any ink goes down. `--origin` is the machine X,Y of the text's top left corner. Ctrl-C stops and lifts the pen.
5. If the writing comes out mirrored top to bottom, add `--y-down`.
6. Photograph the page with a phone, straight on, whole page in view: `wm check out/job/page1.json --photo photo.jpg`. It reports how much of the planned line carries ink, late starts and line width. The paper may lie anywhere and a little askew; the writing is searched for on the photo.

**Set the pen first with a tuning sheet.** Ask Claude to "write a tuning sheet": eight rows of the same test line, each at a different pen height, lightest first, with three corner marks. Photograph it, give Claude the photo, and it names the lightest row whose line is whole and keeps that height. On notebook paper keep the sheet clear of the red margin line. Rehearsed on a real notebook photo with a pretend pen (it picked the right row); not yet with real ink.

Look at: gaps at the start of strokes (pen too high or dry), blobs at corners (the firmware's stop at every point; Klipper removes this), whether a person reads it without being told what it says.

## 0. Measure

Write these into `config/measurements.json` (the names are explained in `cad/machine.py`), then run `.venv/bin/python cad/build.py` and `.venv/bin/python cad/shopping.py`. The checks, cut list, STL files and shopping list all follow from that one file.

- Length of the X, Y and Z rods and the Z screws.
- Teeth on the X and Y pulleys (the old firmware assumed 20; stock A8 pulleys have 16).
- Width and height of one page of the notebook, and the cell size of its grid (5 mm is assumed).
- Diameter of the pen barrel where it will be clamped.

## 1. Klipper

Parts: Raspberry Pi (4 or Zero 2 W), two TMC2209 drivers. What to buy for every stage is in [SHOPPING.md](SHOPPING.md); how it is wired is in [WIRING.md](WIRING.md).

1. Install Klipper, Moonraker and a camera streamer on the Pi (KIAUH or MainsailOS does all three).
2. Build the firmware for `atmega2560`, 16 MHz, and flash the MKS Gen v1.4 over USB.
3. Swap the X and Y drivers for TMC2209 with the jumpers set to 1/16. Set their current before fitting the motors.
4. Copy `klipper/printer.cfg` and `klipper/macros.cfg` to `~/printer_data/config/`. Put the board's serial path in `[mcu]`.
5. Move the Z optical sensor to the top of the Z travel.
6. Until the paper sensor is fitted, comment out `[probe]` and the two `FIND_PAPER` macros.

Check: `G28` homes X to the right, Y to the front and Z upwards. `G1 X100`, `G1 Y100`, `G1 Z50` each move 100, 100 and 50 mm measured with a ruler, in the directions named in the configuration's comments. If a distance is off by 25%, the pulleys have 16 teeth: set `rotation_distance: 32`.

## 2. Pen head

Parts: SG90 servo, one M3 screw for the pen, four M3 bolts for the carriage, PETG.

1. Set `pen_diameter` in `cad/pen_head.py` to your pen and run it. It writes `cad/out/pen_head.stl`, already laid on its back for printing, and stops with a message if anything would rub.
2. Print on the K1 in PETG, 4 walls, 40% infill, with supports: the leaves, the servo cradle and the sensor arm all stand clear of the bed. Take the supports off the leaves gently.
3. Print `head_adapter.stl`. Bolt it to the X carriage through whichever of its slots meet the carriage's holes, then bolt the pen head to its left end. Fit the servo in the cradle with its horn pointing at the moving block, under the lift tab.
4. Fit the pen so its tip is the lowest point of the head by at least 10 mm.
5. In `macros.cfg`, set `pen_up` so the horn raises the block about 2.5 mm, and `pen_down` so the horn drops clear of the tab.
6. Fit the optical sensor on the slotted arm so the flag just leaves it when the block rises 0.3 mm. Enable `[probe]` and `FIND_PAPER`.

Check: `PEN_DOWN` then `PEN_UP` moves the block freely with no sticking. `FIND_PAPER X=110 Y=110` over a sheet stops at the paper and reports a height; repeated five times, the heights agree within 0.05 mm. Then `G1 Z12` with the pen down rests the tip on the paper.

## 3. First writing, no camera

1. `wm prepare --text samples/notes.txt --pages grid-a --out out/job`
2. Tape a sheet of grid paper square on the bed. Jog the pen tip to where the page's top left should be and note X and Y.
3. `wm gcode out/job/page1.json --origin X,Y --out out/job/page1.gcode`. The command refuses pages that do not fit the bed.
4. Run `FIND_PAPER` over the sheet, then the file.

Check: every word is whole, with no gaps at the start of strokes and no blobs where the pen lands. If starts are missing, raise `land_lead_mm` or `press_mm` in `profiles/default.json`; if the line is fat, lower `press_mm`. A person who has not seen the text reads the first ten words.

## 4. Camera

Parts: a camera about 400 mm above the bed, on a temporary mast while the old frame is in use. Either a Pi Camera Module 3 with an LED ring, or a phone.

**A phone as the camera (the default: Pixel 6a).** Install the IP Webcam app, start its server, and note the address it shows. Print `phone_tray.stl`; it bolts on top of the end of the camera arm and the phone lies across it, screen up, lenses over the window, charger plugged in. In the app set the resolution to full, focus to fixed once the page is sharp, and exposure locked. Tell Claude "connect with the phone camera at http://<address>:8080". The handwriting AI does not run on the phone: Inkwell is Apple-only and stays on the Mac; the phone takes the pictures. Phone path tested against a stand-in server, not against the app itself.

1. Mount the camera looking straight down at the middle of the bed. Lock focus and exposure.
2. On the old frame the camera sits wherever it sees the whole bed: set `photo_x`, `photo_y` and `photo_z` in `macros.cfg` to a position that leaves the bed clear, and use the same Y for `--bed-y` below. On the new frame the defaults apply (bed fully back, Y 0).
3. `wm dots --out out/dots.gcode`, tape plain paper flat on the bed, run the file.
4. `PARK_FOR_PHOTO`, save a snapshot, then `wm calibrate snapshot.jpg --height <lens height> --centre <bed X,Y under the lens> --bed-y <photo_y>`.

Check: the fit error printed is under 0.3 mm.

Then a page on the grid:

1. Put the notebook on the bed, crooked on purpose. Photograph it.
2. `tools/inkplan/inkplan scan --photo snapshot.jpg --crop x,y,w,h --name page --out out/scan` with the crop round one page.
3. `wm prepare --text ... --pages out/scan/page --out out/job` lays the text out on that page's own grid.
4. `wm gcode out/job/page1.json --mesh out/scan/page.json --surface <paper height above the bed> --out out/job/page1.gcode`, run it.
5. Photograph again, scan again, and `wm check out/job/page1.json --seen out/scan/after.ink.png --mesh out/scan/after.json --apply`.

Check: every line sits on its grid row within 0.3 mm across the whole page. The check's `dx` and `dy` fall below 0.15 mm by the third page.

## 5. Wide frame

Run `.venv/bin/python cad/build.py` first. It checks that the machine fits together with your numbers, prints the cut list and the parts list, and writes every STL to `cad/out/`. Put your measurements from stage 0 into `Machine` in `cad/machine.py` before cutting anything: the defaults are typical Anet A8 values, and batches differ.

Buy: 4.5 m of 2020 extrusion cut as listed (nine pieces), 16 corner brackets with T-nuts and M5 bolts, two 8 mm rods 550 mm long, 1.3 m of GT2 belt, a 380 x 280 mm plate (6 mm plywood or aluminium composite).

Print (PETG, 4 walls, 40% infill):

| Part | Count | For |
|---|---|---|
| `rod_clamp` | 4 | Y rods on the front and back cross members |
| `rod_socket_low`, `rod_socket_top` | 2 each | Z rods: on the middle cross member and under the top beam |
| `motor_mount` | 3 | Z motors on the uprights, Y motor on the back cross member |
| `y_idler` | 1 | Y belt idler on the front cross member |
| `camera_mount` | 1 | Camera under the end of its arm |

Order of assembly:

1. Base: two side rails, three cross members (front, under the pen's line, back). Square it by measuring both diagonals.
2. Uprights on the side rails at the pen's line, top beam across them, camera arm back from the middle of the top beam.
3. Y axis: the Anet's old X rods through the bed carriage's bearings, a rod clamp on each end, clamps on the front and back cross members. Slide the clamps until the carriage runs freely end to end, then tighten. Y motor on the back, idler on the front, belt on.
4. Z axis: a low socket on the middle cross member each side, Z rods in, the Anet's X ends on the rods with the new 550 mm X rods and the carriage between them, top sockets under the top beam. Use the assembled beam as the gauge for how far apart the sockets go.
5. Z motors: a motor mount on each upright, slid until the screw runs true through the X end's nut along the whole travel. This is where the Anet's own screw-to-rod distance is taken up; nothing in the model fixes it.
6. Plate on the bed carriage on four 10 mm standoffs, centred 6 mm to the right of the frame's middle (the pen's own offset; the model prints it).
7. Electronics as before. Z sensor at the top. Y switch where the bed is fully **back**.

Check: repeat the checks of stages 1 and 4. Set `position_max` in `printer.cfg` and `config/machine.json` to the travel you measure. Photograph the bed at Y 0: the whole notebook is in view and the beam hides none of the page.

## 6. Page turner

Buy: 12 V mini vacuum pump, 12 V solenoid valve, a 10 to 15 mm bellows suction cup with an M5 hollow stem, silicone tube, three more SG90 servos, a short soft roller (silicone tube on an M3 bolt).

Print: `clamp_base` x 2, `clamp_finger` x 2, `tool_bracket`, `tool_arm`.

1. Page clamps: a base at the middle of each side edge of the plate, tongue on top of the plate, servo hanging outside it. Push a finger onto each servo so that at `clamp_closed` its tip presses the page's edge and at `clamp_open` it stands upright. Glue felt under the tips. The servos stay powered while closed; that is what holds the page.
2. Tool arm: the bracket on the carriage beside the pen head, the arm on its servo. Cup in the block at one end, roller in the fork at the other. Level, both are clear of the paper. Set `cup_down` so the cup points straight down with its lip level with the pen tip, and `roller_down` likewise for the roller.
3. Pump on the bed-heater output, valve teed into the cup's tube on the fan output.
4. Measure and fill in `config/notebook.json`: the spine's X, the page's top Y, where the cup sits against the pen tip (`cup_dx`, `cup_dy`, `cup_dz`).

Test `wm turn` by itself, by hand on the stop button, many times before trusting `wm write`. The clamp and arm parts are first designs: expect to change the finger length, the grab distance and the arc height (`turn_lift` in `pageturn.py`) after watching real pages.

Check: 50 turns in a row in a real notebook, every failure caught by the camera check.

## 7. Unattended

`wm write --out out/job --host http://<pi>` runs the whole job. It has only been exercised against the dry-run driver. Stand next to it for the first jobs.
