#include "view.h"
#include "cat_animation.h"
#include "../version.h"
#include <stdio.h>

static const uint8_t MONITOR[] PROGMEM = {      // 11 x 9
    0xff, 0x07, 0x01, 0x04, 0x01, 0x04, 0x01, 0x04, 0x01, 0x04, 0xff, 0x07, 0x20, 0x00, 0x20, 0x00, 0xfc, 0x01};
static const uint8_t HAND[] PROGMEM = {         // 16 x 20: a raised hand
    0x80, 0x01, 0xb0, 0x0d, 0xb0, 0x0d, 0xb0, 0x0d, 0xb0, 0x6d, 0xb0, 0x6d, 0xb0, 0x6d, 0xb0, 0x6d, 0xb0, 0x6d, 0xb6, 0x6d,
    0xf6, 0x7f, 0xf6, 0x7f, 0xfe, 0x7f, 0xfe, 0x7f, 0xfc, 0x7f, 0xfc, 0x7f, 0xf8, 0x3f, 0xf0, 0x3f, 0xe0, 0x1f, 0xe0, 0x1f};

// Sine of a 64th of a turn, times 127, for the first quarter.
static const uint8_t SINE[17] PROGMEM = {0, 12, 25, 37, 49, 60, 71, 81, 90, 98, 106, 112, 117, 122, 125, 126, 127};
static int8_t sine(uint8_t turn) {
    uint8_t q = turn & 31;
    int8_t v = pgm_read_byte(&SINE[q > 16 ? 32 - q : q]);
    return turn & 32 ? -v : v;
}

static void foot(Canvas& c, const char* words) {        // what the button does here
    c.line(0, 51, 127, 51, 0x1111);
    c.text_P(0, 61, FONT_SMALL, words);
}

// A text of the computer in one line or two, broken at a space.
static void say(Canvas& c, int16_t x, int16_t y, int16_t wide, const char* words) {
    if (!c.sees(y - 10, y + 13)) return;
    char first[21];
    strncpy(first, words, 20);
    first[20] = 0;
    const char* rest = words + strlen(first);
    while (c.width(FONT_SMALL, first) > wide) {
        char* space = strrchr(first, ' ');
        if (!space) break;
        *space = 0;
        rest = words + (space - first) + 1;
    }
    c.text(x, y, FONT_SMALL, first);
    c.text(x, y + 11, FONT_SMALL, rest);
}

static void draw_pet(Canvas& c, int16_t x, int16_t y, uint8_t picture, uint8_t times) {
    const uint8_t* bits = (const uint8_t*)pgm_read_ptr(&cat_frames[picture]);
    c.picture(x, y, CAT_WIDTH, CAT_HEIGHT, bits, times);
}

static void draw_home(Canvas& c, const View& v) {
    c.text_P(0, 12, FONT_TITLE, v.homed ? PSTR("Ready") : PSTR("Not homed"));
    c.picture(115, 2, 11, 9, MONITOR);
    if (v.computer) c.box(117, 4, 7, 2); else c.line(112, 12, 127, 0);
    if (v.message[0]) {
        say(c, 0, 27, 92, v.message);
    } else if (v.homed) {
        c.text_P(0, 27, FONT_SMALL, v.computer ? PSTR("Lay the notebook,") : PSTR("Open the app"));
        c.text_P(0, 38, FONT_SMALL, v.computer ? PSTR("start on the Mac.") : PSTR("on the Mac."));
    } else {
        c.text_P(0, 27, FONT_SMALL, PSTR("Take the pencil"));
        c.text_P(0, 38, FONT_SMALL, PSTR("out, then home."));
    }
    draw_pet(c, 94, 16, v.pet, 2);
    c.line(90, 45, 127, 45);
    foot(c, PSTR("Click: menu"));
    char place[24];
    if (v.homed) {
        snprintf_P(place, sizeof place, PSTR("%d %d %d.%d"), v.x / 10, v.y / 10, v.z / 10, (v.z < 0 ? -v.z : v.z) % 10);
        c.right(128, 61, FONT_TINY, place);
    } else if (!v.motors_on) {
        c.right(128, 61, FONT_SMALL, "motors off");
    }
}

