// The knob's button: a click when it is let go, or one long press while it is held. A long press is never a click too.

#ifndef BUTTON_H
#define BUTTON_H

#include <stdint.h>

class Button {
public:
    enum Event : uint8_t { NOTHING, CLICK, LONG };
    static const uint16_t STILL_MS = 25, LONG_MS = 2000;

    Event update(bool down, uint32_t now) {
        if (down != _raw) { _raw = down; _changed = now; }
        if (_raw != _down && now - _changed >= STILL_MS) {
            _down = _raw;
            if (_down) { _pressed = now; _long = false; }
            else if (!_long) return CLICK;
        }
        if (_down && !_long && now - _pressed >= LONG_MS) { _long = true; return LONG; }
        return NOTHING;
    }
    // For how long it has been held on the way to a long press; 0 when it is not.
    uint16_t held(uint32_t now) const { return _down && !_long ? now - _pressed : 0; }

private:
    bool _raw = false, _down = false, _long = false;
    uint32_t _changed = 0, _pressed = 0;
};

#endif
