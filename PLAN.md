# Write Machine

A plotter that writes Inkwell pages with a real pen in a real notebook, turns the pages itself, checks its own output with a camera and tunes itself from what it sees.

Built from the Anet A8 that became the SimplePlotter, with new parts printed on a Creality K1.

## Where it stands

| Part | State |
|---|---|
| Inkwell page to pen strokes | Built. Measured on a real Inkwell page. |
| Pen tuning sheet | Built: eight rows at different settings plus three corner marks; a photo of it is scored row by row and the lightest whole row is kept. Rehearsed on a real notebook photo with a pretend pen: right row picked, paper 1.5 degrees askew. |
| Phone as camera | Built: a Pixel 6a on a printed tray through the IP Webcam app. Tested against a stand-in server only. |
| Connection to Claude | Built: an MCP server with 22 tools (prepare, show, home, outline, write, stop, photo, check, tuning sheet, turn, profile). Run over the real protocol against a simulated machine; not yet with hardware. |
| Writing on the old plotter as it stands | Built: see README.md. The board answers over USB; nothing written on paper yet. |
| Speed, landing, lifting, pauses | Built and tested. Not yet seen on paper. |
| G-code for Klipper | Built and tested by reading it back. Not yet run on a machine. |
| Camera registration | Built. Tested on a real photo of a blank notebook page, with a pretend camera. |
| Camera checks and learning | Built. Recovered a planted 0.5 mm pen error to within 0.05 mm in rehearsal. |
| Page turning | G-code and the after-turn check are written. Mechanism not built; the least certain part. |
| Klipper configuration | Written from Klipper's RAMPS reference pins. Not yet flashed. |
| Whole machine | Modelled as numbers in `cad/machine.py`: 14 fit and clearance checks pass, cut list and parts count come out of it. Built on assumed Anet dimensions; not yet measured against the real parts. |
| Printed parts | Pen head and 11 other designs (21 pieces) modelled and exported as STL. Each is one piece and fits the K1. None printed or test-fitted. |
| "Write with the machine" in the Inkwell app | Not started. |

Numbers marked (measure) are assumptions to confirm on the bench.

## What already exists

| Piece | Where | What it gives this project |
|---|---|---|
| SimplePlotter | `github.com/deviverr/Pen-Plotter` | The Anet A8 as a pen plotter: X 234 mm, Y 191 mm, Z 203 mm, MKS Gen v1.4, DRV8825 drivers, GT2 belts, T8 Z screws, LCD, endstops. |
| Inkwell | `~/Projects/handwriter_ai` | Layout on the notebook grid, a word bank of about 68,500 drawn words and pieces per hand, read-back, `PageScanner` that maps grid cells to photo pixels. |
| Training data | `~/Projects/inkwell-training` | Hundreds of real page photos of the writer's hand: the reference for "what real looks like". |

Two facts shaped the design:

1. **Inkwell's ink is pixels; a pen needs paths.** Solved in `writemachine/strokes.py` by tracing each finished page, not each word-bank sample: Inkwell hands over the flat ink of a page and the place of each word, and the tracer turns that into ordered strokes. Tracing whole pages keeps everything Inkwell does to a word (joins, size drift, slant, crossed-out slips) and needs no second copy of the word bank.
2. **The SimplePlotter firmware cannot plot handwriting well.** Its 8-line buffer with no look-ahead stops at every segment end, and a page is about 10,000 short segments. The board stays; the firmware becomes Klipper.

## Measured so far

