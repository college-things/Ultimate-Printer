// Which screen is shown, what the knob does on it, and what it says. Pictures are painted by view.cpp.

#ifndef UI_H
#define UI_H

#include "button.h"
#include "machine.h"
#include "view.h"
#include "../gcode/commands.h"
#include "../gcode/gate.h"
#include "../motion/hold.h"

class Ui {
public:
    explicit Ui(Gate& gate) : _gate(gate) {}
    void begin(uint32_t now) { _now = _pet_at = now; _ink.clear(); }

    // From the computer, or from a file on the card
    void screen(int16_t number, int16_t seconds);               // M70
    void progress(const PanelParams& p);                        // M73
    void message(const char* text);                             // M117
    void sound(const PanelParams& p);                           // M300
    void homing(char axis) { _homing = axis; _since = _now; }   // 0: it is over
    void ink(float x0, float y0, float x1, float y1, bool down);

    // Once a pass. True if the button was held long enough to stop the machine and there is something to stop.
    bool update(uint32_t now, int8_t turned, Button::Event press, uint16_t held);
    void fill(View& v);
    void stopped();                                             // the stop has begun
    bool keeps_motors(uint32_t now) const { return _hold.holds(now); }
    bool changed() { bool c = _changed; _changed = false; return c; }
    uint16_t picture_every() const;                             // ms between two pictures of this screen
    uint16_t clicks() const { return _clicks; }

private:
    enum Menu : uint8_t { NO_MENU, MAIN_MENU, HOME_MENU, JOG_MENU, PEN_MENU, CARD_MENU, ASK, INFO };
    Screen now_showing() const;
    void open(Menu menu, uint8_t chosen = 0);
    void click();
    void choose();
    void turn(int8_t by);
    void refuse(const char* why);                               // in flash
    static void row(uint8_t index, char* name, char* value);

    Gate& _gate;
    Hold _hold;
    Ink _ink;
    Scene _scene;
    List _list = {};
    uint32_t _now = 0, _since = 0, _stage_since = 0, _said = 0, _sounded = 0, _own_at = 0, _touched = 0, _pressed = 0, _told = 0, _pet_at = 0, _refused = 0, _message_at = 0;
    const char* _why = nullptr;
    uint16_t _clicks = 0, _minutes = View::NO_MINUTES, _held = 0;
    uint8_t _stage = 0, _seconds = 0, _of_seconds = 0, _last_tick = 0, _own_melody = 0;
    uint8_t _percent = View::NO_PERCENT, _page = 0, _pages = 0, _files = 0, _pet = 0;
    Menu _menu = NO_MENU, _asked_in = NO_MENU;
    Screen _shown = AT_HOME;
    char _homing = 0, _ask_axis = 0;
    bool _job = false, _going_on = false, _changed = true;
    float _step = 1.0f;
    char _message[21] = "";
    uint8_t left_now() const;
    bool writing() const;
};

#endif