// The page in small. It stands at a multiple of 8, so that its dots can be copied eight at a time.
static void draw_page(Canvas& c, const View& v, int16_t x, int16_t y) {
    c.color(0);
    c.box(x - 1, y, Ink::ACROSS + 5, Ink::DOWN + 4);
    c.color(1);
    c.frame(x, y, Ink::ACROSS + 4, Ink::DOWN + 4, 1);
    x += 2; y += 2;
    for (uint8_t j = 0; j < Ink::DOWN; j++)
        c.bytes(x, y + j, v.ink->line_of(j), Ink::ACROSS / 8);
    if (!v.ink->pen_x() && !v.ink->pen_y()) return;
    int16_t px = x + v.ink->pen_x(), py = y + v.ink->pen_y();       // the pen, slanting up from where it is
    c.color(0);
    c.box(px - 1, py - 1, 3, 3);
    c.color(1);
    c.dot(px, py);
    c.line(px + 1, py - 1, px + 4, py - 4);
    c.line(px + 1, py - 2, px + 3, py - 4);
}

static bool draw_writing(Canvas& c, const View& v, uint8_t part) {
    char words[24];
    if (part == 0) {
        if (v.paused) c.text_P(0, 10, FONT_BOLD, PSTR("Paused"));
        else if (v.page && v.pages) { snprintf_P(words, sizeof words, v.pages > 9 ? PSTR("Page %u/%u") : PSTR("Page %u of %u"), v.page, v.pages); c.text(0, 10, FONT_BOLD, words); }
        else if (v.page) { snprintf_P(words, sizeof words, PSTR("Page %u"), v.page); c.text(0, 10, FONT_BOLD, words); }
        else c.text_P(0, 10, FONT_BOLD, v.card ? PSTR("From the card") : PSTR("Writing"));
    } else if (part == 1) {
        if (v.percent != View::NO_PERCENT) {
            if (c.sees(14, 40)) {
                snprintf_P(words, sizeof words, PSTR("%u"), v.percent);
                c.text(0, 39, FONT_BIG, words);
                c.text(c.width(FONT_BIG, words) + 3, 39, FONT_TITLE, "%");
            }
            c.frame(0, 57, 128, 7, 1);
            c.box(2, 59, (uint16_t)124 * v.percent / 100, 3);
        } else {
            draw_pet(c, 4 + (sine(v.ms >> 6 & 63) >> 4), 16, v.pet, 2);
        }
    } else if (part == 2) {
        if (!c.sees(42, 55)) return true;
        if (v.minutes != View::NO_MINUTES) {
            if (v.minutes == 0) snprintf_P(words, sizeof words, PSTR("almost done"));
            else if (v.minutes < 100) snprintf_P(words, sizeof words, PSTR("%u min left"), v.minutes);
            else snprintf_P(words, sizeof words, PSTR("%u h %02u left"), v.minutes / 60, v.minutes % 60);
            c.text(0, 52, FONT_SMALL, words);
        } else if (v.card) c.text_P(0, 52, FONT_SMALL, v.paused ? PSTR("Click: go on") : PSTR("Click: pause"));
        else if (v.message[0]) c.text(0, 52, FONT_SMALL, v.message);
    } else {
        draw_page(c, v, 62, 2);
        return false;
    }
    return true;
}

static void draw_swap(Canvas& c, const View& v) {
    v.scene->draw(c);
    static const char STEPS[4][16] PROGMEM = {"Straps off", "Turn the page", "Straps on", "Hands off"};
    uint8_t step = v.scene->step();
    if (!c.sees(52, 63)) return;
    c.color(0); c.box(0, 52, 128, 12); c.color(1);
    if (v.going_on) { c.text_P(0, 61, FONT_BOLD, PSTR("Thanks, looking...")); return; }
    if (v.message[0] && step != Scene::HANDS_OFF) {
        char caption[16];
        strncpy_P(caption, STEPS[step], sizeof caption);
        if (c.width(FONT_BOLD, caption) + c.width(FONT_SMALL, v.message) < 125) c.right(128, 61, FONT_SMALL, v.message);
        else if (v.ms % 3200 < 1300) { c.middle(64, 61, FONT_SMALL, v.message); return; }      // too long to stand beside: by turns
    }
    c.text_P(0, 61, FONT_BOLD, STEPS[step]);
    if (step == Scene::HANDS_OFF) c.right(128, 61, FONT_SMALL, "then click");
    else if (!v.message[0]) for (uint8_t i = 0; i < 4; i++) { if (i == step) c.box(102 + i * 7, 55, 5, 5); else c.box(104 + i * 7, 57, 2, 2); }
}

