#include "sound.h"
#include <avr/pgmspace.h>

Sound sound;

enum : uint16_t { C5 = 523, D5 = 587, E5 = 659, F5 = 698, G5 = 784, A5 = 880, C6 = 1047, D6 = 1175, E6 = 1319, G6 = 1568, C7 = 2093 };

// One list, each melody ended by a note of no length. The order is that of the enum.
static const Note NOTES[] PROGMEM = {
    {0, 0},                                                                         // none
    {G5, 140}, {0, 20}, {C6, 140}, {0, 20}, {E6, 220}, {0, 90}, {C6, 140}, {0, 20}, {D6, 320}, {0, 0},      // swap: a question
    {E6, 90}, {0, 15}, {G6, 180}, {0, 0},                                           // seen
    {C7, 45}, {0, 0},                                                               // tick
    {C5, 110}, {0, 15}, {E5, 110}, {0, 15}, {G5, 110}, {0, 15}, {C6, 220}, {0, 40}, {G5, 110}, {0, 15}, {C6, 420}, {0, 0},  // finished
    {A5, 160}, {0, 40}, {F5, 160}, {0, 40}, {D5, 340}, {0, 0},                      // trouble
    {C5, 80}, {0, 15}, {G5, 80}, {0, 15}, {C6, 80}, {0, 15}, {E6, 180}, {0, 0},     // greeting
    {C7, 14}, {0, 0},                                                               // click
    {G6, 3}, {0, 0},                                                                // detent
    {G5, 120}, {0, 15}, {C5, 300}, {0, 0},                                          // stopped
    {C6, 80}, {0, 50}, {C6, 80}, {0, 0},                                            // homed
    {E5, 180}, {0, 0},                                                              // paused
    {G5, 80}, {0, 15}, {C6, 120}, {0, 0},                                           // goes on
};

static Note note_at(const Note* place) {
    Note n;
    n.hertz = pgm_read_word(&place->hertz);
    n.ms = pgm_read_word(&place->ms);
    return n;
}

void Sound::play(uint8_t melody, bool softly) {
    hush();
    if (melody == NO_MELODY || melody >= NUMBER_OF_MELODIES || _loudness == SILENT) return;
    const Note* place = NOTES;
    for (uint8_t skipped = 0; skipped < melody; place++) if (!note_at(place).ms) skipped++;
    _at = place;
    _softly = softly;
    _playing = _begin = true;
}

bool Sound::tone(uint16_t hertz, uint16_t ms) {
    if (_loudness == SILENT || !ms) return true;
    if (_at) hush();
    if (_count == WAITING) return false;
    _tones[(_first + _count++) % WAITING] = {hertz, ms};
    if (!_playing) { _softly = false; _playing = _begin = true; }
    return true;
}

void Sound::hush() {
    if (_playing) beeper_off();
    _at = nullptr;
    _count = 0;
    _playing = _begin = false;
}

bool Sound::next(Note& note) {
    if (_at) {
        note = note_at(_at++);
        return note.ms != 0;
    }
    if (!_count) return false;
    note = _tones[_first];
    _first = (_first + 1) % WAITING;
    _count--;
    return true;
}

void Sound::update(uint32_t now) {
    if (!_playing) return;
    if (_begin) { _begin = false; _until = now; }
    if ((int32_t)(now - _until) < 0) return;
    Note note;
    if (!next(note)) { hush(); return; }
    // A loop that came late shortens nothing by more than a pass: the next note is counted from when it begins.
    _until = now + note.ms;
    if (note.hertz) beeper_on(note.hertz, _softly || _loudness == SOFT); else beeper_off();
}
