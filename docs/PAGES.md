# Many pages, one job

The text is longer than a page. The machine writes a page, asks for the next one with a picture, a sound and a voice, looks at what was put down, and goes on by itself.

```
 plan ─► write ─► swap ─► look ─► starting ─► write ─► ... ─► finished
                   ▲        │ hand in view, same page, no free rows, page crooked
                   └────────┘
```

| Stage | The machine | Mac window | Board's display |
|---|---|---|---|
| `write` | writes page N of M | progress, live picture | page N/M, percent, minutes left |
| `swap` | head parked, bed in front, standing still | 3D: straps off, page turned, straps on; voice | the same in line art, melody, repeated softly every 30 s |
| `look` | standing still, takes photos | live picture with what was found drawn on it | an eye looking over a page |
| `starting` | standing still, counts down 5 s, any "stop" cancels | the plan on the photo, countdown | countdown, short beeps |
| `finished` | parked | all pages, time taken | done, melody |

Rule above all others: from the end of `write` to the end of `starting` nothing moves, because hands are on the bed. Going on needs a page that is new, whole, flat, still and free of hands in three photos in a row, or a person who presses the board's button or "Continue"; and even then the page is checked and the countdown runs.

## Engine, as the window sees it

`GET /state` gains

```json
"pages": {"now": 2, "total": 4, "written": 1, "rest_characters": 1240, "minutes_left": 22, "rest_text": ""},
"swap":  {"sees": "same", "steady": 1, "steady_needed": 3, "ready_in": null, "hint": ""}
```

`pages` and `swap` are null when they do not apply. `rest_text` is the text still to be written, given whenever nothing is being written. Picture `swap` is the newest photo while waiting. `total` is an estimate until the last page. `sees` is one of `same`, `hand`, `empty`, `new`, `full`, `crooked`, `dark`, `unsure`. `ready_in` counts seconds down during `starting`. `stage` takes the new values `swap`, `look`, `starting`, `finished`.

`POST /do` gains `{"action": "write", "all": true}` (go on until the text ends), `{"action": "continue"}` (the page has been changed, look now) and `{"action": "finish"}` (enough pages; keep the rest of the text). `stop` works in every stage.

`{"action": "plan"}` takes `text`, `hand`, `size`, `width`, `lines`, `seed` and `touches` (places where the paper's height was found by touch, each `[x, y, mm]`); all but the text hold for the pages after the first as well. Instead of `text` it takes `document` and `sheet`: a paper made in Zoshyt, the page editor of Inkwell, and which of its pages to write, counted from 1. Every item then goes to the squares where it stands in the editor; `sheets` says how many pages the paper has, and `write` with `all` goes on with the next ones. `"felt": true` makes `write` begin with the stage `feel`: the pen looks for the paper on the lines of the text (`pages.feeling` counts the rounds and the places found). `{"action": "copy"}` takes a photo of a written page as base64 in `picture`. `cut_off` in the state is how many percent of a page were written when the power, the cable or the Mac went, or null; `{"action": "carry_on"}` writes the rest of it once the machine is homed again and the page lies where it lay, `{"action": "forget"}` drops it. `port` in the state is the plotter's USB port, or null; it is opened by itself once each time it appears. `{"action": "resume", "still": true}` goes on after the motors slept with a pen in the holder that is too long to home with (`long_pen` in the state), and only when a person has seen that nothing moved the head. When the Mac was still preparing its text recognition, the page is planned again once that is ready, which can take minutes; `unchecked` in the report means that the words were not read back even then.

## Board, firmware 2.0

Everything 1.6.1 does stays as it is. New, all answered with `ok` at once, also while moves are queued, without waiting for them:

| Line | Meaning |
|---|---|
| `M117 <text>` | a line of at most 20 characters for the display; empty clears it |
| `M73 P<percent> R<minutes left> C<page> D<pages>` | progress; any may be left out |
| `M70 S<n>` | the screen: 0 automatic, 1 swap the page, 2 looking, 3 countdown (`R<seconds>`), 4 finished |
| `M300 S<hertz> P<ms>` | a tone, played while moves run on; `M300 K<n>` plays melody n: 1 swap, 2 seen, 3 tick, 4 finished, 5 trouble |
| `M71` | `button:<clicks> stop:<stops>`: both only ever grow, so a press is never missed |
| `M108` | after a stop with the button: moves are allowed again, once the computer has been told of it (a refused line, or `M71`) |

A long press while the machine writes stops it as `M410` does, lifts the pen to the height `M810` was given, and from then on every move is refused with `error:stopped by button` until `M108`. A click on the swap screen counts as a click for `M71`. The 1.6.1 stream protocol (one `ok` for each line) must hold in every one of these cases.

## Eyes

`writemachine/seeing.py` answers what lies on the bed:

```python
look(photo, camera, before=None) -> {
    "sees": "empty | hand | page | dark | unsure",
    "sure": 0.97,
    "kind": "squared | ruled | plain | null",
    "corners": [[x, y], ...],          # of the page on the bed, mm, or null
    "written": 0.42,                   # share of the rows that have writing
    "turned": 1.3,                     # degrees off square
    "same_as_before": false,           # against the photo `before`
}
```