static void draw_look(Canvas& c, const View& v) {
    // A page, and what is being read on it.
    uint16_t beat = v.ms % 2800;
    int16_t scan = beat < 1400 ? beat / 40 : 70 - beat / 40;               // 0 to 35 and back
    c.frame(4, 3, 40, 46, 1);
    for (uint8_t i = 0; i < 5; i++) c.line(9, 12 + i * 8, 38, 12 + i * 8, 0x1111);
    int16_t y = 7 + scan;
    c.color(0); c.box(1, y - 1, 46, 4); c.color(1);
    c.box(1, y, 46, 2);
    // The eye that follows it.
    const int16_t X = 88, Y = 26, W = 34, H = 19;
    bool blink = v.ms % 5600 > 5440;
    for (int16_t i = -W; i <= W; i++) {
        int16_t open = blink ? 1 : H - (int32_t)H * i * i / (W * W);
        c.dot(X + i, Y - open); c.dot(X + i, Y + open);
        c.dot(X + i, Y - open - 1);
    }
    if (!blink) {
        int16_t px = X - 9, py = Y - 5 + scan * 10 / 35;
        c.circle(px, py, 10);
        c.disc(px, py, 5);
        c.color(0); c.box(px + 1, py - 4, 3, 3); c.color(1);
        for (uint8_t i = 0; i < 5; i++) {                                   // lashes
            int8_t s = (int8_t)i - 2;
            int16_t from = Y - H + s * s * 2;
            c.line(X + s * 12, from - 3, X + s * 14, from - 7);
        }
    }
    foot(c, v.message[0] ? "" : v.going_on ? PSTR("Once more...") : PSTR("Looking at the page"));
    if (v.message[0]) c.text(0, 61, FONT_SMALL, v.message);
}

static void draw_countdown(Canvas& c, const View& v) {
    // A ring that empties, and the seconds in it.
    uint8_t left = 64 - (uint32_t)(v.ms % 1000) * 64 / 1000;                // it runs round once a second
    for (uint8_t i = 0; i < 64; i++) {
        int16_t sx = sine(i), sy = -sine((i + 16) & 63);
        int16_t x = 28 + sx * 26 / 127, y = 32 + sy * 26 / 127;
        if (i < left) c.line(x, y, 28 + sx * 30 / 127, 32 + sy * 30 / 127);
        else if (!(i & 3)) c.dot(x, y);
    }
    char words[4];
    snprintf_P(words, sizeof words, PSTR("%u"), v.seconds);
    c.middle(29, v.seconds > 9 ? 44 : 48, v.seconds > 9 ? FONT_BIG : FONT_HUGE, words);
    c.middle_P(92, 14, FONT_TITLE, PSTR("Hands off"));
    c.middle_P(92, 28, FONT_SMALL, PSTR("It is about"));
    c.middle_P(92, 39, FONT_SMALL, PSTR("to write."));
    c.line(58, 51, 127, 51, 0x1111);
    c.middle_P(92, 61, FONT_SMALL, PSTR("Hold: stop"));
}

static void draw_finished(Canvas& c, const View& v) {
    // Paper dots that fall, and a pet that is glad.
    for (uint8_t i = 0; i < 14; i++) {
        int16_t x = 4 + i * 37 % 122, y = (v.ms / (28 + i % 5 * 7) + i * 23) % 49;
        if (i & 1) c.dot(x, y); else c.box(x, y, 2, 2);
    }
    uint16_t beat = v.ms % 900;
    int16_t up = beat < 450 ? beat * (450 - beat) / 5600 : 0;
    c.color(0); c.box(4, 10, 122, 38); c.color(1);
    draw_pet(c, 4, 16 - up / 2, beat < 450 ? 4 : v.pet, 2);
    c.line(2, 46, 38, 46);
    c.text_P(46, 26, FONT_TITLE, PSTR("Finished"));
    char words[24];
    if (v.message[0]) say(c, 46, 40, 82, v.message);
    else if (v.pages) {
        snprintf_P(words, sizeof words, v.pages == 1 ? PSTR("%u page") : PSTR("%u pages"), v.pages);
        c.text(46, 40, FONT_SMALL, words);
    }
    foot(c, PSTR("Click: home"));
}

