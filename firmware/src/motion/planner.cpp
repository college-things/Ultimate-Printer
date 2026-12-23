#include "planner.h"
#include <math.h>

#ifdef ARDUINO
#include <Arduino.h>
#include "../config.h"
#include <util/atomic.h>
#define LOCKED ATOMIC_BLOCK(ATOMIC_RESTORESTATE)
#else
#define LOCKED
#endif

Planner planner;

static const uint32_t SPEED_UPDATE_TICKS = 2000;    // 1 ms
static const float NO_SPEED = 0.0f;

void Planner::init(const PlannerLimits& limits) { _limits = limits; }

void Planner::set_position(const long steps[3]) {
    LOCKED { for (uint8_t i = 0; i < 3; i++) { _position[i] = steps[i]; _planned[i] = steps[i]; } }
}

void Planner::get_position(long steps[3]) const {
    LOCKED { for (uint8_t i = 0; i < 3; i++) steps[i] = _position[i]; }
}

// Speed two moves can meet at: the corner is rounded in thought by an arc that strays junction_deviation from it,
// and the speed is what that arc allows at this acceleration. The real path still goes through the corner.
float Planner::junction_speed(const Block& a, const Block& b) const {
    if (a.lifts || b.lifts) return NO_SPEED;        // the pen lands and lifts standing still
    float limit = a.nominal < b.nominal ? a.nominal : b.nominal;
    float cosine = -(a.unit[0] * b.unit[0] + a.unit[1] * b.unit[1] + a.unit[2] * b.unit[2]);
    if (cosine > 0.9999f) return NO_SPEED;          // straight back
    if (cosine < -0.9999f) return limit;            // straight on
    float half_sine = sqrtf(0.5f * (1.0f - cosine));
    float accel = a.accel < b.accel ? a.accel : b.accel;
    float corner = sqrtf(accel * _limits.junction_deviation * half_sine / (1.0f - half_sine));
    // A curve cut into short pieces turns a little at each: the piece's length and the turn give the real radius.
    if (cosine < -0.5f) {
        float shorter = a.mm < b.mm ? a.mm : b.mm;
        float turn = 2.0f * sqrtf(0.5f * (1.0f + cosine));  // about the angle, for small ones
        float curve = sqrtf(accel * shorter / turn);
        if (curve < corner) corner = curve;
    }
    return corner < limit ? corner : limit;
}

bool Planner::line_to(const float target[3], float feed) {
    if (full()) return false;
    Block& b = _blocks[_head];
    long goal[3];
    float delta[3], square = 0;
    b.events = 0;
    b.dir_bits = 0;
    for (uint8_t i = 0; i < 3; i++) {
        goal[i] = lroundf(target[i] * _limits.steps_per_mm[i]);
        long d = goal[i] - _planned[i];
        if (d < 0) b.dir_bits |= 1 << i;
        b.steps[i] = d < 0 ? -d : d;
        if (b.steps[i] > b.events) b.events = b.steps[i];
        delta[i] = d / _limits.steps_per_mm[i];
        square += delta[i] * delta[i];
    }
    if (b.events == 0) return true;
    b.mm = sqrtf(square);
    b.steps_per_mm = b.events / b.mm;
    b.nominal = feed > 0.1f ? feed : 0.1f;
    b.accel = 1e6f;
    for (uint8_t i = 0; i < 3; i++) {
        b.unit[i] = delta[i] / b.mm;
        float share = fabsf(b.unit[i]);
        if (share < 1e-6f) continue;
        if (b.nominal * share > _limits.max_velocity[i]) b.nominal = _limits.max_velocity[i] / share;
        if (b.accel * share > _limits.max_accel[i]) b.accel = _limits.max_accel[i] / share;
    }
    b.lifts = fabsf(b.unit[2]) > 0.5f;              // a gentle slope along a curled page is not a lift
    b.nominal_rate = (uint32_t)(b.nominal * b.steps_per_mm) + 1;
    b.accel_per_tick = (uint16_t)(b.accel * b.steps_per_mm * (8192.0f / TIMER_HZ)) + 1;

    // With nothing waiting, the block before is already moving (or done) and was started to end at rest.
    b.max_entry = _head != _tail ? junction_speed(_blocks[prev(_head)], b) : NO_SPEED;
    b.entry = b.exit = 0;
    shape(_head, 0, 0);
    for (uint8_t i = 0; i < 3; i++) _planned[i] = goal[i];
    LOCKED { _head = next(_head); }
    replan();
    return true;
}

