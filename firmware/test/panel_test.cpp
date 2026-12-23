// Checks on a computer what the board does besides moving: the lines for the display, the stop with the button, the
// button, the sounds, the motors held during a page change, and what the display shows when.
#include <Arduino.h>
#include <stdio.h>
#include <string.h>
#include "fake_machine.h"
#include "../src/gcode/parser.h"
#include "../src/motion/hold.h"
#include "../src/ui/knob.h"
#include "../src/ui/ui.h"

static int failed = 0, checked = 0;
#define CHECK(what) do { checked++; if (!(what)) { failed++; printf("  NOT SO, line %d: %s\n", __LINE__, #what); } } while (0)

static GCodeParser reader;

static void lines() {
    ParsedGCodeCommand c = reader.parse("M73 P42 R7 C2 D14");
    CHECK(c.type == GCODE_M73 && c.panel.p == 42 && c.panel.r == 7 && c.panel.c == 2 && c.panel.d == 14);
    c = reader.parse("M73 R7");
    CHECK(c.type == GCODE_M73 && c.panel.p == -1 && c.panel.r == 7 && c.panel.c == -1 && c.panel.d == -1);
    c = reader.parse("M70 S3 R5");
    CHECK(c.type == GCODE_M70 && c.panel.s == 3 && c.panel.r == 5);
    c = reader.parse("M300 S880 P120");
    CHECK(c.type == GCODE_M300 && c.panel.s == 880 && c.panel.p == 120 && c.panel.k == -1);
    c = reader.parse("M300 K4");
    CHECK(c.type == GCODE_M300 && c.panel.k == 4);
    CHECK(reader.parse("M71").type == GCODE_M71 && reader.parse("M108").type == GCODE_M108);
    c = reader.parse("M117 Page 2 of 4");
    CHECK(c.type == GCODE_M117 && !strcmp(c.words.text, "Page 2 of 4"));
    c = reader.parse("M117");
    CHECK(c.type == GCODE_M117 && !c.words.text[0]);
    c = reader.parse("M117 123456789012345678901234567890");
    CHECK(c.type == GCODE_M117 && strlen(c.words.text) == 20);
    // The lines of 1.6.1 are read as before, and only the new ones do not wait their turn.
    c = reader.parse("G1 X12.50 Y-3 Z7.25 F1800");
    CHECK(c.type == GCODE_G1 && c.move.has_x && c.move.x_val == 12.5f && c.move.y_val == -3 && c.move.z_val == 7.25f && c.move.f_val == 1800);
    c = reader.parse("G92 Z25");
    CHECK(c.type == GCODE_G92 && c.g92_args.has_z && c.g92_args.z_val == 25 && !c.g92_args.vouched);
    c = reader.parse("G92 Z25 S1");
    CHECK(c.type == GCODE_G92 && c.g92_args.has_z && !c.g92_args.has_x && c.g92_args.vouched);
    c = reader.parse("M810 Z9.5 S4");
    CHECK(c.type == GCODE_M810 && c.move.z_val == 9.5f && c.move.s_val == 4);
    CHECK(reader.parse("M410").type == GCODE_M410 && reader.parse("G38.2 Z4 F60").type == GCODE_G38);
    CHECK(reader.parse("M7").type == GCODE_UNKNOWN && reader.parse("HELLO").type == GCODE_UNKNOWN);
    for (GCodeType t : {GCODE_M70, GCODE_M71, GCODE_M73, GCODE_M108, GCODE_M117, GCODE_M300}) CHECK(isAtOnce(t));
    for (GCodeType t : {GCODE_G0, GCODE_G1, GCODE_G28, GCODE_M400, GCODE_M114, GCODE_M810}) CHECK(!isAtOnce(t));
}

static void latch() {
    Gate g;
    CHECK(!g.refuses(GCODE_G1) && g.open() && g.stops() == 0);
    g.stop();
    CHECK(g.stops() == 1 && g.shut() && g.braking());
    for (GCodeType t : {GCODE_G0, GCODE_G1, GCODE_G28, GCODE_G38, GCODE_G92, GCODE_M999}) CHECK(g.refuses(t));
    for (GCodeType t : {GCODE_M114, GCODE_M810, GCODE_M400, GCODE_M71}) CHECK(!g.refuses(t));
    g.told();
    CHECK(!g.open());                       // it still brakes
    g.braked();
    CHECK(g.open() && !g.refuses(GCODE_G1));
    g.stop();
    g.braked();
    CHECK(!g.open() && g.refuses(GCODE_G1)); // this M108 was sent before the computer could know of the stop
    g.told();
    CHECK(g.open() && !g.shut() && g.stops() == 2);
}