static void draw_stopped(Canvas& c, const View& v) {
    // The sign that everybody knows.
    static const int8_t CORNER[8][2] PROGMEM = {{-9, -22}, {9, -22}, {22, -9}, {22, 9}, {9, 22}, {-9, 22}, {-22, 9}, {-22, -9}};
    Spot at[8];
    for (uint8_t i = 0; i < 8; i++) at[i] = {(int16_t)(24 + (int8_t)pgm_read_byte(&CORNER[i][0])), (int16_t)(23 + (int8_t)pgm_read_byte(&CORNER[i][1]))};
    Spot high[4] = {at[7], at[0], at[1], at[2]}, body[4] = {at[7], at[2], at[3], at[6]}, low[4] = {at[6], at[3], at[4], at[5]};
    c.quad(high); c.quad(body); c.quad(low);
    c.color(0);
    c.picture(16, 13, 16, 20, HAND);
    c.color(1);
    c.text_P(54, 16, FONT_TITLE, PSTR("Stopped"));
    c.text_P(54, 30, FONT_SMALL, PSTR("The pen is up."));
    c.text_P(54, 41, FONT_SMALL, PSTR("Go on from"));
    c.text_P(54, 51, FONT_SMALL, PSTR("the Mac."));
    c.text_P(0, 61, FONT_SMALL, PSTR("Click: menu"));
    (void)v;
}

static void draw_homing(Canvas& c, const View& v) {
    char words[12];
    snprintf_P(words, sizeof words, PSTR("Homing %c"), v.axis);
    c.text(0, 12, FONT_TITLE, words);
    c.text_P(0, 28, FONT_SMALL, v.axis == 'Z' ? PSTR("The pen goes down") : v.axis == 'X' ? PSTR("The head goes right") : PSTR("The bed comes out"));
    c.text_P(0, 39, FONT_SMALL, PSTR("to its switch."));
    // Which way: the plate and an arrow.
    if (v.axis == 'Z') { c.line(110, 8, 110, 34); c.line(105, 29, 110, 34); c.line(115, 29, 110, 34); c.line(98, 40, 122, 40); }
    else if (v.axis == 'X') { c.line(96, 28, 120, 28); c.line(115, 23, 120, 28); c.line(115, 33, 120, 28); c.line(124, 18, 124, 38); }
    else { c.line(103, 16, 117, 16); c.line(103, 16, 98, 36); c.line(117, 16, 122, 36); c.line(98, 36, 122, 36); c.line(110, 20, 110, 32); c.line(106, 28, 110, 32); c.line(114, 28, 110, 32); }
    c.text_P(0, 54, FONT_SMALL, PSTR("Hold the button: stop"));
}                                                       // rows 58 to 62 are the running bar, painted while the motors turn

