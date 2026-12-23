// Look-ahead motion: a queue of straight moves, joined at speed, stepped from a timer.
//
// The maths here has no Arduino in it, so the same file is compiled on a computer and checked there against
// thousands of handwritten strokes (firmware/test/run.sh).

#ifndef PLANNER_H
#define PLANNER_H

#include <stdint.h>

#define PLANNER_BLOCKS 16           // must be a power of two
#define TIMER_HZ 2000000UL          // Timer1 at 16 MHz / 8

struct Block {
    uint32_t steps[3];
    uint32_t events;                // steps of the busiest axis
    uint8_t dir_bits;               // bit set: that axis counts down
    bool lifts;
    float unit[3];
    float mm;
    float steps_per_mm;             // events per mm of path
    float accel;                    // mm/s^2 along the path
    float nominal, entry, exit, max_entry;  // mm/s
    // What the interrupt reads
    uint32_t nominal_rate, initial_rate, final_rate;  // steps/s of the busiest axis
    uint32_t brake_after;           // events done when braking starts
    uint16_t accel_per_tick;        // rate gained per timer tick, times 8192
};

struct PlannerLimits {
    float steps_per_mm[3];
    float max_velocity[3];          // mm/s
    float max_accel[3];             // mm/s^2
    float junction_deviation;       // mm
};

class Planner {
public:
    void init(const PlannerLimits& limits);
    // Queues a move to a machine position in mm. False when the queue is full; a move of no steps is accepted and does nothing.
    bool line_to(const float target[3], float feed_mm_s);
    bool full() const { return next(_head) == _tail; }
    bool idle() const { return _head == _tail && !_current; }
    uint8_t queued() const { return (_head - _tail) & (PLANNER_BLOCKS - 1); }
    // Brakes along the path as fast as the limits allow and forgets the rest. The position stays exact.
    void stop() { _stopping = true; }
    bool stopped();                 // true once it has; new moves are accepted again from then on
    void set_position(const long steps[3]);
    void get_position(long steps[3]) const;
    void set_accel(float xy) { _limits.max_accel[0] = _limits.max_accel[1] = xy; }
    void set_z(float velocity, float accel) { _limits.max_velocity[2] = velocity; _limits.max_accel[2] = accel; }
    float accel() const { return _limits.max_accel[0]; }

    // Interrupt side. Returns timer ticks until the next call; step_bits gets the axes to pulse now.
    uint16_t tick(uint8_t& step_bits, uint8_t& dir_bits);
    // Moves start only when a few are queued or this has been called for a while, so the first ones can be joined.
    void release() { _released = true; }

private:
    static uint8_t next(uint8_t i) { return (i + 1) & (PLANNER_BLOCKS - 1); }
    static uint8_t prev(uint8_t i) { return (i - 1) & (PLANNER_BLOCKS - 1); }
    void replan();
    void shape(uint8_t index, float entry, float exit);
    float junction_speed(const Block& a, const Block& b) const;

    PlannerLimits _limits;
    Block _blocks[PLANNER_BLOCKS];
    volatile uint8_t _head = 0, _tail = 0;
    long _planned[3] = {0, 0, 0};   // steps at the end of the queue
    volatile long _position[3] = {0, 0, 0};

    // Interrupt state
    Block* volatile _current = nullptr;
    volatile bool _stopping = false, _released = false;
    uint32_t _done = 0, _rate = 0, _since = 0;
    uint16_t _interval = 2000;
    int32_t _error[3] = {0, 0, 0};
    float _speed_out = 0;           // exit speed the last block was started with
};

extern Planner planner;
void planner_start_timer();         // board only

#endif
