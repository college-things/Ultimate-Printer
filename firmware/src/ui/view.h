// The screens. A View holds all that a screen shows; draw_view paints it. Nothing in here asks the machine anything, so
// the screens can be painted and looked at on a computer.

#ifndef VIEW_H
#define VIEW_H

#include "canvas.h"
#include "ink.h"
#include "scene.h"

enum Screen : uint8_t { AT_HOME, AT_WRITING, AT_SWAP, AT_LOOK, AT_COUNTDOWN, AT_FINISHED, AT_STOPPED, AT_HOMING, AT_LIST, AT_ASK, AT_INFO };

// A menu: `row` fills in the name and the value of one line (17 and 9 characters).
struct List {
    const char* title;                          // in flash
    uint8_t count, chosen, first;
    bool changing;                              // the knob changes the chosen line's value
    void (*row)(uint8_t index, char* name, char* value);
};

struct View {
    static const uint8_t NO_PERCENT = 255;
    static const uint16_t NO_MINUTES = 0xffff;

    Screen screen;
    uint32_t ms;                                // since this screen came up
    // the job
    uint8_t percent, page, pages;               // page 0: not told
    uint16_t minutes;
    bool card, paused;                          // the job comes from the SD card; it is paused
    // the machine
    bool homed, motors_on, computer, going_on;  // going_on: the button has been pressed on this screen
    int16_t x, y, z;                            // tenths of a millimetre
    uint8_t seconds, of_seconds;                // the countdown
    uint8_t holding;                            // the button is being held: 0 to 100 on the way to a stop
    uint8_t pet;                                // which picture of the pet
    char axis;                                  // being homed
    const char* message;                        // of the computer, or empty
    const char* question;                       // in flash: two lines divided by a newline
    int16_t free_ram;
    uint32_t moves;
    const List* list;
    const Ink* ink;
    const Scene* scene;
};

// Paints a strip in parts, 0 and on; false after the last one. The writing screen has four, so that none keeps the main
// loop from the moves for long; the others, shown while nothing moves, are painted at once.
bool draw_view(Canvas& c, const View& v, uint8_t part);

#endif
