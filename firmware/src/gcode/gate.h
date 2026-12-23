// The stop with the button. After a long press no move of the computer may run until it says M108: not the ones in the
// planner's queue, not the ones waiting in the command buffer, not the ones whose letters are still on their way.
// No Arduino in here: firmware/test/run.sh tries it on a computer.

#ifndef GATE_H
#define GATE_H

#include <stdint.h>
#include "commands.h"

class Gate {
public:
    void stop() { _shut = true; _braking = true; _told = false; _stops++; }
    void braked() { _braking = false; }                 // the machine stands still and what waited has been answered
    bool shut() const { return _shut; }
    bool braking() const { return _braking; }
    uint16_t stops() const { return _stops; }

    // Everything that moves, or that says where the machine is after moves that never happened.
    static bool moves(GCodeType type) {
        return type == GCODE_G0 || type == GCODE_G1 || type == GCODE_G28 || type == GCODE_G38 || type == GCODE_G92 || type == GCODE_M999;
    }
    bool refuses(GCodeType type) const { return _shut && moves(type); }
    void told() { if (_shut) _told = true; }            // the computer has read of the stop: an error, or M71

    // M108. An M108 that was sent before the computer could know of the stop does not open the gate.
    bool open() {
        if (!_shut) return true;
        if (_braking || !_told) return false;
        _shut = false;
        return true;
    }

private:
    bool _shut = false, _braking = false, _told = false;
    uint16_t _stops = 0;
};

#endif
