// What the display may ask of the machine and tell it to do. main.cpp answers; the test has a stand-in.

#ifndef MACHINE_H
#define MACHINE_H

#include <stdint.h>

namespace machine {
    bool moving();                              // moves run or wait
    bool working();                             // moving, or a job of the computer or the card is on: nothing may be begun at the display
    bool armed();                               // the computer has said it is writing (M810): it does not go silent for long
    bool computer_heard();                      // in the last minute
    bool homed(char axis);                      // 'X', 'Y', 'Z', or 'A' for all of them
    bool motors_on();
    float place(char axis);                     // mm
    uint32_t moves_made();
    int free_ram();

    void home(char axis);                       // 'A' for all; returns when it is done
    bool jog(char axis, float mm);              // false: not homed, or the end of the way is reached
    void try_pen();
    void test_z_motor();                        // a millimetre without any limit; Z has to be homed again
    float speed();                              // percent
    void set_speed(float percent);

    enum Card : uint8_t { CARD_IDLE, CARD_RUNNING, CARD_PAUSED, CARD_DONE };
    Card card();
    void set_card(Card state);
    uint8_t card_percent();
    uint8_t list_card();                        // reads the card; how many programs are on it
    const char* card_file(uint8_t index);
    bool start_card(uint8_t index);
}

extern float pen_up_z, pen_down_z;              // the display's own test of the pen, and where a stop lifts to without an M810

#endif
