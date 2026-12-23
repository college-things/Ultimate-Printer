// While a person changes the page the motors must not be let go: the pencil's place on the paper would be lost.
// M70 S1, S2 and S3 keep them on, for at most an hour after the last M70 or press of the button. This moves nothing.

#ifndef HOLD_H
#define HOLD_H

#include <stdint.h>

class Hold {
public:
    static const uint32_t MOST_MS = 60UL * 60 * 1000;
    void screen(uint8_t number, uint32_t now) { _wanted = number >= 1 && number <= 3; _since = now; }
    void press(uint32_t now) { _since = now; }
    // To be asked at every pass, and the idle time begun anew while it says yes: once it says no, the usual timeout runs.
    bool holds(uint32_t now) const { return _wanted && now - _since < MOST_MS; }

private:
    bool _wanted = false;
    uint32_t _since = 0;
};

#endif
