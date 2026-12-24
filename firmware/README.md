# SimplePlotter firmware 2.0

For the MKS Gen v1.4 (ATmega2560) with a 128x64 ST7920 display, a knob with a button, and a beeper.

## Build and flash

```
pio run                                                  # builds .pio/build/mks_gen_1_4/firmware.hex
pio run --target upload --upload-port /dev/cu.usbserial-XXXX
```

Or, with avrdude alone:

```
avrdude -p atmega2560 -c wiring -P /dev/cu.usbserial-XXXX -b 115200 -D -U flash:w:.pio/build/mks_gen_1_4/firmware.hex:i
```

Whatever else holds the serial port must be closed first. After flashing the machine is not homed.

## The line to the computer

115200 baud, one command a line, at most 64 characters. **Every line has exactly one `ok`**, also a line that failed: then
an `error:` line stands before the `ok`. A move is answered when it is queued (16 blocks), other commands when they are done.

New in 2.1: a line may carry a number and a sum, `N<number> <command>*<sum>`. The sum starts at 0 and takes 31 times itself
plus the next character, for every character before the star, in 16 bits. A line that is damaged or out of turn is not done,
and instead of an `ok` it is answered with `resend:<number>`, the number the board waits for. Number 0 is always taken and
begins the count anew. So a character lost on the way costs a short pause, where it could have been a line across the page.
`writemachine/legacy.py` sends whole programs like this; single commands go without.

New in 2.0, all answered at once, also while moves are queued:

| Command | Meaning |
|---|---|
| `M117 <text>` | Up to 20 characters on the display; empty clears |
| `M73 P<percent> R<minutes left> C<page> D<pages>` | Progress; any may be left out |
| `M70 S<n>` | Screen: 0 automatic, 1 swap the page, 2 looking, 3 countdown (`R<seconds>`), 4 finished |
| `M300 S<hertz> P<ms>`, `M300 K<n>` | A tone, or a melody: 1 swap, 2 seen, 3 tick, 4 finished, 5 trouble |
| `M71` | `button:<clicks> stop:<stops>`; both only grow |
| `G92 Z<mm> S1` | The axis stands there and counts as homed: for a person who knows that nothing moved while the motors slept. Not answered at once |
| `M108` | After a stop with the button: moves are allowed again |

As before: `G0 G1 G28 G38.2 G90 G91 G92 M0 M24 M25 M84 M114 M115 M119 M203 M204 M220 M400 M410 M503 M810 M999`.

### The button

A click opens the menu, or on the swap screen says that the page is ready. Holding it for two seconds while the machine
works, or on the screens 1 to 3, stops it: the moves brake, the queue is forgotten, the pen is lifted to the height of
`M810`. From then on each line that moves (`G0 G1 G28 G38.2 G92 M999`) is answered with two lines,

```
error:stopped by button
ok
```

and so are the lines that waited in the board. A line whose `ok` had already been given has no second answer. `M108` ends
this, but only once the computer has been told of the stop, by such an error or by `M71`: an `M108` that was already on its
way when the button was held is refused too.

### Motors

They are let go after some idle minutes (`M84 S<seconds>`). On the screens 1, 2 and 3 they are held, for at most 60 minutes
after the last `M70` or press of the button, so that the machine keeps its place while a person changes the page.

## How it is built

The main loop never waits: it reads the serial line, plans moves, and does one small piece of everything else.

- `src/motion/` planner with look-ahead (timer 1), homing, `hold.h`
- `src/gcode/` parser, buffer, `gate.h` for the stop with the button
- `src/ui/ui.*` what is shown when, menus; `view.*` paints the screens; `scene.*` the notebook in perspective; `ink.*` the
  small trace of what was written; `lcd.*` sends a picture row by row, only the rows that changed
- `src/io/` serial line, SD card, `sound.*` melodies, `beeper.cpp` (timer 3)
- `src/config.h` pins, steps for each mm, limits

While moves run, at most one picture a second is painted, and none while the planner's queue is low.

## Tests

None of them needs the machine.

```
sh test/run.sh                               # planner, new commands, stop, button, sounds, screens
sh test/screens.sh                           # paints every screen into ../out/screens
SIMAVR=/path/to/simavr sh test/board.sh      # the built firmware in a simulator, about a minute
```

`run.sh` and `screens.sh` use the U8g2 that `pio run` has fetched. `board.sh` needs a checkout of
[simavr](https://github.com/buserror/simavr); it measures the queue, the serial buffer and the stack, and holds the button
in the middle of a page.

## License

MIT License
