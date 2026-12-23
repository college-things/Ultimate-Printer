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

// What the button does here, beside a small knob. The knob is filled where it is to be held.
static void foot(Canvas& c, const char* words, bool hold = false, int16_t x = 3) {
    if (!c.sees(53, 63)) return;
    if (hold) c.disc(x + 3, 58, 3); else { c.circle(x + 3, 58, 3); c.dot(x + 3, 58); }
    c.text_P(x + 11, 62, FONT_SMALL, words);
}

// A pencil that stands with its point at x, y and leans to the right.
static void draw_pencil(Canvas& c, int16_t x, int16_t y) {
    if (!c.sees(y - 18, y)) return;
    Spot body[4] = {{x, y}, {(int16_t)(x + 2), (int16_t)(y - 6)}, {(int16_t)(x + 10), (int16_t)(y - 18)}, {(int16_t)(x + 15), (int16_t)(y - 15)}};
    c.color(0); c.quad(body);
    Spot wood[4] = {{x, y}, {(int16_t)(x + 2), (int16_t)(y - 6)}, {(int16_t)(x + 7), (int16_t)(y - 3)}, {x, y}};
    c.quad(wood); c.color(1);
    c.line(x, y, x + 2, y - 6); c.line(x, y, x + 6, y - 3); c.line(x + 2, y - 6, x + 6, y - 3);
    c.line(x + 2, y - 6, x + 10, y - 18); c.line(x + 6, y - 3, x + 14, y - 15);
    c.line(x + 10, y - 18, x + 14, y - 15);
    c.line(x + 8, y - 15, x + 12, y - 12);              // where the eraser begins
    c.line(x, y, x + 1, y - 1);
}

