#include "ui.h"
#include <avr/pgmspace.h>
#include <math.h>
#include <stdio.h>
#include "../io/sound.h"

static const uint32_t MENU_LEFT_MS = 60000;             // a menu nobody turns goes away
static const uint32_t REFUSED_MS = 1800;
static const uint32_t REMIND_MS = 34000;                // the computer repeats the melody after 30 s; without it the board does
static const uint32_t JOB_SILENT_MS = 60000;            // a job of which nothing is heard, and nothing moves, is over
static const uint32_t PET_MS = 300;

static Ui* shown_ui = nullptr;                          // whose menu Ui::row describes

// --- from the computer -------------------------------------------------------------------------------------------------

void Ui::screen(int16_t number, int16_t seconds) {
    if (number < 0 || number > 4) return;
    _hold.screen(number, _now);
    _told = _now;
    if (number == 3) {
        uint8_t left = seconds < 0 ? 5 : seconds > 99 ? 99 : seconds;
        if (_stage != 3 || left > _of_seconds) _of_seconds = left;
        if (_stage != 3 || left != _seconds) _last_tick = left;
        _seconds = left;
        _said = _now;
    }
    if (number != _stage) {
        if (_now - _message_at > 2000) _message[0] = 0;
        _stage = number;
        _stage_since = _now;
        _going_on = false;
        if (number) _menu = NO_MENU;
        // The computer plays the melodies. If it does not say a sound with the screen, the board has its own.
        bool just_now = _sounded && _now - _sounded < 3000;
        _own_melody = just_now ? 0 : number == 1 ? SWAP_PAGE : number == 4 ? FINISHED : 0;
        _own_at = _now + 1500;
        if (number == 1 && just_now) { _own_melody = SWAP_PAGE; _own_at = _now + REMIND_MS; }
        if (number == 4) _job = false;
        if (number == 1) _ink.clear();
    } else _going_on = false;
    _changed = true;
}

void Ui::progress(const PanelParams& p) {
    if (p.p >= 0) _percent = p.p > 100 ? 100 : p.p;
    if (p.r >= 0) _minutes = p.r;
    if (p.c >= 0) {
        uint8_t page = p.c > 255 ? 255 : p.c;
        if (page != _page) _ink.clear();
        _page = page;
    }
    if (p.d >= 0) _pages = p.d > 255 ? 255 : p.d;
    if (!_job && p.p == 0) _ink.clear();
    _job = true;
    _told = _now;
    _changed = true;
}

// A text belongs to the screen it is sent with, whether it comes just before the M70 or after it.
void Ui::message(const char* text) {
    strncpy(_message, text, sizeof _message - 1);
    _message[sizeof _message - 1] = 0;
    _message_at = _now;
    _changed = true;
}

void Ui::sound(const PanelParams& p) {
    if (p.k >= 0) {
        bool again = p.k == SWAP_PAGE && _stage == 1 && _now - _stage_since > 20000;
        ::sound.play(p.k > LAST_OF_HOST ? 0 : p.k, again);          // a reminder is soft
    } else ::sound.tone(p.s < 0 ? 1000 : p.s, p.p < 0 ? 100 : p.p > 5000 ? 5000 : p.p);
    _sounded = _now;
    if (_stage == 1) { _own_melody = SWAP_PAGE; _own_at = _now + REMIND_MS; } else _own_melody = 0;
}

void Ui::ink(float x0, float y0, float x1, float y1, bool down) {
    if (down) _ink.line(x0, y0, x1, y1); else _ink.move(x1, y1);
}

void Ui::stopped() {
    _menu = NO_MENU;
    _job = false;
    _stage = 0;
    _percent = View::NO_PERCENT;
    _minutes = View::NO_MINUTES;
    _message[0] = 0;
    _held = 0;
    _since = _now;
    _changed = true;
    ::sound.play(STOPPED);
}

// --- what is shown -----------------------------------------------------------------------------------------------------

Screen Ui::now_showing() const {
    if (_homing) return AT_HOMING;
    if (_menu == ASK) return AT_ASK;
    if (_menu == INFO) return AT_INFO;
    if (_menu != NO_MENU) return AT_LIST;
    if (_gate.shut()) return AT_STOPPED;
    if (_stage == 1) return AT_SWAP;
    if (_stage == 2) return AT_LOOK;
    if (_stage == 3) return AT_COUNTDOWN;
    machine::Card card = machine::card();
    if (_stage == 4 || card == machine::CARD_DONE) return AT_FINISHED;
    if (writing()) return AT_WRITING;
    return AT_HOME;
}

