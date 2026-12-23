#!/bin/sh
# Checks the look-ahead planner on this computer. Needs only a C++ compiler and python3.
set -e
cd "$(dirname "$0")"
out="${TMPDIR:-/tmp}/planner_test"
c++ -std=c++17 -O2 -Wall -o "$out" planner_test.cpp ../src/motion/planner.cpp
python3 moves.py square | "$out"
python3 moves.py curve | "$out"
python3 moves.py writing | "$out"
python3 moves.py slope | "$out"
python3 moves.py random | "$out"
python3 moves.py writing | "$out" 700
python3 moves.py lifts | "$out" 0 5
python3 moves.py lifts | "$out" 0 15