static void knob() {
    Button b;
    int clicks = 0, longs = 0;
    uint32_t t = 0;
    auto hold = [&](bool down, int ms) { for (int i = 0; i < ms; i++) { auto e = b.update(down, t++); clicks += e == Button::CLICK; longs += e == Button::LONG; } };
    hold(false, 100); hold(true, 10); hold(false, 100);
    CHECK(!clicks && !longs);               // a bounce
    hold(true, 90); hold(false, 100);
    CHECK(clicks == 1 && !longs);
    hold(true, 6000);
    CHECK(clicks == 1 && longs == 1);
    hold(false, 100);
    CHECK(clicks == 1 && longs == 1);       // a long press is not a click too, and only one
    Knob k;
    int turned = 0;
    auto notch = [&](int by) { const bool A[4] = {0, 0, 1, 1}, B[4] = {1, 0, 0, 1}; for (int i = 0; i < 4; i++) { int j = by > 0 ? i : 2 - i; turned += k.update(j < 0 ? 1 : A[j], j < 0 ? 1 : B[j]); } };
    k.update(1, 1);
    for (int i = 0; i < 5; i++) notch(1);
    int right = turned;
    for (int i = 0; i < 5; i++) notch(-1);
    CHECK(abs(right) == 10 && turned == 0); // the same way back; two counts for these four steps
}

static void held_motors() {
    const uint32_t MINUTE = 60000;
    Hold h;
    CHECK(!h.holds(0));
    for (uint8_t screen = 1; screen <= 3; screen++) { h.screen(screen, 1000); CHECK(h.holds(1000 + 59 * MINUTE)); CHECK(!h.holds(1000 + 60 * MINUTE)); }
    h.press(1000 + 50 * MINUTE);
    CHECK(h.holds(1000 + 109 * MINUTE) && !h.holds(1000 + 110 * MINUTE));
    h.screen(2, 1000 + 109 * MINUTE);
    CHECK(h.holds(1000 + 168 * MINUTE));
    h.screen(0, 5000); CHECK(!h.holds(5000));
    h.screen(4, 5000); CHECK(!h.holds(5000));
    h.press(6000); CHECK(!h.holds(6000));   // a press alone holds nothing
    h.screen(1, 0xFFFFF000u); CHECK(h.holds(1000)); // over the turn of the clock
}

static void sounds() {
    beeps.clear(); beep_time = 0;
    Sound s;
    auto play = [&](int ms) { for (int i = 0; i < ms; i++) s.update(beep_time++); };
    for (uint8_t m = 1; m < NUMBER_OF_MELODIES; m++) {
        beeps.clear();
        s.play(m);
        play(4000);
        CHECK(!s.playing() && beeps.size() >= 2 && beeps.back().hertz == 0);    // it ends, and in silence
        for (auto& b : beeps) CHECK(!b.hertz || (b.hertz >= 200 && b.hertz <= 4000));
    }
    beeps.clear();
    for (int i = 0; i < 8; i++) CHECK(s.tone(500 + i * 100, 50));
    CHECK(!s.tone(3000, 50));               // the ninth finds no room
    play(1000);
    int heard = 0; for (auto& b : beeps) heard += b.hertz > 0;
    CHECK(heard == 8 && !s.playing());
    s.play(HOMED);                          // its last note rings out: never louder than a moment ago, and faint at the end
    for (int i = 0; i < 130; i++) s.update(beep_time++);
    uint16_t before = beep_width, loudest = before;
    for (int i = 0; i < 440; i++) { s.update(beep_time++); CHECK(beep_width <= before); before = beep_width; }
    CHECK(loudest > 0x4000 && before < 0x0700 && before > 0);
    play(1000);
    beeps.clear(); s.play(SWAP_PAGE, true); play(3000);
    for (auto& b : beeps) CHECK(!b.hertz || b.softly);
    s.loudness(SILENT); beeps.clear(); s.play(FINISHED); play(3000);
    for (auto& b : beeps) CHECK(!b.hertz);
}

