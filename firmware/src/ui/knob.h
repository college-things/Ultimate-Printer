// The knob's turning, read at every pass: its pins (31, 33) cannot wake an interrupt.

#ifndef KNOB_H
#define KNOB_H

#include <stdint.h>

class Knob {
public:
    // The two contacts as they are now. Says how many notches the knob has gone since the last call.
    int8_t update(bool a, bool b) {
        // Of the four steps in a notch any order but the next or the one before is a bounce.
        static const int8_t STEP[4][4] = {{0, 1, -1, 0}, {-1, 0, 0, 1}, {1, 0, 0, -1}, {0, -1, 1, 0}};
        uint8_t state = a << 1 | b;
        _steps += STEP[_state][state];
        _state = state;
        if (_steps >= 2) { _steps -= 2; return 1; }     // two steps are enough: some knobs have only two in a notch
        if (_steps <= -2) { _steps += 2; return -1; }
        return 0;
    }

private:
    int8_t _steps = 0;
    uint8_t _state = 3;
};

#endif
