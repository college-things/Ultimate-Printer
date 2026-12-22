# Ultimate-Printer

An Anet A8 that became a pen plotter, a phone looking down on its bed, and [Inkwell](PLAN.md) that lays notes out in handwriting: a text file goes in, a sheet written with a real pencil comes out.

```
text ─ Inkwell lays it out ─ strokes traced ─ placed on the sheet the phone sees ─ G-code ─ plotter ─ photo of the result
```

It joins three projects: the plotter and its firmware from [Pen-Plotter](https://github.com/deviverr/Pen-Plotter), the stroke pipeline from the Write Machine project, and Inkwell.

## State, 22 December 2026

| Part | State |
|---|---|
| Serial link to the plotter | Works on the real board (firmware 1.3.0). |
| Phone (Pixel 6a over USB) as camera | Works. The bare plate gives the map from photo to millimetres; its four corners agree to within 1 mm. |
| Finding the sheet | Within 0.6 mm on made-up sheets pasted into real photos of the bed. Not yet tried with real paper. |
| Text to program, with preview | Works, on plain and on squared sheets (made-up sheets, as above). |
| Homing and moves with an empty holder | Work on the machine; the bed comes back to within 0.1 mm. |
| Setting the pencil, writing | Tested against a stand-in for the board. **Nothing has been written on paper yet.** |
| Firmware 1.5.0 | Compiles. Not flashed. |

## Write a sheet

```sh
.venv/bin/wm connect          # opens the port once and keeps it: opening it restarts the board
.venv/bin/wm home             # moves. The pencil must be OUT: Z goes down until its sensor answers
.venv/bin/wm calibrate-bed    # photo of the empty plate, phone at 1x. Again whenever the phone has moved
# tape a sheet down
.venv/bin/wm set-pen          # moves. Stands over the sheet at writing height; drop the pencil in until it touches
.venv/bin/wm lift             # moves. Pen up, bed back under the camera
.venv/bin/wm note my.txt --out out/note      # lays the text out for this sheet; look at page1.preview.jpg
.venv/bin/wm go out/note/page1.gcode         # writes, then takes a photo
.venv/bin/wm stop             # from another window: stops and lifts the pen
```

`wm note` needs the sheet on the bed but moves nothing. On squared paper the text sits on the printed grid, on plain paper it follows the sheet's edges. `wm go` refuses to start before homing.

Claude can drive the same machine through the MCP server in this folder (`.mcp.json`).

### Holding the sheet

`cad/parts.py: sheet_corner`, four of them, printed flat with no supports (`.venv/bin/python cad/build.py` writes the STL). They work like photo corners: put the sheet on the plate, slip a corner on each of its corners, stick the ledges down with thin double-sided tape. After that sheets of the same size slide in and out. Dark filament is easier to tell from paper. Nothing may reach past the plate's side edges: the Z motors stand a few millimetres from them.

The pen reaches 188 mm down from the plate's back edge, so the last 25 mm or so of a notebook sheet stay empty; long text goes on to the next page.

## Two things to know about this plotter

Both are in firmware up to 1.4.0, fixed in `firmware/` as 1.5.0, and worked around here for as long as the old one is on the board.

1. **Never send a bare `G28`.** It ends by moving to 0,0 and then records X as 234; the next move runs the carriage into the frame. `wm home` homes one axis at a time.
2. **Z moves half as far as told** (400 steps/mm set, 800 real). `z_scale` in `config/old_plotter.json` is 0.5 for the old firmware and must be 1.0 after flashing 1.5.0. The commands compare it with the version the board reports and refuse to move if it does not fit.

Build the firmware with `pio run` in `firmware/`.

## Set up

```sh
python3 -m venv .venv
.venv/bin/pip install -e . pytest "manifold3d<4" trimesh matplotlib pyserial mcp
tools/inkplan/build.sh
.venv/bin/python -m pytest -q
```

`tools/inkplan` is compiled together with Inkwell's sources, so it needs Inkwell at `~/Projects/handwriter_ai` (or `INKWELL_REPO`). Inkwell is private; `tools/inkplan/hook.py`, which quotes a few of its lines, is therefore not in this repository. Inkwell itself is only read, never changed.

## Layout

```
writemachine/   station.py: the desk workflow above; bed.py: plate and sheet from a photo; phone.py; daemon.py: holds the port
                the rest is the pipeline described in PLAN.md
firmware/       SimplePlotter for the MKS Gen v1.4 (its own LICENSE)
tools/inkplan/  bridge to Inkwell
config/         machine and pen heights; camera.json and connection.json are made on the spot
profiles/       one file per pen and paper
cad/ klipper/   the planned rebuild: printed parts, Klipper configuration (BUILD.md, WIRING.md, SHOPPING.md)
scripts/        rehearsals without a machine
tests/          all synthetic
```

`out/` holds real handwriting and photos and is ignored by git.
