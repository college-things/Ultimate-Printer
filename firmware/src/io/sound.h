// Melodies and tones that play while everything else goes on. The notes are changed from the main loop; the beeper itself
// is switched by timer 3, whose two interrupts are three instructions each (beeper.cpp).

#ifndef SOUND_H
#define SOUND_H

#include <stdint.h>

enum Melody : uint8_t {
    NO_MELODY, SWAP_PAGE, PAGE_SEEN, TICK, FINISHED, TROUBLE,           // M300 K<n>
    LAST_OF_HOST = TROUBLE, GREETING, CLICK, DETENT, STOPPED, HOMED, PAUSED, GOES_ON, NUMBER_OF_MELODIES
};

enum Loudness : uint8_t { LOUD, SOFT, SILENT };

struct Note { uint16_t hertz, ms; };                                    // 0 Hz is a rest

// How loud a wave is: the share of it, in 65536ths, for which the beeper is on. A half is loudest.
typedef uint16_t Width;

class Sound {
public:
    void play(uint8_t melody, bool softly = false);                     // instead of what is playing
    bool tone(uint16_t hertz, uint16_t ms);                             // after the tones that wait; false if too many do
    void hush();
    void update(uint32_t now);                                          // often, from the main loop
    bool playing() const { return _playing; }
    void loudness(Loudness l) { _loudness = l; if (l == SILENT) hush(); }
    Loudness loudness() const { return _loudness; }

private:
    static const uint8_t WAITING = 8;
    bool next(Note& note);
    const Note* _at = nullptr;                                          // in flash; a note of 0 ms ends a melody
    Note _tones[WAITING];
    uint8_t _first = 0, _count = 0;
    Width width(uint32_t now) const;
    Note _note = {0, 0};
    uint32_t _struck = 0;
    bool _playing = false, _softly = false, _begin = false, _rings = false;
    Loudness _loudness = LOUD;
    uint32_t _until = 0;
};

extern Sound sound;

// The hardware (beeper.cpp), or what a test puts in its place.
void beeper_init();
void beeper_on(uint16_t hertz, Width width);
void beeper_width(Width width);                                         // of the tone that sounds, without a break in it
void beeper_off();

#endif
