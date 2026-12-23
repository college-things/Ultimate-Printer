#!/bin/sh
# Runs the built firmware instruction by instruction and checks what only the real program can show: that the planner's
# queue does not run dry and no letter is lost while it draws and sounds, and that nothing moves after a stop with the
# button. Needs a C compiler, python3, the build of `pio run`, and a checkout of github.com/buserror/simavr:
#
#   SIMAVR=/path/to/simavr sh test/board.sh
#
# No library is needed: only the parts of simavr for this board are compiled. PYTHON may name an interpreter that has what
# writemachine/legacy.py imports.
set -e
cd "$(dirname "$0")"
[ -d "$SIMAVR/simavr/sim" ] || { echo "SIMAVR must be a checkout of github.com/buserror/simavr"; exit 2; }
tools="${PLATFORMIO_CORE_DIR:-$HOME/.platformio}/packages/toolchain-atmelavr"
built=../.pio/build/mks_gen_1_4/firmware.elf
work="${TMPDIR:-/tmp}/plotter_board"
mkdir -p "$work/o"
if [ ! -f "$work/o/sim_mega2560.o" ]; then
    printf '#pragma once\n#define CONFIG_MEGA2560 1\n#define CONFIG_SIMAVR_VERSION "x"\n' > "$work/sim_core_config.h"
    printf '#pragma once\n#include "sim_core_config.h"\nextern avr_kind_t mega2560;\nextern avr_kind_t* avr_kind[];\n#ifdef AVR_KIND_DECL\navr_kind_t* avr_kind[] = {&mega2560, NULL};\n#endif\n' > "$work/sim_core_decl.h"
    s="$SIMAVR/simavr"
    for f in "$s"/sim/sim_*.c "$s"/sim/avr_*.c "$s"/cores/sim_mega2560.c; do
        case $f in *sim_elf.c|*sim_dwarf.c) continue;; esac
        cc -O2 -w -c -I"$work" -I"$s/sim" -I"$s" -I"$s/cores" -I"$SIMAVR/shared" -include "$work/sim_core_config.h" \
            -idirafter "$tools/avr/include" "$f" -o "$work/o/$(basename "$f" .c).o"
    done
fi
cc -O2 -Wall -o "$work/board" board.c "$work"/o/*.o -I"$SIMAVR/simavr/sim" -I"$SIMAVR/simavr" -lm
"$tools/bin/avr-objcopy" -O binary "$built" "$work/firmware.bin"
"$tools/bin/avr-nm" "$built" > "$work/symbols.txt"

# Waves of pieces of 0.3 to 1 mm at 30 mm/s, with the progress, texts, sounds and questions of a computer in between.
python3 - > "$work/short.gcode" <<'P'
import math, random
random.seed(4)
print("G90\nG1 Z9.525 F300\nG0 X60 Y30 F6000\nG1 Z6.525 F300")
x, t, row, way = 60, 0, 0, 1
for i in range(2500):
    step = random.uniform(0.3, 1.0); x += way * step * 0.85; t += step
    if way > 0 and x > 200 or way < 0 and x < 60: way, row = -way, row + 1
    if i % 25 == 0: print(f"M73 P{i // 25} R{5 - i // 500} C2 D4\nM300 S{400 + i} P900")
    if i % 90 == 0: print(f"M71\nM117 Line {i}")
    if i % 400 == 0: print("M300 K4")
    print(f"G1 X{x:.3f} Y{30 + row * 7 + 1.5 * math.sin(t * 0.6):.3f} F1800")
print("G1 Z9.525 F300")
P
home="run 2500
send G28 Z
send G28 X
send G28 Y"

echo "--- writing"
"$work/board" "$work/firmware.bin" "$work/symbols.txt" <<S
$home
send M810 Z9.5 S4
clear
stream $work/short.gcode
stats writing
bounds 6 200 1000
S

echo "--- the button: while it writes, during the swap, during G28; and two M410"
"$work/board" "$work/firmware.bin" "$work/symbols.txt" <<S
$home
send M810 Z9.5 S4
press 6000 2300
stream $work/short.gcode
raw M410
run 3000
still
clear
raw G1 X100 Y100 F3000
raw G28 X
raw G92 X0
raw M73 P10
raw M114
run 1500
stayed where the stop left it
count 3 error:stopped by button
count 5 ok
clear
send M108
send G1 X150 Y60 F3000
send M400
count 0 error
send M810 S0
send M70 S1
clear
press 200 2300
run 2600
send M108
count 1 error:stopped by button
send M71
expect stop:2
send M108
send G1 X140 F3000
send M400
count 1 error
clear
press 400 2300
raw G28 Z
raw G1 X10
raw M114
run 3500
count 3 error:stopped by button
send M108
send G28 Z
clear
raw G1 X60 Y60 F6000
raw G1 X160 Y60 F6000
run 400
raw M410
raw M410
run 1500
count 4 ok
S

echo "--- motors held during a page change, let go afterwards"
"$work/board" "$work/firmware.bin" "$work/symbols.txt" <<S
$home
send M84 S5
clear
send G1 X100 F3000
count 1 error
send G28 Z
send G28 X
send G28 Y
clear
send G1 X100 F3000
send M400
send M70 S1
run 8000
send M70 S2
run 7000
send M70 S3 R5
run 7000
count 0 auto-disabled
send M70 S4
run 6000
count 1 auto-disabled
send M503
expect Homed: X:false Y:false Z:false
S

echo "--- a height that a person vouches for, after the motors were let go"
"$work/board" "$work/firmware.bin" "$work/symbols.txt" <<S
$home
send M84
send G92 Z25
send M503
expect Homed: X:false Y:false Z:false
send G92 Z25 S1
send M503
expect Homed: X:false Y:false Z:true
send G28 X
send G28 Y
clear
send G1 X100 Y60 F3000
send G1 Z24 F300
send M400
count 0 error
S

echo "--- the computer's own program"
"${PYTHON:-python3}" link.py "$work/board" "$work/firmware.bin" "$work/symbols.txt"
echo "all as it should be"