// It writes a row of loops, looks at them for a while, and begins anew.
static void draw_loops(Canvas& c, uint32_t ms, int16_t x, int16_t y) {
    static const uint8_t ENOUGH = 216;                  // 64ths of a turn: three loops and a way out
    uint16_t beat = ms % 20000;
    uint8_t to = beat < 9000 ? (uint32_t)beat * ENOUGH / 9000 : ENOUGH;
    uint8_t from = beat > 18400 ? (uint32_t)(beat - 18400) * ENOUGH / 1600 : 0;     // it fades from its beginning
    int16_t px = 0, py = 0;
    for (uint8_t t = from & ~3; ; t += 4) {
        if (t > to) t = to;
        int16_t nx = x + t * 5 / 32 - (int16_t)sine(t & 63) * 5 / 127, ny = y - 6 + (int16_t)sine((t + 16) & 63) * 6 / 127;
        if (t > (from & ~3)) c.line(px, py, nx, ny);
        px = nx; py = ny;
        if (t >= to) break;
    }
    if (beat < 18400) draw_pencil(c, px, py);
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
    c.text_P(3, 16, FONT_HEAD, v.homed ? PSTR("Ready") : PSTR("Not homed"));
    if (v.computer) { c.picture(114, 3, 11, 9, MONITOR); c.box(116, 5, 7, 2); }
    if (v.message[0]) {
        say(c, 3, 31, 78, v.message);
    } else if (v.homed) {
        c.text_P(3, 31, FONT_SMALL, v.computer ? PSTR("Lay the notebook") : PSTR("Open the app"));
        c.text_P(3, 42, FONT_SMALL, v.computer ? PSTR("and start.") : PSTR("on the Mac."));
    } else {
        c.text_P(3, 31, FONT_SMALL, PSTR("Take the pencil"));
        c.text_P(3, 42, FONT_SMALL, PSTR("out, then home."));
    }
    if (v.homed) {
        draw_loops(c, v.ms, 82, 47);
    } else {                                            // the pencil is lifted out
        int16_t up = v.ms % 4000 / 80;
        if (up > 10) up = 10;
        draw_pencil(c, 100, 48 - up);
        c.line(94, 50, 112, 50, 0x5555);
    }
    foot(c, PSTR("Menu"));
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
        if (v.paused) c.text_P(3, 10, FONT_BOLD, PSTR("Paused"));
        else if (v.page && v.pages) { snprintf_P(words, sizeof words, v.pages > 9 ? PSTR("Page %u/%u") : PSTR("Page %u of %u"), v.page, v.pages); c.text(3, 10, FONT_BOLD, words); }
        else if (v.page) { snprintf_P(words, sizeof words, PSTR("Page %u"), v.page); c.text(3, 10, FONT_BOLD, words); }
        else c.text_P(3, 10, FONT_BOLD, v.card ? PSTR("From the card") : PSTR("Writing"));
    } else if (part == 1) {
        if (v.percent != View::NO_PERCENT) {
            if (c.sees(14, 40)) {
                snprintf_P(words, sizeof words, PSTR("%u"), v.percent);
                c.text(3, 39, FONT_BIG, words);
                if (v.percent < 100) c.text(c.width(FONT_BIG, words) + 6, 39, FONT_SMALL, "%");       // beside 100 there is no room
            }
            int16_t end = 3 + (uint16_t)121 * v.percent / 100;      // what is written is a stroke, what is left a dotted line
            c.line(3, 60, 124, 60, 0x1111);
            c.box(3, 59, end - 2, 3);
            c.disc(end, 60, 2);
        } else {
            draw_pet(c, 10 + (sine(v.ms >> 6 & 63) >> 4), 16, v.pet, 2);
        }
    } else if (part == 2) {
        if (!c.sees(42, 55)) return true;
        if (v.minutes != View::NO_MINUTES) {
            if (v.minutes == 0) snprintf_P(words, sizeof words, PSTR("almost done"));
            else if (v.minutes < 100) snprintf_P(words, sizeof words, PSTR("%u min left"), v.minutes);
            else snprintf_P(words, sizeof words, PSTR("%u h %02u left"), v.minutes / 60, v.minutes % 60);
            c.text(3, 52, FONT_SMALL, words);
        } else if (v.card) c.text_P(3, 52, FONT_SMALL, v.paused ? PSTR("Click: go on") : PSTR("Click: pause"));
        else if (v.message[0]) c.text(3, 52, FONT_SMALL, v.message);
    } else {
        draw_page(c, v, 62, 1);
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
    if (v.going_on) { c.text_P(3, 61, FONT_BOLD, PSTR("Thank you")); return; }
    if (v.message[0] && step != Scene::HANDS_OFF) {
        char caption[16];
        strncpy_P(caption, STEPS[step], sizeof caption);
        if (c.width(FONT_BOLD, caption) + c.width(FONT_SMALL, v.message) < 119) c.right(125, 61, FONT_SMALL, v.message);
        else if (v.ms % 3200 < 1300) { c.middle(64, 61, FONT_SMALL, v.message); return; }      // too long to stand beside: by turns
    }
    c.text_P(3, 61, FONT_BOLD, STEPS[step]);
    if (step == Scene::HANDS_OFF) c.right(125, 61, FONT_SMALL, "then click");
    else if (!v.message[0]) for (uint8_t i = 0; i < 4; i++) { if (i == step) c.disc(101 + i * 7, 58, 2); else c.dot(101 + i * 7, 58); }
}