// Sets how a block speeds up and brakes. Skipped if the interrupt has already taken the block.
void Planner::shape(uint8_t index, float entry, float exit) {
    Block& b = _blocks[index];
    float reach = (b.nominal * b.nominal - exit * exit) / (2 * b.accel);
    float meet = (2 * b.accel * b.mm + entry * entry - exit * exit) / (4 * b.accel);    // braking distance if it never cruises
    float brake = reach < meet ? reach : meet;
    if (brake < 0) brake = 0;
    if (brake > b.mm) brake = b.mm;
    uint32_t brake_steps = (uint32_t)(brake * b.steps_per_mm + 0.5f);
    if (brake_steps > b.events) brake_steps = b.events;
    // From rest the first step is taken at the rate the acceleration would have reached half a step in.
    uint32_t least = (uint32_t)sqrtf(0.5f * b.accel * b.steps_per_mm) + 1;
    uint32_t initial = (uint32_t)(entry * b.steps_per_mm), final = (uint32_t)(exit * b.steps_per_mm);
    if (least > b.nominal_rate) least = b.nominal_rate;
    if (initial < least) initial = least;
    if (final < least) final = least;
    LOCKED {
        if (&b != _current) {
            b.entry = entry;
            b.exit = exit;
            b.initial_rate = initial;
            b.final_rate = final;
            b.brake_after = b.events - brake_steps;
        }
    }
}

// Back from the newest block (which must be able to stop) and forward again, then writes only what changed.
// Written newest first: if the interrupt takes a block in the middle of this, it leaves slower than planned, never faster.
void Planner::replan() {
    uint8_t tail, head = _head;
    LOCKED { tail = _tail; }
    uint8_t count = (head - tail) & (PLANNER_BLOCKS - 1);
    if (count < 2) return;
    float entry[PLANNER_BLOCKS + 1];
    entry[count] = 0;
    for (uint8_t n = count; n-- > 1;) {
        Block& b = _blocks[(tail + n) & (PLANNER_BLOCKS - 1)];
        float reach = sqrtf(entry[n + 1] * entry[n + 1] + 2 * b.accel * b.mm);
        entry[n] = reach < b.max_entry ? reach : b.max_entry;
    }
    entry[0] = _blocks[tail].entry;
    for (uint8_t n = 0; n + 1 < count; n++) {
        Block& b = _blocks[(tail + n) & (PLANNER_BLOCKS - 1)];
        float reach = sqrtf(entry[n] * entry[n] + 2 * b.accel * b.mm);
        if (entry[n + 1] > reach) entry[n + 1] = reach;
    }
    for (uint8_t n = count; n-- > 0;) {
        uint8_t index = (tail + n) & (PLANNER_BLOCKS - 1);
        Block& b = _blocks[index];
        if (b.entry != entry[n] || b.exit != entry[n + 1]) shape(index, entry[n], entry[n + 1]);
    }
}

bool Planner::stopped() {
    if (!idle()) return false;
    LOCKED { for (uint8_t i = 0; i < 3; i++) _planned[i] = _position[i]; }
    _stopping = false;
    return true;
}