bool Ui::writing() const {
    machine::Card card = machine::card();
    return machine::armed() || _job || card == machine::CARD_RUNNING || card == machine::CARD_PAUSED;
}

uint8_t Ui::left_now() const {
    // The computer says each second. Should it say only the first, the board counts on by itself.
    uint32_t alone = _now - _said;
    uint32_t gone = alone < 1600 ? 0 : 1 + (alone - 1600) / 1000;
    return gone >= _seconds ? 0 : _seconds - gone;
}

uint16_t Ui::picture_every() const {
    switch (_shown) {
        case AT_SWAP: return _going_on ? 400 : 80;
        case AT_LOOK: case AT_COUNTDOWN: case AT_FINISHED: return 80;
        case AT_HOME: return 240;                       // thin lines that move faster than this smear: the display fades slowly
        case AT_LIST: case AT_ASK: case AT_STOPPED: return 1000;
        default: return PET_MS;
    }
}

void Ui::fill(View& v) {
    v.screen = _shown;
    v.ms = _shown == AT_INFO ? _now : _now - _since;
    machine::Card card = machine::card();
    v.card = card != machine::CARD_IDLE;
    v.paused = card == machine::CARD_PAUSED;
    v.percent = v.card ? machine::card_percent() : _percent;
    v.minutes = _minutes;
    v.page = _page;
    v.pages = _pages;
    v.homed = machine::homed('A');
    v.motors_on = machine::motors_on();
    v.computer = machine::computer_heard();
    v.going_on = _going_on;
    v.x = lroundf(machine::place('X') * 10);
    v.y = lroundf(machine::place('Y') * 10);
    v.z = lroundf(machine::place('Z') * 10);
    v.seconds = left_now();
    v.of_seconds = _of_seconds;
    v.holding = _held > 400 && _held <= Button::LONG_MS ? (uint32_t)(_held - 400) * 100 / (Button::LONG_MS - 400) : 0;
    v.pet = _pet;
    v.axis = _homing;
    v.message = _message;
    v.question = _ask_axis == 'M' ? PSTR("Turn the Z motor?\nBy 1 mm, with no limit.\nThen home Z again.")
               : _ask_axis == 'Z' ? PSTR("Home Z?\nThe pen goes down here.\nIs the pencil out?")
                                  : PSTR("Home all?\nThe pen goes down here.\nIs the pencil out?");
    v.free_ram = machine::free_ram();
    v.moves = machine::moves_made();
    if (_refused && _now - _refused < REFUSED_MS) _list.title = _why;
    else _list.title = _menu == HOME_MENU ? PSTR("Home") : _menu == JOG_MENU ? PSTR("Jog") : _menu == PEN_MENU ? PSTR("Pen heights")
                     : _menu == CARD_MENU ? PSTR("SD card") : PSTR("Menu");
    v.list = &_list;
    v.ink = &_ink;
    if (_shown == AT_SWAP) _scene.prepare(v.ms);
    v.scene = &_scene;
}

// --- the knob ----------------------------------------------------------------------------------------------------------

bool Ui::update(uint32_t now, int8_t turned, Button::Event press, uint16_t held) {
    _now = now;
    bool stop = false, showed_hold = _held > 400;
    _held = machine::working() || _stage == 1 || _stage == 2 || _stage == 3 ? held : 0;
    if (_held > 400 || showed_hold) _changed = true;
    if (turned || press) _touched = now;
    if (press) _hold.press(now);

    if (press == Button::LONG) {
        if ((machine::working() || (_stage >= 1 && _stage <= 3)) && !_gate.shut()) stop = true;
        else { _menu = NO_MENU; if (_stage == 4) _stage = 0; ::sound.play(CLICK); }
        _changed = true;
    } else if (press == Button::CLICK) {
        _clicks++;
        ::sound.play(CLICK);
        click();
        _changed = true;
    }
    if (turned && _menu != NO_MENU) { turn(turned); _changed = true; }
    if (_menu != NO_MENU && now - _touched > MENU_LEFT_MS) { _menu = NO_MENU; _changed = true; }
    if (_going_on && now - _pressed > 6000) _going_on = false;

    if (machine::moving()) _told = now;
    if (_job && !machine::armed() && now - _told > JOB_SILENT_MS) _job = false;

    // Sounds of the board's own
    if (_stage == 3) {
        uint8_t left = left_now();
        if (left != _last_tick) { _last_tick = left; if (left) ::sound.play(TICK); _changed = true; }
    }
    if (_own_melody && (int32_t)(now - _own_at) >= 0) {
        ::sound.play(_own_melody, _now - _stage_since > 20000);
        if (_stage == 1) _own_at = now + 30000; else _own_melody = 0;
    }

    if (now - _pet_at >= PET_MS) {                      // mostly it stands there, now and then it does something
        _pet_at = now;
        static uint16_t dice = 0xACE1;
        dice = dice >> 1 ^ (dice & 1 ? 0xB400 : 0);
        uint8_t n = dice % 100;
        _pet = n < 60 ? 0 : n < 70 ? 1 : n < 75 ? 2 : n < 82 ? 3 : n < 87 ? 4 : n < 93 ? 5 : 6;
    }

    Screen s = now_showing();
    if (s != _shown) { _shown = s; if (s != AT_HOMING) _since = now; _changed = true; }
    return stop;
}

