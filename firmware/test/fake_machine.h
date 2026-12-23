// The machine as the display sees it, for tests on a computer.
#pragma once
#include <vector>
#include <string>
#include "../src/ui/machine.h"
#include "../src/io/sound.h"

struct FakeMachine {
    bool moving = false, armed = false, heard = true, homed = true, motors = true;
    float at[3] = {234, 0, 2}, speed = 100;
    machine::Card card = machine::CARD_IDLE;
    uint8_t card_percent = 0;
    std::vector<std::string> files = {"LETTER.GCO", "NOTES1.G", "NOTES2.G", "SQUARE.G", "ALPHABET.G"};
    std::string done;                                   // what it was told to do, a word for each
} fake;

float pen_up_z = 3.0f, pen_down_z = 0.5f;

namespace machine {
    bool moving() { return fake.moving; }
    bool working() { return fake.moving || fake.armed || fake.card == CARD_RUNNING || fake.card == CARD_PAUSED; }
    bool armed() { return fake.armed; }
    bool computer_heard() { return fake.heard; }
    bool homed(char) { return fake.homed; }
    bool motors_on() { return fake.motors; }
    float place(char axis) { return fake.at[axis - 'X']; }
    uint32_t moves_made() { return 12840; }
    int free_ram() { return 1900; }
    void home(char axis) { fake.done += std::string("home") + axis + " "; fake.homed = true; }
    bool jog(char axis, float mm) { fake.at[axis - 'X'] += mm; fake.done += std::string("jog") + axis + " "; return true; }
    void try_pen() { fake.done += "pen "; }
    void test_z_motor() { fake.done += "zmotor "; }
    float speed() { return fake.speed; }
    void set_speed(float percent) { fake.speed = percent; }
    Card card() { return fake.card; }
    void set_card(Card state) { fake.card = state; }
    uint8_t card_percent() { return fake.card_percent; }
    uint8_t list_card() { return fake.files.size(); }
    const char* card_file(uint8_t index) { return fake.files[index].c_str(); }
    bool start_card(uint8_t) { fake.card = CARD_RUNNING; return true; }
}

// The beeper: what it was told, in order.
struct Beep { uint32_t at; uint16_t hertz; bool softly; };
std::vector<Beep> beeps;
uint32_t beep_time = 0;
void beeper_init() {}
uint16_t beep_width = 0;
void beeper_on(uint16_t hertz, uint16_t width) { beeps.push_back({beep_time, hertz, width <= 0x1400}); beep_width = width; }
void beeper_width(uint16_t width) { beep_width = width; }
void beeper_off() { beeps.push_back({beep_time, 0, false}); }
