// Turns a leaf with three small servos: a rubber roller that comes down on the outer edge of the right-hand page and
// pushes the leaf towards the spine until it bulges, and an arm that goes under the bulge and carries the leaf over.
// Between turns the resting roller and the arm hold both pages down.
#pragma once
#include <functional>
#include <stdexcept>
#include <string>

struct Motors {
    virtual ~Motors() = default;
    virtual void press(float degrees) = 0;    // the lever with the roller
    virtual void roll(float speed) = 0;       // -1 to 1, a servo that turns without end; 0 lets it stand
    virtual void sweep(float degrees) = 0;    // the arm
    virtual void rest() = 0;                  // no signal: they stand still and do not hum
};

// Every number is found by trying on the real thing. `ready` stays false until a person has done so.
struct TurnSetup {
    bool ready = false;
    float up = 90, touch = 60, most = 45;     // the lever: clear of the paper, just touching, pressing as hard as it may
    float speed = 0.4;                        // the roller towards the spine; its sign says which way that is
    float rollS = 1.2;                        // how long it pushes
    float right = 5, under = 25, left = 175;  // the arm: lying outside the right page, under the bulge, on the left page
    float sweepS = 2.0;
};

class Turner {
public:
    using Nap = std::function<void(int)>;
    Turner(Motors& motors, Nap nap) : motors(motors), nap(nap) {}
    TurnSetup setup;

    // One leaf over. A later `attempt` presses harder from the start; it never goes past `most`.
    void turn(int attempt, const bool& stop) {
        if (!setup.ready) throw std::runtime_error("the page turner has not been set up");
        const float share = attempt <= 1 ? 0.35f : attempt == 2 ? 0.65f : 1.0f;
        const float hard = setup.touch + (setup.most - setup.touch) * share;
        try {
            glide(setup.up, setup.up, 0.1f, stop, [&](float d) { motors.press(d); });
            glide(setup.left, setup.right, setup.sweepS, stop, [&](float d) { motors.sweep(d); });
            glide(setup.up, setup.touch, 0.6f, stop, [&](float d) { motors.press(d); });
            // The press grows while the roller pushes: the top leaf goes as soon as it can, and the one below stays.
            motors.roll(setup.speed);
            glide(setup.touch, hard, setup.rollS, stop, [&](float d) { motors.press(d); });
            motors.roll(0);
            glide(setup.right, setup.under, 0.6f, stop, [&](float d) { motors.sweep(d); });
            glide(hard, setup.up, 0.4f, stop, [&](float d) { motors.press(d); });
            glide(setup.under, setup.left, setup.sweepS, stop, [&](float d) { motors.sweep(d); });
            glide(setup.up, setup.touch, 0.6f, stop, [&](float d) { motors.press(d); });
            motors.rest();
        } catch (...) {
            motors.roll(0);
            motors.press(setup.up);           // the paper is let go; the arm stays where it is, a leaf may lie on it
            nap(400);
            motors.rest();
            throw;
        }
    }

private:
    Motors& motors;
    Nap nap;
    void glide(float from, float to, float seconds, const bool& stop, const std::function<void(float)>& set) {
        const int steps = seconds * 50 < 1 ? 1 : (int)(seconds * 50);
        for (int i = 1; i <= steps; i++) {
            if (stop) throw std::runtime_error("the page turn was stopped");
            const float t = (float)i / steps, soft = t * t * (3 - 2 * t);
            set(from + (to - from) * soft);
            nap(20);
        }
    }
};