void Ui::open(Menu menu, uint8_t chosen) {
    _menu = menu;
    _list = {};
    _list.row = row;
    _list.chosen = chosen;
    if (menu == CARD_MENU) _files = machine::list_card();
    _list.count = menu == MAIN_MENU ? 8 : menu == HOME_MENU || menu == PEN_MENU || menu == JOG_MENU ? 5 : menu == CARD_MENU ? _files + 1 : 0;
    _list.first = chosen > 3 ? chosen - 3 : 0;
    shown_ui = this;
}

void Ui::refuse(const char* why) {
    _why = why;
    _refused = _now;
    ::sound.play(TROUBLE, true);
}

static void put(char* to, const char* from) { strncpy_P(to, from, 17); to[17] = 0; }

void Ui::row(uint8_t index, char* name, char* value) {
    const Ui& u = *shown_ui;
    static const char MAIN[8][12] PROGMEM = {"Home", "Jog", "Pen heights", "Speed", "Sound", "SD card", "Info", "Back"};
    static const char AXES[5][12] PROGMEM = {"All axes", "X", "Y", "Z", "Back"};
    static const char JOG[5][12] PROGMEM = {"Step", "X", "Y", "Z", "Back"};
    static const char PEN[5][17] PROGMEM = {"Up", "Down", "Try the pen", "Turn the Z motor", "Back"};
    static const char LOUD_NAMES[3][5] PROGMEM = {"loud", "soft", "off"};
    switch (u._menu) {
        case MAIN_MENU:
            put(name, MAIN[index]);
            if (index == 0 && !machine::homed('A')) snprintf_P(value, 10, PSTR("needed"));
            if (index == 3) snprintf_P(value, 10, PSTR("%d%%"), (int)machine::speed());
            if (index == 4) { strncpy_P(value, LOUD_NAMES[::sound.loudness()], 5); }
            break;
        case HOME_MENU:
            put(name, AXES[index]);
            if (index >= 1 && index <= 3 && machine::homed('W' + index)) snprintf_P(value, 10, PSTR("done"));
            break;
        case JOG_MENU: {
            put(name, JOG[index]);
            if (index == 4) break;
            float mm = index == 0 ? u._step : machine::place('W' + index);
            int32_t tenths = lroundf(mm * 10);
            if (index && !machine::homed('W' + index)) snprintf_P(value, 10, PSTR("not homed"));
            else snprintf_P(value, 10, PSTR("%s%d.%d"), tenths < 0 ? "-" : "", (int)(labs(tenths) / 10), (int)(labs(tenths) % 10));
            break;
        }
        case PEN_MENU:
            put(name, PEN[index]);
            if (index < 2) { int t = lroundf((index ? pen_down_z : pen_up_z) * 10); snprintf_P(value, 10, PSTR("%d.%d"), t / 10, t % 10); }
            break;
        case CARD_MENU:
            if (index < u._files) { strncpy(name, machine::card_file(index), 17); name[17] = 0; }
            else put(name, u._files ? PSTR("Back") : PSTR("No programs. Back"));
            break;
        default: break;
    }
}