static Gate gate;
static Ui ui(gate);
static View view;
static uint32_t now = 100000;
static bool pass(uint32_t ms, Button::Event press = Button::NOTHING, int turned = 0) {
    bool stop = false;
    for (uint32_t i = 0; i < ms; i += 10) { now += 10; beep_time = now; ::sound.update(now); stop |= ui.update(now, i ? 0 : turned, i ? Button::NOTHING : press, 0); }
    return stop;
}
static Screen screen() { ui.fill(view); return view.screen; }
static int heard_since(size_t from) { int n = 0; for (size_t i = from; i < beeps.size(); i++) n += beeps[i].hertz > 0; return n; }

static void display() {
    ui.begin(now);
    pass(20); CHECK(screen() == AT_HOME);
    ui.progress({0, 5, 1, 3, -1, -1}); pass(20);
    CHECK(screen() == AT_WRITING && view.percent == 0 && view.page == 1 && view.pages == 3);
    ui.progress({50, -1, -1, -1, -1, -1}); pass(20); screen();
    CHECK(view.percent == 50 && view.minutes == 5 && view.pages == 3);          // what is left out stays

    ui.screen(1, -1); ui.message("Page 1 of 3"); pass(20);
    CHECK(screen() == AT_SWAP && !strcmp(view.message, "Page 1 of 3") && ui.keeps_motors(now));
    uint16_t clicks = ui.clicks();
    CHECK(!pass(20, Button::CLICK) && ui.clicks() == clicks + 1 && screen() == AT_SWAP && view.going_on);
    CHECK(pass(20, Button::LONG));                                              // stops also while nothing moves
    ui.screen(2, -1); pass(20); CHECK(screen() == AT_LOOK && ui.keeps_motors(now));
    ui.screen(3, 5); pass(20); CHECK(screen() == AT_COUNTDOWN && view.seconds == 5);
    pass(3000); screen(); CHECK(view.seconds < 5 && view.seconds > 0);          // counts on although nobody says the next second
    pass(9000); screen(); CHECK(view.seconds == 0);
    ui.screen(3, 4); pass(20); screen(); CHECK(view.seconds == 4);
    ui.screen(4, -1); pass(20); CHECK(screen() == AT_FINISHED && !ui.keeps_motors(now));
    pass(20, Button::CLICK); CHECK(screen() == AT_HOME);

    // The swap melody comes back by itself, softly, if the computer says nothing more
    pass(5000); size_t from = beeps.size();
    ui.screen(1, -1); pass(5000); CHECK(heard_since(from) > 0);
    from = beeps.size(); pass(40000); CHECK(heard_since(from) > 0);
    for (size_t i = from; i < beeps.size(); i++) CHECK(!beeps[i].hertz || beeps[i].softly);
    ui.screen(0, -1); pass(20); CHECK(screen() == AT_HOME && !ui.keeps_motors(now));

    gate.stop(); ui.stopped(); pass(20); CHECK(screen() == AT_STOPPED);
    gate.braked(); gate.told(); gate.open(); pass(20); CHECK(screen() == AT_HOME);

    // While it writes the menu lets nobody move anything
    fake.armed = true; fake.done = ""; ui.progress({10, 5, 1, 3, -1, -1});
    pass(20); pass(20, Button::CLICK); CHECK(screen() == AT_LIST);
    pass(20, Button::CLICK);
    for (int i = 0; i < 9; i++) { pass(20, Button::NOTHING, 1); pass(20, Button::CLICK); if (screen() == AT_INFO) pass(20, Button::CLICK); }
    CHECK(fake.done.empty());
    pass(61000); CHECK(screen() == AT_WRITING);                                 // a menu nobody turns goes away
    fake.armed = false;
}

static void notebook() {
    Scene s;
    uint8_t before = 0; bool seen[4] = {};
    for (uint32_t ms = 0; ms < Scene::LOOP_MS; ms += 40) {
        s.prepare(ms);
        CHECK(s.step() >= before);          // in the order a person does it
        before = s.step(); seen[before] = true;
    }
    CHECK(seen[0] && seen[1] && seen[2] && seen[3]);
    s.prepare(Scene::LOOP_MS + 5);
    CHECK(s.step() == Scene::STRAPS_OFF);   // and again from the beginning
}

int main() {
    lines(); latch(); knob(); held_motors(); sounds(); display(); notebook();
    printf("panel: %d checks, %d failed\n", checked, failed);
    return failed != 0;
}