uint16_t Planner::tick(uint8_t& step_bits, uint8_t& dir_bits) {
    step_bits = 0;
    Block* b = _current;
    if (!b) {
        // A stop that comes at speed goes on braking through the short pieces that follow; at a corner, a lift, or once it
        // is slow, the rest is forgotten.
        if (_stopping && (_head == _tail || _speed_out < 3.0f || _blocks[_tail].entry <= 0)) { _tail = _head; _speed_out = 0; return 2000; }
        if (_head == _tail) { _released = false; _speed_out = 0; return 2000; }
        if (!_released && queued() < 6) return 2000;
        _released = true;
        b = _current = &_blocks[_tail];
        _tail = next(_tail);
        _rate = b->initial_rate;
        if (_speed_out < b->entry) {        // the block before was started before this one's entry was raised
            uint32_t slower = (uint32_t)(_speed_out * b->steps_per_mm);
            _rate = slower > 300 ? slower : (300 < _rate ? 300 : _rate);
        }
        _speed_out = b->exit;
        _done = 0;
        _since = 0;
        for (uint8_t i = 0; i < 3; i++) _error[i] = -(int32_t)(b->events >> 1);
        _interval = _rate > 31 ? (uint16_t)(TIMER_HZ / _rate) : 64000;
        dir_bits = b->dir_bits;
        return _interval;                   // the directions settle for one step's time before the first pulse
    }
    dir_bits = b->dir_bits;
    for (uint8_t i = 0; i < 3; i++) {
        _error[i] += b->steps[i];
        if (_error[i] > 0) {
            _error[i] -= b->events;
            step_bits |= 1 << i;
            if (b->dir_bits & (1 << i)) _position[i]--; else _position[i]++;
        }
    }
    _done++;
    _since += _interval;
    if (_done >= b->events) {
        if (_stopping) _speed_out = _rate / b->steps_per_mm;
        _current = nullptr;
        return _interval;
    }

    if (_since >= SPEED_UPDATE_TICKS) {
        uint32_t change = ((uint32_t)b->accel_per_tick * _since) >> 13;
        if (_stopping || _done >= b->brake_after) {
            uint32_t floor = _stopping ? 300 : b->final_rate;
            if (_stopping && _rate <= floor + change) { _current = nullptr; _speed_out = 0; return _interval; }
            _rate = _rate > floor + change ? _rate - change : (_rate < floor ? _rate : floor);
        } else if (_rate < b->nominal_rate) {
            _rate += change;
            if (_rate > b->nominal_rate) _rate = b->nominal_rate;
        }
        _since = 0;
        _interval = _rate > 31 ? (uint16_t)(TIMER_HZ / _rate) : 64000;
    }
    return _interval;
}

#ifdef ARDUINO
// X step and direction are PF0 and PF1, Y PF6 and PF7, Z PL3 and PL1 (config.h pins 54, 55, 60, 61, 46, 48).
static_assert(X_STEP_PIN == 54 && X_DIR_PIN == 55 && Y_STEP_PIN == 60 && Y_DIR_PIN == 61 && Z_STEP_PIN == 46 && Z_DIR_PIN == 48,
              "the step interrupt writes these pins directly");

ISR(TIMER1_COMPA_vect) {
    uint8_t steps, down = 0;
    uint16_t wait = planner.tick(steps, down);
    if (!steps && planner.idle()) { OCR1A = wait; return; }
    // Same senses as the AccelStepper setup: an inverted axis drives its pin low to count up.
    bool x = (down & 1) ? INVERT_X_DIR : !INVERT_X_DIR, y = (down & 2) ? INVERT_Y_DIR : !INVERT_Y_DIR, z = (down & 4) ? INVERT_Z_DIR : !INVERT_Z_DIR;
    if (x) PORTF |= _BV(1); else PORTF &= ~_BV(1);
    if (y) PORTF |= _BV(7); else PORTF &= ~_BV(7);
    if (z) PORTL |= _BV(1); else PORTL &= ~_BV(1);
    if (steps) {
        if (steps & 1) PORTF |= _BV(0);
        if (steps & 2) PORTF |= _BV(6);
        if (steps & 4) PORTL |= _BV(3);
        __builtin_avr_delay_cycles(30);     // DRV8825 wants 1.9 us. delayMicroseconds(2) came out at 1.25 with this compiler
        PORTF &= ~(_BV(0) | _BV(6));
        PORTL &= ~_BV(3);
    }
    OCR1A = wait;
    if (TCNT1 >= wait) TCNT1 = wait - 1;    // late already: step again at once, not after the counter wraps
}

void planner_start_timer() {
    LOCKED {
        TCCR1A = 0;
        TCCR1B = _BV(WGM12) | _BV(CS11);    // count to OCR1A at 2 MHz
        TCNT1 = 0;
        OCR1A = 2000;
        TIMSK1 |= _BV(OCIE1A);
    }
}
#endif
