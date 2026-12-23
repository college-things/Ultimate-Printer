#!/bin/sh
# Paints the display's screens on this computer and saves them in out/screens. Needs a C and a C++ compiler, python3, and
# U8g2, which `pio run` has put under .pio. The first run compiles U8g2 and takes some seconds longer.
set -e
cd "$(dirname "$0")"
u8g2=../.pio/libdeps/mks_gen_1_4/U8g2/src/clib
work="${TMPDIR:-/tmp}/plotter_screens"
mkdir -p "$work/raw"
if [ ! -f "$work/u8g2.a" ]; then
    mkdir -p "$work/u8g2"
    for f in "$u8g2"/*.c; do cc -O1 -w -c "$f" -o "$work/u8g2/$(basename "$f" .c).o"; done
    ar rcs "$work/u8g2.a" "$work"/u8g2/*.o
fi
c++ -std=c++17 -O1 -Wall -Ihost -I"$u8g2/.." -o "$work/screens" screens.cpp ../src/ui/ui.cpp ../src/ui/view.cpp ../src/ui/scene.cpp \
    ../src/ui/ink.cpp ../src/ui/canvas.cpp ../src/io/sound.cpp "$work/u8g2.a"
rm -f "$work"/raw/*.pgm
"$work/screens" "$work/raw"
python3 pictures.py "$work/raw" ../../out/screens