On one real Inkwell page (58 words, the writer's hand, grid paper):

- 344 to 372 strokes, about 6 pen lifts per word, 1.6 m of ink.
- A 0.42 mm pen following the strokes covers 95 to 96% of Inkwell's ink within 0.2 mm, and 99.8% of what it draws lies on Inkwell's ink.
- Inkwell's own recogniser reads every word of its original ink, and 34 to 37 of the 40 words it tests once the pen has redrawn them. **Tracing costs some legibility**: the pen draws every line at full weight, where the original has light, thin joins, and close strokes close up. The recogniser itself varies by two or three words between runs.
- `wm prepare --tries 4` lays the page out four times (Inkwell then picks different samples of each word), reads each back from the pen's version and keeps the best: 39 of 40 on the test page.
- Writing time for that page at a human pace: about 2.5 minutes, which is 23 words a minute.
- Rehearsal on a real photo of a blank grid page: Inkwell found the grid, the text was laid out on it, the G-code was drawn onto the photo with the pen deliberately 0.50 and 0.30 mm off, and the camera check measured 0.47 and 0.29 mm and advised the right correction. Two scans of the same page numbered its cells differently; the software lines them up.

The rehearsal draws clean lines on a photo. It says nothing yet about ink skipping, paper curl, servo timing or belt slack.

## Requirements

- Writes on both pages of an open bound notebook up to 340 × 210 mm. (measure your notebook)
- Text lands on the printed grid wherever the notebook was placed, within about 0.3 mm.
- Ballpoint or gel pen held at a human angle, about 1 N of pen force so the page gets the slight embossing real writing leaves.
- Pen speed and lifts follow human timing.
- Turns pages unattended, detects a failed or double turn, and recovers or stops.
- At least half the parts come from the Anet A8.

## Machine

### Layout: the Anet A8, made wider

Keep the printer's topology: the notebook rides on the Y bed, the pen rides on the X beam, and the two Z screws raise the whole beam.

- The Z axis already lifts the beam 200 mm, so the gantry itself can carry a page over the spine. No separate arm.
- Z also takes up notebook thickness, which changes as pages move from the right stack to the left.
- Motors, rods, bearings, screws, belts, bed carriage, board, screen and power supply carry over.

What changes:

| Change | Why | How |
|---|---|---|
| X travel 234 → 408 mm | An open notebook is about 340 mm wide, and the plate with its clamps (420 mm) must pass between the Z towers. | Two new 8 mm rods, 550 mm, in the Anet's own X ends, and a longer belt. Sag under 1 N at that span is about 0.04 mm. |
| Y travel 191 → 271 mm | A page is 205 mm tall, plus room to park the bed under the camera. | The old X rods (436 mm) become the Y rods. |
| New frame | The acrylic frame is too narrow and too soft. | 4.5 m of 2020 extrusion in nine pieces, standard corner brackets. Printed brackets hold the rods and motors and slide along the slots, so batch differences in the Anet's parts are set at assembly. |
| Bed plate 380 × 280 mm | Holds the open notebook, the two clamps and a scrap strip for priming along its front. | Aluminium composite or 6 mm plywood on the Anet's bed carriage. The heated bed is not used. |
| Pen on the carriage's centre line | With the head bolted straight on, the pen sat 55 mm to one side and the plate would have hit a Z tower. The model caught it. | A printed adapter plate. |
| Z sensor to the top | Homing downwards would drive the pen into the notebook. | Move the optical sensor; the configuration already homes upwards. |

**Before the rebuild**, the A8 as it stands is enough for one page at a time (a single page fits its 220 mm bed). Everything except page turning can be proven on it.

`cad/machine.py` holds every dimension. Change one and it says what no longer fits. `cad/build.py` writes the STL files and a block picture of the assembly (`cad/out/machine.png`).

### Pen head (`cad/pen_head.py`)

One printed part, no slide to buy:

- A fixed block and a moving block joined by two flat leaves. The moving block can only go straight up and down, with no play, and the leaves are the spring: 1.46 N per mm in PETG, so 0.6 mm of press is about 1 N.
- The pen is clamped at 60° to the paper, leaning right like a right hand holds it. Because the block moves vertically, a change in paper height does not move the tip sideways.
- An SG90 servo in a cradle lifts the block with its horn. A lift takes about 40 ms; the Z screws would take 300.
- A flag on the block and a slotted arm for the old optical sensor: when the tip touches paper the flag leaves the sensor. Klipper uses that to find the height of every page (`FIND_PAPER`).
- The pen lands and lifts **while moving**, which gives strokes the tapered starts and tails of written ink.

Later upgrade: a voice coil in place of servo and spring, for force control inside a stroke.

### Page turner

The gantry plus three small parts: a suction cup and a roller on one servo arm on the head, and two servo clamps on the bed. `writemachine/pageturn.py` writes the motion:

1. Bed to the turn position. The right clamp opens.
2. The cup swings down, the head lowers it onto the right page 100 mm from the spine, the pump starts.
3. Z lifts 15 mm and X moves 10 mm inwards so the page bows. A second sheet picked up with it peels off here.
4. X and Z follow an arc over the spine. Z peaks near 97 mm.
5. Past the spine the left clamp opens, the valve vents, the page falls.
6. The roller sweeps from the spine outwards. Both clamps close.
7. The camera photographs the spread. The left page must carry what was just written and the right page must be blank. Two sheets turned: turn one back. None turned: try again. A second failure stops the job.

Expect this to be the least reliable part: stapled spines, first and last sheets and curled paper all behave differently. Step 7 is what makes it safe to leave alone. If bound notebooks prove too unreliable, loose sheets from a stack are far easier and nothing else changes.

### Camera

A Pixel 6a on a printed tray (or a Raspberry Pi Camera Module 3 under it), on an arm reaching **back** from the top beam, 135 mm behind the pen's line and about 390 mm above the paper. The pen head hangs in front of the beam, so from behind nothing is in the way: for a photo the bed runs fully back under the camera. The beam hides only the 18 mm nearest the pen's line, which is plate margin. The phone sees 490 × 366 mm at 8.2 pixels per millimetre, three and a half pixels across a pen line; its lens sits 55 mm to one side of the arm, which the model allows for.

Calibration is one plotted sheet: 54 dots and a key dot that marks the first corner, so it works however the camera is mounted. Paper lying above the bed plate looks larger to the camera; the height from `FIND_PAPER` corrects that.

### Electronics

| Function | Part | Source |
|---|---|---|
| Controller | MKS Gen v1.4 | reused |
| X, Y drivers | TMC2209, standalone | new (DRV8825 distorts microsteps at low speed, which shows as ripple on slow curves) |
| Z drivers | DRV8825 | reused |
| Pen lift, cup and roller arm, two clamps | 4 hobby servos on D11, D6, D5, D4 | new |
| Paper sensor | An optical endstop on the X-max socket | new, or a spare from the old plotter |
| Vacuum pump | 12 V mini pump on the bed-heater output | new part, reused output |
| Vent valve | 12 V solenoid on the fan output | new part, reused output |
| Camera light | LED ring on the hotend output | new part, reused output |
| Motion host | Raspberry Pi 4 or Zero 2 W running Klipper and Moonraker | new |
| Power, screen, endstops, wiring | | reused |

### Parts count

Counted part by part in `cad/machine.py`, leaving screws and nuts out on both sides:

| Group | Parts |
|---|---|
| From the Anet A8 (motors, board, drivers, supply, screen, endstops, X ends, both carriages, bearings, rods, screws, pulleys, belt, cables) | 54 |
| Bought (extrusion, two rods, belt, plate, drivers, servos, pump, valve, cup, Pi, sensor) | 24 |
| Printed | 21 |

**54 of 99, 55%** with a phone as the camera (two fewer parts to buy). If the frame's 16 corner brackets are counted as parts and not as fastening hardware, it is 47%. The bearing count assumes 11 in the Anet; count yours.

Not used from the Anet: the acrylic frame, heated bed, hotend, extruder and its motor, and the two short Y rods.

New parts roughly 110 to 160 USD (an estimate), most of it the Pi, camera and extrusion.

## Software

```
text
  │
  ▼
Inkwell layout (Swift, tools/inkplan)   flat ink of each page + where each word went
  │
  ▼
strokes.py       ink → ordered pen strokes
kinematics.py    speed along each stroke, landing, lifting, pauses
registration.py  page mm → grid cells → camera pixels → machine mm
gcode.py         Klipper G-code, pressure on Z, backlash, reach check
  │
  ▼
driver.py        Moonraker (or a dry run that writes files)
  │
  ▼
verify.py        photo of the result → offset, missing ink, unread words → profile changes
style.py         judge of real against plotted ink, and the search that tunes the style
```

### Tracing (`strokes.py`)

- Thin the ink to a centre line; keep the local width as a pressure hint.
- Where the ink is much wider than one line (a loop that filled in), open its middle so the pen goes round it again.
- Build a graph; merge the double meeting points that thick crossings thin down to; at each meeting point pair the lines that run straightest through, and join a sharp corner where exactly two remain.
- Orient each stroke left to right, or top down if upright; rings start at the top.
- Order by word, letters left to right, dots and accents after the line they sit over.

### Motion (`kinematics.py`)

- Speed follows curvature by the two-thirds power law of human movement, then is limited by what the machine can accelerate.
- A run-in before each stroke and a follow-through after it, so the pen is moving when it touches and when it leaves.
- Pauses between words and at line ends, log-normally spread.
- Pressure follows the recorded line width, changed only slowly because the Z screws are slow.

### Learning

Four loops, each with a measurable target. Every change goes into the pen's profile with a history entry and can be undone (`wm undo`).

| Loop | Measures | Adjusts | State |
|---|---|---|---|
| Geometry | Offset between planned and written ink, per page and per quarter of the page | Pen tip offset, in machine axes; 60% of the error per page | Built, rehearsed |
| Ink | Missing line, late starts, early ends, line width | Pen force, run-in, lift point, priming, speed; all inside fixed limits | Built, tested on synthetic faults |
| Content | Inkwell's recogniser on the photographed page | Lists unread words | Built; rewriting a failed word is not |
| Style | A judge trained on patches of real pages against plotted ones | Speed, landing, lifting, pressure, by a small evolution search on scrap paper | Built; needs real plotted pages to train on |

The style loop is a search over eight numbers, not a model that retrains itself. That is deliberate: it stays stable and each change can be undone.

**iPad capture, still recommended.** A page or two written by the writer with Apple Pencil records true stroke order, timing, force and pen tilt. That would check the tracer's stroke order against the truth and replace the generic speed law with the writer's own pace. Nothing in the photo archive holds that.

## Phases

| # | Phase | Done when | State |
|---|---|---|---|
| 0 | Inventory | Rod lengths, working motors, pulley teeth and the target notebook written down here. | open |
| 1 | Strokes, software only | 90% of traced words still read; a simulated page looks like the Inkwell page. | **85 to 92% on one layout, 97% with the best of four.** One page only; more pages and the iPad capture will settle it. |
| 2 | Pen on the A8 as it stands | Klipper flashed, TMC2209 fitted, pen head printed. One line of 10 words plotted; a blind reader reads all 10; tapered starts, no skips. | software ready |
| 3 | Camera | Calibration under 0.3 mm. A full page on grid paper, every line within 0.3 mm of its row with the notebook placed crooked. | software ready |
| 4 | Wide frame and page turner | 50 turns in a row in a real notebook with every failure detected; then a 10-page job with nobody watching. | motion, check and parts designed; nothing built |
| 5 | Learning loops | Geometry and ink loops hold their targets across a pen change; the judge's score for plotted pages moves towards real pages over three style rounds. | software ready |
| 6 | Inkwell integration | "Write with the machine" in the Mac app. | not started |

## Risks

| Risk | Why | Answer |
|---|---|---|
| Traced words lose legibility | Letters that touch in the picture cannot always be told apart | `--read-back` gate and reseeding; iPad ground truth; in the end a stroke-native word bank |
| Stroke order wrong in joined cursive | Crossings are ambiguous in a picture | Looks right by eye on the test page; unmeasured until the iPad capture |
| Page turn picks two sheets or none | Thin paper, static, stapled spine | Bow-and-peel step, camera check after every turn, retry then stop |
| Ink looks machine-made | Even weight, square stroke ends | Moving landings and lifts, human speed profile, real pen force, the style loop |
| Pen skips or dries | Ballpoints need rolling | Priming strip, ink loop, per-pen profile |
| Height varies across the spread | Spine hump, changing stack thickness | Sprung pen with 2 mm of give; `FIND_PAPER` on every page |
| Inkwell's grid fit bends a page | Found in rehearsal: the same photo, re-encoded, came out with its right side 5 mm off | Every check scans the photo up to three times, cut slightly differently, and keeps the scan whose parts agree; the tuning sheet carries its own three marks and does not rely on the grid's scale |
| Page cells numbered differently between scans | Inkwell numbers cells from where it first finds lines | Lined up by the red margin or page edge before writing, by the ink itself after. A blank page with no margin is the weak case: watch it in phase 3. |
| Moving bed shakes loose pages | Bed-slinger | Edge clamps, modest acceleration, input shaping |
| Servo timing varies | Hobby servos are not exact | Run-in length is a learned setting; voice coil later |

## Open questions

1. Rod lengths and pulley teeth on your A8. The old firmware says 20-tooth pulleys; stock A8 pulleys have 16.
2. Which notebook, and must both sides of every sheet be written? Decides the X travel.
3. Is an iPad with Apple Pencil available for the capture session?