static void draw_look(Canvas& c, const View& v) {
    // A page, and what is being read on it. The line swings up and down as a pendulum does, slower at the ends.
    int16_t scan = 18 - sine((v.ms / 44 + 16) & 63) * 17 / 127;            // 1 to 35
    c.frame(8, 3, 36, 44, 1);
    for (uint8_t i = 0; i < 5; i++) c.line(14, 10 + i * 8, 38, 10 + i * 8, 0x1111);
    int16_t y = 6 + scan;
    c.color(0); c.box(5, y - 2, 42, 5); c.color(1);
    c.line(5, y, 46, y);
    // The eye that follows it.
    const int16_t X = 88, Y = 25, W = 30, H = 17;
    bool blink = v.ms % 5600 > 5440;
    for (int16_t i = -W; i <= W; i++) {
        int16_t open = blink ? 0 : H - (int32_t)H * i * i / (W * W);
        c.dot(X + i, Y + open); c.dot(X + i, Y - open); c.dot(X + i, Y - open - 1);     // the upper lid is the heavier one
    }
    if (!blink) {
        int16_t px = X - 7, py = Y - 4 + scan * 8 / 35;
        c.circle(px, py, 9);
        c.disc(px, py, 4);
        c.color(0); c.box(px + 1, py - 3, 2, 2); c.color(1);
    }
    if (v.message[0]) c.middle(64, 61, FONT_SMALL, v.message);
    else c.middle_P(64, 61, FONT_SMALL, v.going_on ? PSTR("Once more") : PSTR("Looking at the page"));
}

static void draw_countdown(Canvas& c, const View& v) {
    // A ring that empties once a second, and the seconds in it.
    uint8_t left = 128 - (uint32_t)(v.ms % 1000) * 128 / 1000;
    for (uint8_t i = 0; i < 128; i++) {
        uint8_t k = i >> 1;                             // between two of the table's 64 steps: their middle
        int16_t sx = i & 1 ? (sine(k) + sine((k + 1) & 63)) / 2 : sine(k), sy = i & 1 ? (sine((k + 16) & 63) + sine((k + 17) & 63)) / 2 : sine((k + 16) & 63);
        int16_t x = 31 + (sx * 27 + (sx > 0 ? 63 : -63)) / 127, y = 32 - (sy * 27 + (sy > 0 ? 63 : -63)) / 127;
        if (i < left) c.box(x - 1, y - 1, 3, 3);
        else if (!(i & 7)) c.dot(x, y);
    }
    char words[4];
    snprintf_P(words, sizeof words, PSTR("%u"), v.seconds);
    c.middle(32, v.seconds > 9 ? 44 : 48, v.seconds > 9 ? FONT_BIG : FONT_HUGE, words);
    c.text_P(70, 15, FONT_TITLE, PSTR("Hands"));
    c.text_P(70, 28, FONT_TITLE, PSTR("off"));
    c.text_P(70, 43, FONT_SMALL, PSTR("Starting"));
    foot(c, PSTR("Hold: stop"), true, 67);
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
    c.line(6, 46, 36, 46, 0x5555);
    c.text_P(48, 28, FONT_HEAD, PSTR("Finished"));
    char words[24];
    if (v.message[0]) say(c, 48, 41, 78, v.message);
    else if (v.pages) {
        snprintf_P(words, sizeof words, v.pages == 1 ? PSTR("%u page") : PSTR("%u pages"), v.pages);
        c.text(48, 41, FONT_SMALL, words);
    }
    foot(c, PSTR("Home"));
}

static void draw_stopped(Canvas& c, const View& v) {
    // The sign that everybody knows.
    static const int8_t CORNER[8][2] PROGMEM = {{-9, -22}, {9, -22}, {22, -9}, {22, 9}, {9, 22}, {-9, 22}, {-22, 9}, {-22, -9}};
    Spot at[8];
    for (uint8_t i = 0; i < 8; i++) at[i] = {(int16_t)(27 + (int8_t)pgm_read_byte(&CORNER[i][0])), (int16_t)(25 + (int8_t)pgm_read_byte(&CORNER[i][1]))};
    Spot high[4] = {at[7], at[0], at[1], at[2]}, body[4] = {at[7], at[2], at[3], at[6]}, low[4] = {at[6], at[3], at[4], at[5]};
    c.quad(high); c.quad(body); c.quad(low);
    c.color(0);
    c.picture(19, 15, 16, 20, HAND);
    c.color(1);
    c.text_P(58, 16, FONT_TITLE, PSTR("Stopped"));
    c.text_P(58, 32, FONT_SMALL, PSTR("The pen is up."));
    c.text_P(58, 43, FONT_SMALL, PSTR("See the Mac."));
    foot(c, PSTR("Menu"), false, 58);
    (void)v;
}