static void draw_list(Canvas& c, const View& v) {
    const List& l = *v.list;
    c.text_P(0, 9, FONT_BOLD, l.title);
    c.line(0, 12, 127, 12);
    char name[18], value[10], count[8];
    if (l.count > 4) {
        snprintf_P(count, sizeof count, PSTR("%u/%u"), l.chosen + 1, l.count);
        c.right(128, 9, FONT_TINY, count);
    }
    for (uint8_t i = 0; i < 4 && l.first + i < l.count; i++) {
        int16_t y = 14 + i * 12;
        if (!c.sees(y, y + 12)) continue;
        name[0] = value[0] = 0;
        l.row(l.first + i, name, value);
        bool chosen = l.first + i == l.chosen;
        if (chosen) { c.box(0, y + 1, 123, 11); c.dot(0, y + 1); c.color(0); c.dot(0, y + 1); c.dot(122, y + 1); c.dot(0, y + 11); c.dot(122, y + 11); }
        c.text(4, y + 10, FONT_SMALL, name);
        if (value[0]) {
            int16_t w = c.width(FONT_BOLD, value);
            if (chosen && l.changing) {                 // the value stands in a window with an arrow on each side
                c.color(0); c.box(112 - w - 4, y + 2, w + 7, 9); c.color(1);
                c.text(112 - w, y + 10, FONT_BOLD, value);
                c.color(0);
                for (uint8_t k = 0; k < 3; k++) { c.line(112 - w - 7 - k, y + 6 - (2 - k), 112 - w - 7 - k, y + 6 + (2 - k)); c.line(117 + k, y + 6 - (2 - k), 117 + k, y + 6 + (2 - k)); }
            } else c.text(119 - w, y + 10, FONT_BOLD, value);
        }
        c.color(1);
    }
    if (l.count > 4) {
        uint8_t high = 48 * 4 / l.count, from = 15 + (uint16_t)(48 - high) * l.first / (l.count - 4);
        c.line(126, 15, 126, 62, 0x5555);
        c.box(125, from, 3, high);
    }
}

static void draw_ask(Canvas& c, const View& v) {
    char words[64];
    strncpy_P(words, v.question, sizeof words - 1);
    words[sizeof words - 1] = 0;
    char* second = strchr(words, '\n');
    char* third = 0;
    if (second) { *second++ = 0; third = strchr(second, '\n'); if (third) *third++ = 0; }
    c.text(0, 12, FONT_TITLE, words);
    if (second) c.text(0, 27, FONT_SMALL, second);
    if (third) c.text(0, 38, FONT_SMALL, third);
    c.box(0, 48, 62, 15); c.color(0); c.middle_P(31, 59, FONT_BOLD, PSTR("Click: go")); c.color(1);
    c.frame(66, 48, 62, 15, 1); c.middle_P(97, 59, FONT_SMALL, PSTR("Turn: back"));
}

static void draw_info(Canvas& c, const View& v) {
    char words[28];
    c.text_P(0, 12, FONT_TITLE, PSTR("Pen plotter"));
    c.right(128, 11, FONT_BOLD, FIRMWARE_VERSION_STRING);
    c.line(0, 15, 127, 15);
    uint32_t minutes = v.ms / 60000;                    // here: since the board started
    snprintf_P(words, sizeof words, PSTR("On for %lu h %02lu min"), (unsigned long)(minutes / 60), (unsigned long)(minutes % 60));
    c.text(0, 26, FONT_SMALL, words);
    snprintf_P(words, sizeof words, PSTR("%lu moves made"), (unsigned long)v.moves);
    c.text(0, 37, FONT_SMALL, words);
    snprintf_P(words, sizeof words, PSTR("%d bytes free"), v.free_ram);
    c.text(0, 48, FONT_SMALL, words);
    draw_pet(c, 108, 34, v.pet, 1);
    foot(c, PSTR("Click: back"));
}

bool draw_view(Canvas& c, const View& v, uint8_t part) {
    c.color(1);
    switch (v.screen) {
        case AT_HOME: draw_home(c, v); break;
        case AT_WRITING: if (draw_writing(c, v, part)) return true; break;
        case AT_SWAP: draw_swap(c, v); break;
        case AT_LOOK: draw_look(c, v); break;
        case AT_COUNTDOWN: draw_countdown(c, v); break;
        case AT_FINISHED: draw_finished(c, v); break;
        case AT_STOPPED: draw_stopped(c, v); break;
        case AT_HOMING: draw_homing(c, v); break;
        case AT_LIST: draw_list(c, v); break;
        case AT_ASK: draw_ask(c, v); break;
        case AT_INFO: draw_info(c, v); break;
    }
    if (v.holding) {
        c.color(0); c.box(0, 50, 128, 14); c.color(1);
        c.frame(0, 51, 128, 13, 1);
        c.box(2, 53, (uint16_t)124 * v.holding / 100, 9);
        c.color(2);
        c.middle_P(64, 61, FONT_SMALL, PSTR("Keep holding: stop"));
        c.color(1);
    }
    return false;
}
