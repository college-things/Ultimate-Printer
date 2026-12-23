// Paints every screen on a computer, through the display's own code and U8g2, one strip of 16 rows after the other as on
// the board, and writes them as pictures: screens <folder>
#include <Arduino.h>
#include "fake_machine.h"
#include "../src/ui/ui.h"

static u8g2_t display;
static uint8_t nothing(u8x8_t*, uint8_t, uint8_t, void*) { return 1; }
static Gate gate;
static Ui ui(gate);
static View view;
static uint32_t now = 100000;
static std::string folder;

static void paint(const char* name) {
    ui.fill(view);
    Canvas canvas(&display);
    FILE* f = fopen((folder + "/" + name + ".pgm").c_str(), "wb");
    fprintf(f, "P5\n128 64\n255\n");
    for (uint8_t strip = 0; strip < 4; strip++) {
        u8g2_SetBufferCurrTileRow(&display, strip * 2);
        u8g2_ClearBuffer(&display);
        for (uint8_t part = 0; draw_view(canvas, view, part); part++) {}
        for (int i = 0; i < 16 * 128; i++) fputc(display.tile_buf_ptr[i / 8] >> (7 - i % 8) & 1 ? 255 : 0, f);
    }
    fclose(f);
}

static void pass(uint32_t ms, Button::Event press = Button::NOTHING, int turned = 0, int held = 0) {
    now += ms;
    if (ui.update(now, turned, press, held)) { gate.stop(); ui.stopped(); ui.update(now, 0, Button::NOTHING, 0); }
}
static void click() { pass(30, Button::CLICK); pass(10); }
static void turn(int by) { for (int i = 0; i < abs(by); i++) pass(30, Button::NOTHING, by > 0 ? 1 : -1); }

int main(int argc, char** argv) {
    folder = argc > 1 ? argv[1] : ".";
    u8g2_Setup_st7920_s_128x64_2(&display, U8G2_R0, nothing, nothing);
    u8g2_SetFontMode(&display, 1);
    ui.begin(now);

    fake.homed = false; fake.motors = false; fake.heard = false;
    pass(10); paint("01-home-not-homed");
    fake.homed = fake.motors = fake.heard = true;
    pass(10); paint("02-home-ready");
    for (int i = 0; i < 6; i++) { char name[32]; snprintf(name, sizeof name, "02-home-ready-%d", i); pass(i == 5 ? 1500 : 2300); paint(name); }
    ui.message("Moving to the corner"); pass(10); paint("03-home-message"); ui.message("");

    fake.armed = true;
    fake.at[2] = 0.5f;
    pass(10); paint("04-writing-untold");
    ui.progress({0, 38, 2, 4, -1, -1});
    srand(3);
    for (float y = 34; y < 126; y += 8)                         // rows of words
        for (float x = 48; x < 200;) {
            float w = 6 + rand() % 22;
            if (y > 115 && x > 120) break;
            for (float at = x; at < x + w; at += 0.8f) ui.ink(at, y - rand() % 3, at + 0.8f, y - rand() % 3, true);
            x += w + 6;
        }
    ui.progress({42, 22, 2, 4, -1, -1});
    pass(10); paint("05-writing");
    ui.progress({100, 0, 2, 4, -1, -1}); pass(10); paint("06-writing-end");
    ui.progress({7, 184, 12, 14, -1, -1}); pass(10); paint("07-writing-long");
    pass(10, Button::NOTHING, 0, 1300); paint("08-writing-held");
    pass(10, Button::LONG); pass(10); paint("09-stopped");
    gate.braked(); gate.told(); gate.open();
    fake.armed = false;

    ui.screen(1, -1); ui.message("Page 2 of 4");
    pass(0);
    for (int i = 0; i < 24; i++) { char name[32]; snprintf(name, sizeof name, "10-swap-%02d", i); pass(i ? 400 : 1); paint(name); }
    click(); paint("11-swap-clicked");
    ui.screen(2, -1); pass(1);
    for (int i = 0; i < 4; i++) { char name[32]; snprintf(name, sizeof name, "12-look-%d", i); pass(500); paint(name); }
    ui.screen(3, 5); pass(1); pass(250); paint("13-countdown-5");
    ui.screen(3, 12); pass(1); pass(650); paint("13-countdown-12");
    ui.screen(3, 1); pass(1); pass(500); paint("13-countdown-1");
    ui.progress({100, 0, 4, 4, -1, -1}); ui.screen(4, -1); pass(1);
    for (int i = 0; i < 4; i++) { char name[32]; snprintf(name, sizeof name, "14-finished-%d", i); pass(220); paint(name); }
    click();

    pass(1); click(); paint("20-menu");
    turn(3); click(); turn(2); paint("21-menu-speed"); click();
    turn(4); paint("22-menu-end");
    turn(-7); click(); paint("23-home-axes"); click(); paint("24-home-ask"); turn(1);
    turn(4); click(); turn(1); click(); turn(1); click(); turn(-5); paint("25-jog"); click(); turn(3); click();
    turn(1); click(); paint("26-pen-heights"); turn(3); click(); paint("27-z-motor-ask"); turn(1); turn(4); click();
    turn(3); click(); turn(2); paint("28-card"); turn(4); click(); turn(1); click(); paint("29-info"); click();
    fake.armed = true; turn(-6); click(); paint("30-refused"); fake.armed = false; turn(7); click();
    for (char axis : {'Z', 'X', 'Y'}) { ui.homing(axis); pass(1); paint(axis == 'Z' ? "31-homing-z" : axis == 'X' ? "32-homing-x" : "33-homing-y"); }
    ui.homing(0);
    fake.card = machine::CARD_RUNNING; fake.card_percent = 63; pass(1); paint("34-card-writing");
    fake.card = machine::CARD_PAUSED; pass(1); paint("35-card-paused");
    printf("painted; the machine was told: %s\n", fake.done.c_str());
}