void Ui::turn(int8_t by) {
    if (_menu == ASK) { open(_asked_in, _ask_axis == 'A' ? 0 : 3); return; }
    if (_menu == INFO) { open(MAIN_MENU, 6); return; }
    if (!_list.changing) {
        int8_t to = _list.chosen + by;
        to = to < 0 ? 0 : to >= _list.count ? _list.count - 1 : to;
        if (to != _list.chosen && !::sound.playing()) ::sound.play(DETENT);
        _list.chosen = to;
        if (to < _list.first) _list.first = to;
        if (to > _list.first + 3) _list.first = to - 3;
        return;
    }
    if (_menu == MAIN_MENU) {
        float s = machine::speed() + by * 5;
        machine::set_speed(s < 10 ? 10 : s > 200 ? 200 : s);
    } else if (_menu == PEN_MENU) {
        float& z = _list.chosen ? pen_down_z : pen_up_z;
        z += by * 0.1f;
        if (z < 0) z = 0;
        if (z > 60) z = 60;
    } else if (_menu == JOG_MENU && _list.chosen == 0) {
        static const float STEPS[5] = {0.1f, 0.5f, 1, 5, 10};
        int8_t i = 0;
        while (i < 4 && STEPS[i] < _step - 0.01f) i++;
        i += by;
        _step = STEPS[i < 0 ? 0 : i > 4 ? 4 : i];
    } else if (_menu == JOG_MENU) {
        if (writing()) { _list.changing = false; refuse(PSTR("Not while it writes")); return; }
        if (!machine::jog('W' + _list.chosen, by * _step)) refuse(PSTR("No further that way"));
    }
}

void Ui::click() {
    if (_menu != NO_MENU) { choose(); return; }
    machine::Card card = machine::card();
    switch (_shown) {
        case AT_SWAP: case AT_LOOK: case AT_COUNTDOWN:
            _going_on = true;                           // the computer reads it with M71
            _pressed = _now;
            break;
        case AT_FINISHED:
            _stage = 0;
            _message[0] = 0;
            if (card == machine::CARD_DONE) machine::set_card(machine::CARD_IDLE);
            break;
        case AT_WRITING:
            if (card == machine::CARD_RUNNING) { machine::set_card(machine::CARD_PAUSED); ::sound.play(PAUSED); break; }
            if (card == machine::CARD_PAUSED) { machine::set_card(machine::CARD_RUNNING); ::sound.play(GOES_ON); break; }
            open(MAIN_MENU);
            break;
        case AT_HOMING: break;
        default: open(MAIN_MENU, 0); break;
    }
}

void Ui::choose() {
    uint8_t i = _list.chosen;
    bool busy = machine::working() || writing();
    switch (_menu) {
        case MAIN_MENU:
            if (i == 0) { if (busy) refuse(PSTR("Not while it writes")); else open(HOME_MENU); }
            else if (i == 1) { if (busy) refuse(PSTR("Not while it writes")); else open(JOG_MENU); }
            else if (i == 2) open(PEN_MENU);
            else if (i == 3) _list.changing = !_list.changing;
            else if (i == 4) { ::sound.loudness((Loudness)((::sound.loudness() + 1) % 3)); ::sound.play(PAGE_SEEN); }
            else if (i == 5) { if (busy) refuse(PSTR("Not while it writes")); else open(CARD_MENU); }
            else if (i == 6) open(INFO);
            else _menu = NO_MENU;
            break;
        case HOME_MENU:
            if (i == 4) { open(MAIN_MENU, 0); break; }
            if (busy) { refuse(PSTR("Not while it writes")); break; }
            if (i == 1 || i == 2) { machine::home('W' + i); break; }
            _ask_axis = i ? 'Z' : 'A';
            _asked_in = HOME_MENU;
            open(ASK);
            break;
        case JOG_MENU:
            if (i == 4) { open(MAIN_MENU, 1); break; }
            if (i && !_list.changing && busy) { refuse(PSTR("Not while it writes")); break; }
            if (i && !machine::homed('W' + i)) { refuse(PSTR("Home it first")); break; }
            _list.changing = !_list.changing;
            break;
        case PEN_MENU:
            if (i == 4) open(MAIN_MENU, 2);
            else if (i < 2) _list.changing = !_list.changing;
            else if (busy) refuse(PSTR("Not while it writes"));
            else if (i == 2) { if (machine::homed('Z')) machine::try_pen(); else refuse(PSTR("Home Z first")); }
            else { _ask_axis = 'M'; _asked_in = PEN_MENU; open(ASK); }
            break;
        case CARD_MENU:
            if (i >= _files) { open(MAIN_MENU, 5); break; }
            if (busy) { refuse(PSTR("Not while it writes")); break; }
            if (machine::start_card(i)) { _menu = NO_MENU; _ink.clear(); _page = 0; _minutes = View::NO_MINUTES; ::sound.play(GOES_ON); }
            else refuse(PSTR("It cannot be read"));
            break;
        case ASK: {
            Menu back = _asked_in;
            char axis = _ask_axis;
            open(back, axis == 'A' ? 0 : 3);
            if (busy) refuse(PSTR("Not while it writes"));
            else if (axis == 'M') machine::test_z_motor();
            else machine::home(axis);
            break;
        }
        case INFO: open(MAIN_MENU, 6); break;
        default: break;
    }
}
