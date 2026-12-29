# Ultimate-Printer

An Anet A8 that became a pen plotter, a phone looking down on its bed, and [Inkwell](PLAN.md) that lays notes out in handwriting: a text file goes in, a notebook page written with a real pencil comes out.

```
text ─ Inkwell writes it on the page the phone sees ─ G-code ─ plotter ─ photo of the result
```

It joins three projects: the plotter and its firmware from [Pen-Plotter](https://github.com/deviverr/Pen-Plotter), the stroke pipeline from the Write Machine project, and Inkwell.

## State, 24 December 2026

| Part | State |
|---|---|
| Firmware 2.1.0 | On the board. Notices lines damaged on the way and asks for them again. Joins moves without stopping, lifts the pen if the computer falls silent, stops at once on `M410`, lifts at the speed `M203 Z` sets. Shows and sounds what it does. Checked on the host (`firmware/test/run.sh`), in a simulator of the board (`firmware/test/board.sh`) and, as 2.0.0, with a page in the air on the machine. |
| Phone app (`apps/eye-android`) | Works: a full photo in 0.15 s, focus and exposure held over 100 photos, a tap on its screen stops the pen. In a dark room it lights its own lamp for the photos and puts it out 30 s after the last one. The screen dims while the camera rests. It may hang on a charger and be reached over Wi-Fi (Wireless debugging); a photo then takes 0.3 s. On a USB hub it runs flat. |
| Plotter on the phone's USB port | Works on the Pixel with the real board: 6000 lines went over without a damaged one, through a short loss of the connection. A whole page sent from Zoshyt has been felt out and written this way: 4814 lines in 8.5 minutes, one of them asked for again. If the phone gets another address, the Mac finds it again. The Printer Eye app holds the plotter's line, takes a page whole and writes it to the end without the Mac or the Wi-Fi. The Mac reaches the app through adb (Wireless debugging), so no port is open to the network: `wm connect --port pixel`. The phone needs a USB-C adapter; to charge meanwhile, a hub with power delivery. |
| iPad app (`apps/eye-ios`) | Works: a full photo in about a second, a side view of the machine. |
| Mac window (`apps/mac`) | Leads through the first page and through many: progress, a 3D animation of turning the page, a voice (Russian, Ukrainian, English), what the camera sees, countdown. Every screen was checked against a stand-in for the engine (`tests/fake_engine.py`). It has not driven the real machine yet. Run `xcodegen generate` before building. |
| Engine (`writemachine/station.py`) | Tested against a stand-in for the board, and with Inkwell on a real photo. |
| Inkwell's G-code for the page on the bed | Works on photos from the phone: finds the page, its height (to about 1 mm) and its free rows, and writes a checked program in about 3 s. Squared paper, or ruled every 7, 8 or 8.7 mm: there every line of writing stands on a printed one, and a page made for squares is laid out anew. |
| Head with a floating pen (`cad/float_holder.py`) | Rebuilt on the old head's own base and switch arm, printed and fitted. A gel pen writes a full page, dark and in its place; a hard pencil comes out faint. |
| Notebook straps (`cad/parts.py`) | The first pair was too short. Four lengths now, for notebooks of 22, 40, 60 and 90 sheets, told apart by 1 to 4 notches on the tab; `cad/strap_plates.py` lays them out for the printer. To be printed. |
| Writing | Pages of a squared notebook and one of a ruled one written with a gel pen: text, formulas, drawings, a graph. The second squared page took 11 minutes, no line of G-code had to be repeated and no stroke was dragged between the letters. A note of two ruled pages was written in one go: the camera saw that the sheet had been changed, and the second page, with its margin on the other side, began where the first had ended. Some words still read badly, and on the sheet that arched a few letters show the touches. |
| Calibration without a trace (`writemachine/feel.py`) | Works on paper: whole pages were written over their own touches. On a full page of maths two of seven could still be told from close by: one on a graph, where the pen no longer feels for the paper if letters are near, and one letter with a doubled stroke. On the next page, with a graph too, none of the seven could be found in a close-up. Where the sheet arches the pen presses deeper, because the paper gives way there; the light ends of strokes get all of that depth, or they leave no ink. (Photos show ink paler towards the bottom of the bed than it is: the printed lines of the sheet fade there just as much.) |
| Writing that ran on to a strap | A paper from Zoshyt was laid out for the whole sheet, wherever the straps lay, and one word was planned 3 mm on to the right one. Inkwell now presses such a line together until it ends before the strap, by an eighth at most, and beyond that says by how much to move the strap. `station.under_straps` looks once more before a page may be written. Checked on the photo of that page; written again on paper, it stayed clear of both straps, though that sheet had its margin on the other side and no line needed to be pressed. |
| A sheet that creeps (`writemachine/slide.py`) | On two of three ruled pages the top sheet crept by 0.9 mm under the straps while it was written on, and the letters came out beside the touches they were to hide. Now the pen is taken away for a photo after the first line, and then less and less often, about five times on a full page and up to 17 s each. The rules, the edges and the grain of the paper say where the sheet lies, and the rest of the page follows it; before it goes on, the pen wakes on the last 5 mm of its own ink. On photos of earlier pages it finds the 0.96 mm of the one that crept, and under 0.1 mm, which is not followed, on the seven others. Tried on the machine with the pen in the air and a slide of 0.9 mm made up. Then a page was written on paper with five looks: neither the seven touches nor the places where the pen waited show in the photo. Its sheet crept by 0.12 mm only, so a real slide has not been followed yet. Over 3 mm the page is stopped, because then the straps do not hold it. |
| Power cuts (`writemachine/height.py`) | The power went in the middle of a page, just as the pen rose from a letter. A long pen cannot stay in the holder while Z finds its switch, so the head's height is read from a photo instead: the higher the head, the farther it stands from the middle of the picture. The page was finished from the stroke it broke off at, and the join does not show. On the machine three tries, from 7.5, 12 and 22 mm, were off by 0.1 mm at most and took 26 s each. A page also goes on by itself (`writemachine/carry_on.py`): cut off on purpose in the middle of a word, at 45 %, the engine found the height and finished it without anybody touching the machine, and the join cannot be found in the photo. If the phone has slipped since the last photo, the height is told from how far the parts of the head spread; after that, a second photo agreed to 0.06 mm. |
| One app for all of it (Zoshyt, in Inkwell) | Edits pages, writes notes, turns pictures into pen lines and drives this machine through the engine. A page of notes and a page of maths were laid out and written with its own buttons on the real machine. |

The plan for joining all of it into one app is in [SYSTEM.md](SYSTEM.md) (in Russian).

## One app

Zoshyt, the page editor of Inkwell, does everything in one window. Connect the plotter by USB and press "Плотер": the app starts the engine (`python -m writemachine.engine`) if it is not running, the engine opens the port as soon as it appears, and the panel shows one button for the next step: find home, prepare the page, write. Below it are the camera, the plan on a photo of the real page, and the page once it is written. Any picture can be dropped on a page and becomes outlines, hatching or both.

### Calibration without a trace

Paper bulges by millimetres, and the camera alone knows its height to about one. So the pen has to feel for it, and every touch leaves ink. With `"felt": true` in the plan the touches are made on pieces of the very lines that are about to be written. The pen draws up to 7 of them, each a little lower than the time before, until the camera sees ink. Then the whole page is bent to the heights that were found, and the writing covers the marks. Only the height is taken from the touches: moved along the camera's line of sight to the felt height as well, as it was until 2026-12-29, the writing drifted by 2 to 3 mm towards the corner of a page. The same page written again without that stands within 0.7 mm of its plan, where words had been off by up to 2.9 mm. Once it is written, the photo tells how far from its place the whole page stands, and the next page is put right by that: a pen that was taken in the hand never sits quite as before. The photo is off by much the same from page to page, so what one page taught lets the next search begin nearer to the paper: 2 minutes instead of 4. Stopping works as during writing.

### What the pen skipped

A gel pen leaves a piece of a line out now and then. After a page from the text or the page editor is written, its photo is held against the program (`again.py`), and gaps of a millimetre or more are drawn once more with the same moves, begun on ink that is there. The page is looked at again after that, and gone over a second time if something is still missing. If a quarter of the page has no ink, the pen is empty or closed: then nothing is drawn, and it is said. On photos of six written pages it found every gap in the lines of the tables, a hole of 8 mm among them, and overlooked the faint start of one letter. On paper, in a small table written with pieces left out on purpose, it filled 6 mm of a line within 0.1 mm of the rest and drew a missing letter; another letter, which the pen had also felt the paper on, was only half filled and was then taken for whole. A gap is not drawn again if its ink came out beside it.

## Write a page from the terminal

Once, and again whenever the pencil has moved. A phone that slipped by a millimetre or two is noticed on the next photo, and the map of the bed is put right by the scratches of the plate around the notebook; if it was taken off, calibrate again:

```sh
.venv/bin/wm connect                    # opens the port once and keeps it: opening it restarts the board
.venv/bin/wm home                       # moves. The plate must be free from X 205 on: Z goes down there
.venv/bin/wm calibrate-bed              # moves. Photo of the EMPTY plate
# lay the notebook with one page up, its fold about 27 mm from the plate's left edge, and strap it down past the springs
.venv/bin/wm page                       # moves. Says how high the page lies and which rows are free
.venv/bin/wm set-pen --paper 5.0        # moves. Drop the pencil in until it stands on the paper, tighten it
.venv/bin/wm test-pen --paper 5.0 --at 60,150 --learn   # a few marks: finds where the tip is and when it touches
.venv/bin/wm test-lifts --speed 10                     # once: a faster lift, kept only if the motors lose no step (a page then takes about a third less time)
```

Then for every page:

```sh
.venv/bin/wm note my.txt --out out/note      # lays the text out for this very page; look at preview.jpg
.venv/bin/wm go out/note/job.gcode           # writes, then takes a photo
.venv/bin/wm stop                            # from another window; or tap the phone's screen
```

To write a page again exactly as it was once written by hand, give a photo of it instead of a text:

```sh
.venv/bin/wm copy photo.jpg --part=0,0,29,15 --at 0,2 --out out/copy   # every stroke in the same place among the squares
```

`--size 0.7 --width 0.8 --lines 0.5` make `wm note` write small and narrow on every row of squares, as people do in maths. In the Mac window "Как в моих тетрадях" does the same, on every page of a long text.

A notebook may lie a millimetre lower on one side, and the writing goes blank there. Two `test-pen` rows, one on each side, tell; give both to `note` or `copy` as `--touch x,y,mm --touch x,y,mm`.

`wm draw picture.jpg` turns a landscape photo into pen lines: the sky and the ground hatched as dark as they are, the clouds left white, their edges and the grass drawn over.

After ten idle minutes the motors sleep and the machine forgets where it is. With a pen in the holder that reaches too low to home Z, and if nothing moved the head up or down since, `wm home --still-at 25` finds X and Y again and keeps the height it was parked at. In the Mac window that is "Продолжить с этой ручкой".

`wm go` checks every line against the machine's travel before anything moves, and refuses to start before homing.

Claude can drive the same machine through the MCP server in this folder (`.mcp.json`).

### Holding the notebook and the pencil

Two TPU straps run from the plate's back edge over the page's margins to its front edge and hook under it. A notebook of 90 sheets is higher than the coin pocket is at Z 0: home first, then lay it. Nothing may stick out at the sides: the Z motors are 18 to 19 mm away.

The pencil floats on two thin leaves and is pressed down by coins. Writing goes `press_mm` in `config/pen.json` below the point of touch, so a soft or uneven cover makes no difference. Both screws have to hold the pencil: with one it slides up under that pressure within a line, and the writing fades. `.venv/bin/python cad/float_holder.py` writes the part and checks that it clears the carriage. It prints on its front; the leaves must come out as single walls.

An old frame is not quite square: here the ink landed 1 mm higher at the left of a page than at the right. `skew` in `config/pen.json` makes up for it: what the tip is off by for every millimetre from the middle of the bed (130, 110), in x for x and y, then in y for x and y. `dx` and `dy` are the pen's place beside the carriage.

The pen reaches about 209 mm down from the plate's back edge and not the first 18. At the left it stops 29 mm from the plate's edge, still under the strap: further on, the pocket for the coins would come near the Z screw.

## Two things to know about this plotter

1. **Opening its serial port restarts the board**, and it forgets where it is. `wm connect` holds the port for everyone.
2. **Never use it with firmware before 1.6.1.** Before 1.6 `G28 X` homed all three axes, so Z went down on whatever lay on the bed. The commands refuse to move with an older version.

Build the firmware with `pio run` in `firmware/`.

## Set up

```sh
python3 -m venv .venv
.venv/bin/pip install -e . pytest "manifold3d<4" trimesh matplotlib pyserial mcp
.venv/bin/python -m pytest -q
```

`wm note` calls `inkplot`, a tool built from Inkwell's `plotter` branch (`Scripts/build-inkplot.sh`), expected in `~/Projects/handwriter_ai-plotter`. Inkwell is private and none of it is in this repository. `tools/inkplan` is the older bridge, still used by the pipeline for the rebuilt machine.

## Layout

```
writemachine/   station.py: the desk workflow above; bed.py: plate and sheet from a photo; eyes.py: both cameras; daemon.py: holds the port;
                again.py: goes over what the pen skipped
                the rest is the pipeline described in PLAN.md
apps/           camera apps for the phone and the iPad
firmware/       SimplePlotter for the MKS Gen v1.4 (its own LICENSE)
tools/inkplan/  bridge to Inkwell
config/         machine and pen heights; camera.json and connection.json are made on the spot
profiles/       one file per pen and paper
cad/ klipper/   the planned rebuild: printed parts, Klipper configuration (BUILD.md, WIRING.md, SHOPPING.md)
scripts/        rehearsals without a machine
tests/          all synthetic
```

`out/` holds real handwriting and photos and is ignored by git.
