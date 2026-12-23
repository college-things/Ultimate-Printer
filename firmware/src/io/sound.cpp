#include "sound.h"
#include <avr/pgmspace.h>

Sound sound;

enum : uint16_t { G5 = 784, B5b = 932, B5 = 988, D6 = 1175, E6b = 1245, E6 = 1319, G6 = 1568, A6 = 1760, B6 = 1976, D7 = 2349 };

// One list, each melody ended by a note of no length. The order is that of the enum. All of it is in G, so that whatever
// follows whatever sounds as if it belonged; only what went wrong is in the minor.
static const Note NOTES[] PROGMEM = {
    {0, 0},                                                                         // none
    {B5, 150}, {D6, 150}, {G6, 420}, {E6, 170}, {A6, 900}, {0, 0},                  // swap: left open, as a question is
    {G6, 110}, {D7, 480}, {0, 0},                                                   // seen
    {D6, 70}, {0, 0},                                                               // tick
    {G5, 130}, {D6, 130}, {G6, 130}, {B6, 380}, {A6, 190}, {G6, 1200}, {0, 0},      // finished: comes home
    {E6b, 240}, {D6, 240}, {B5b, 700}, {0, 0},                                      // trouble
    {G5, 120}, {D6, 120}, {A6, 120}, {B6, 800}, {0, 0},                             // greeting
    {G6, 18}, {0, 0},                                                               // click
    {D7, 3}, {0, 0},                                                                // detent
    {D6, 140}, {G5, 600}, {0, 0},                                                   // stopped
    {D6, 110}, {G6, 480}, {0, 0},                                                   // homed
    {B5, 420}, {0, 0},                                                              // paused
    {B5, 110}, {D6, 420}, {0, 0},                                                   // goes on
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
    _softly = softly || melody == TICK || melody == CLICK || melody == DETENT;
    _playing = _begin = _rings = true;
}

bool Sound::tone(uint16_t hertz, uint16_t ms) {
    if (_loudness == SILENT || !ms) return true;
    if (_at) hush();
    if (_count == WAITING) return false;
    _tones[(_first + _count++) % WAITING] = {hertz, ms};
    if (!_playing) { _softly = _rings = false; _playing = _begin = true; }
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

// A note of a melody is struck and rings out, like a small bell: it swells for 6 ms, so that it does not click, and then
// halves in width four times over its length. The tones of the computer stay as they are.
Width Sound::width(uint32_t now) const {
    uint16_t loudest = _rings ? 0x5000 : 0x8000;
    if (_loudness == SOFT) loudest >>= 2;
    if (_softly) loudest >>= 2;
    if (!_rings || _note.ms < 20) return loudest;
    uint32_t gone = now - _struck;
    if (gone < 6) return loudest / 8 * (gone + 2);
    uint16_t halves = gone >= _note.ms ? 4 << 8 : (gone << 10) / _note.ms;          // in 256ths
    return (loudest - ((uint32_t)loudest * (halves & 255) >> 9)) >> (halves >> 8);
}

void Sound::update(uint32_t now) {
    if (!_playing) return;
    if (_begin) { _begin = false; _until = now; }
    if ((int32_t)(now - _until) < 0) {
        if (_rings && _note.hertz) beeper_width(width(now));
        return;
    }
    Note note;
    if (!next(note)) { hush(); return; }
    // A loop that came late shortens nothing by more than a pass: the next note is counted from when it begins.
    _until = now + note.ms;
    _note = note;
    _struck = now;
    if (note.hertz) beeper_on(note.hertz, width(now)); else beeper_off();
}
