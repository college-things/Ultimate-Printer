#!/bin/sh
# Checks the look-ahead planner, and what the board does besides moving, on this computer. Needs a C++ compiler and
# python3; the second part also U8g2, which `pio run` has put under .pio. Then paints the screens into out/screens.
set -e
cd "$(dirname "$0")"
out="${TMPDIR:-/tmp}/planner_test"
c++ -std=c++17 -O2 -Wall -o "$out" planner_test.cpp ../src/motion/planner.cpp
python3 moves.py square | "$out"
python3 moves.py curve | "$out"
python3 moves.py writing | "$out"
python3 moves.py slope | "$out"
python3 moves.py random | "$out"
for after in 300 500 700 900 1500; do python3 moves.py writing | "$out" $after; done
python3 moves.py lifts | "$out" 0 5
python3 moves.py lifts | "$out" 0 15
sh screens.sh
work="${TMPDIR:-/tmp}/plotter_screens"
c++ -std=c++17 -O1 -Wall -Ihost -I../.pio/libdeps/mks_gen_1_4/U8g2/src -o "$work/panel" panel_test.cpp ../src/gcode/parser.cpp \
    ../src/ui/ui.cpp ../src/ui/view.cpp ../src/ui/scene.cpp ../src/ui/ink.cpp ../src/ui/canvas.cpp ../src/io/sound.cpp "$work/u8g2.a"
"$work/panel"