static void draw_homing(Canvas& c, const View& v) {
    char words[12];
    snprintf_P(words, sizeof words, PSTR("Homing %c"), v.axis);
    c.text(3, 16, FONT_HEAD, words);
    c.text_P(3, 31, FONT_SMALL, v.axis == 'Z' ? PSTR("The pen goes down") : v.axis == 'X' ? PSTR("The head goes right") : PSTR("The bed comes out"));
    c.text_P(3, 42, FONT_SMALL, PSTR("to its switch."));
    // Which way: the plate and an arrow.
    if (v.axis == 'Z') { c.line(110, 8, 110, 34); c.line(105, 29, 110, 34); c.line(115, 29, 110, 34); c.line(98, 40, 122, 40); }
    else if (v.axis == 'X') { c.line(104, 28, 120, 28); c.line(115, 23, 120, 28); c.line(115, 33, 120, 28); c.line(124, 18, 124, 38); }
    else { c.line(103, 16, 117, 16); c.line(103, 16, 98, 36); c.line(117, 16, 122, 36); c.line(98, 36, 122, 36); c.line(110, 20, 110, 32); c.line(106, 28, 110, 32); c.line(114, 28, 110, 32); }
    c.disc(6, 51, 3); c.text_P(14, 54, FONT_SMALL, PSTR("Hold: stop"));
}                                                       // rows 58 to 62 are the running bar, painted while the motors turn

static void draw_list(Canvas& c, const View& v) {
    const List& l = *v.list;
    c.text_P(4, 9, FONT_BOLD, l.title);
    c.line(0, 12, 127, 12, 0x5555);
    char name[18], value[10], count[8];
    if (l.count > 4) {
        snprintf_P(count, sizeof count, PSTR("%u/%u"), l.chosen + 1, l.count);
        c.right(123, 9, FONT_TINY, count);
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
        c.box(126, from, 2, high);
    }
}

static void draw_ask(Canvas& c, const View& v) {
    char words[64];
    strncpy_P(words, v.question, sizeof words - 1);
    words[sizeof words - 1] = 0;
    char* second = strchr(words, '\n');
    char* third = 0;
    if (second) { *second++ = 0; third = strchr(second, '\n'); if (third) *third++ = 0; }
    c.text(3, 13, FONT_TITLE, words);
    if (second) c.text(3, 27, FONT_SMALL, second);
    if (third) c.text(3, 38, FONT_SMALL, third);
    c.box(0, 48, 62, 15); c.color(0); c.middle_P(31, 59, FONT_BOLD, PSTR("Click: go")); c.color(1);
    c.frame(66, 48, 62, 15, 1); c.middle_P(97, 59, FONT_SMALL, PSTR("Turn: back"));
}

static void draw_info(Canvas& c, const View& v) {
    char words[28];
    c.text_P(3, 13, FONT_TITLE, PSTR("Pen plotter"));
    c.right(125, 13, FONT_SMALL, FIRMWARE_VERSION_STRING);
    uint32_t minutes = v.ms / 60000;                    // here: since the board started
    snprintf_P(words, sizeof words, PSTR("On for %lu h %02lu min"), (unsigned long)(minutes / 60), (unsigned long)(minutes % 60));
    c.text(3, 26, FONT_SMALL, words);
    snprintf_P(words, sizeof words, PSTR("%lu moves made"), (unsigned long)v.moves);
    c.text(3, 37, FONT_SMALL, words);
    snprintf_P(words, sizeof words, PSTR("%d bytes free"), v.free_ram);
    c.text(3, 48, FONT_SMALL, words);
    draw_pet(c, 106, 44, v.pet, 1);
    foot(c, PSTR("Back"));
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
