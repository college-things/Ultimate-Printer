// The beeper on timer 3. Taken elsewhere: timer 0 (millis), timer 1 (the planner's steps). Pin 37 has no timer output of
// its own, so two interrupts switch it: up at the start of each wave, down after half of it, or after a sixteenth, which
// is softer. They touch no register and no flag, so they need no saving: about 0.8 us each, the most a step can be
// delayed by them.

#include "sound.h"
#include <Arduino.h>
#include "../config.h"
#include <util/atomic.h>

static_assert(BEEPER_PIN == 37, "the interrupts below switch PC0");

ISR(TIMER3_COMPA_vect, ISR_NAKED) { asm volatile("sbi %0, 0 \n reti" :: "I"(_SFR_IO_ADDR(PORTC))); }
ISR(TIMER3_COMPB_vect, ISR_NAKED) { asm volatile("cbi %0, 0 \n reti" :: "I"(_SFR_IO_ADDR(PORTC))); }

void beeper_init() {
    pinMode(BEEPER_PIN, OUTPUT);
    digitalWrite(BEEPER_PIN, LOW);
    TIMSK3 = 0;
    TCCR3A = 0;
    TCCR3B = 0;
}

void beeper_on(uint16_t hertz, bool softly) {
    hertz = constrain(hertz, 40, 10000);
    uint16_t top = F_CPU / 8 / hertz;                   // counts of 0.5 us in one wave
    ATOMIC_BLOCK(ATOMIC_RESTORESTATE) {
        TCCR3B = _BV(WGM32) | _BV(CS31);                // counts to OCR3A at 2 MHz
        OCR3A = top - 1;
        OCR3B = softly ? top >> 4 : top >> 1;
        TCNT3 = 0;
        TIFR3 = _BV(OCF3A) | _BV(OCF3B);
        TIMSK3 = _BV(OCIE3A) | _BV(OCIE3B);
    }
}

void beeper_off() {
    TIMSK3 = 0;
    TCCR3B = 0;
    digitalWrite(BEEPER_PIN, LOW);
}
