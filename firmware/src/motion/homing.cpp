// SimplePlotter_Firmware/src/motion/homing.cpp

#include "homing.h"
#include <avr/wdt.h> // For watchdog timer reset during long operations
#include "../globals.h" // current_position_mm

Homing homing; // Global instance definition

Homing::Homing() : _is_homed_x(false), _is_homed_y(false), _is_homed_z(false) {
    // Constructor
}

int Homing::_getHomeDir(char axis) {
    if (axis == 'X') return HOME_DIR_X;
    if (axis == 'Y') return HOME_DIR_Y;
    return HOME_DIR_Z;
}

float Homing::_getMaxPos(char axis) {
    if (axis == 'X') return X_MAX_POS;
    if (axis == 'Y') return Y_MAX_POS;
    return Z_MAX_POS;
}

// Perform homing sequence for specified axis
bool Homing::homeAxis(char axis) {
    if (axis != 'X' && axis != 'Y' && axis != 'Z') {
        serialHandler.sendError(ERR_INVALID_SYNTAX, F("Invalid axis for homing"));
        return false;
    }

    showHoming(axis);

    // DIAGNOSTIC: Check initial endstop state
    bool initial_endstop_state = endstops.isTriggered(axis);
    serialHandler.sendInfo((String(F("Homing ")) + String(axis) + F(": Initial endstop=") + String(initial_endstop_state ? "TRIGGERED" : "open")).c_str());

    // DIAGNOSTIC: Check initial position
    long initial_pos = 0;
    if (axis == 'X') initial_pos = stepperControl.getCurrentXSteps();
    else if (axis == 'Y') initial_pos = stepperControl.getCurrentYSteps();
    else if (axis == 'Z') initial_pos = stepperControl.getCurrentZSteps();
    serialHandler.sendInfo((String(F("Homing ")) + String(axis) + F(": Initial position=") + String(initial_pos) + " steps").c_str());

    // Determine max travel for the axis (used for stall detection)
    // Use 2x MAX_POS to ensure we can reach the endstop from any starting position,
    // even if the carriage starts beyond the soft limit boundary.
    long max_travel_steps_for_stall = 0;
    if (axis == 'X') {
        max_travel_steps_for_stall = kinematics.mmToStepsX(X_MAX_POS * 2.0f);
    } else if (axis == 'Y') {
        max_travel_steps_for_stall = kinematics.mmToStepsY(Y_MAX_POS * 2.0f);
    } else if (axis == 'Z') {
        max_travel_steps_for_stall = kinematics.mmToStepsZ(Z_MAX_POS * 2.0f);
    }
    serialHandler.sendInfo((String(F("Homing ")) + String(axis) + F(": Max travel=") + String(max_travel_steps_for_stall) + " steps").c_str());

    // Cap feedrates for Z axis — Z uses leadscrew with high steps/mm.
    // MAX_VELOCITY_Z caps the physical speed to avoid stalling.
    float fast_rate = HOMING_FEEDRATE_FAST;
    float slow_rate = HOMING_FEEDRATE_SLOW;
    if (axis == 'Z') {
        fast_rate = min(fast_rate, (float)MAX_VELOCITY_Z);
        slow_rate = min(slow_rate, (float)MAX_VELOCITY_Z);
    }

    // Call the internal sequence
    bool success = _singleAxisHomingSequence(axis, max_travel_steps_for_stall, fast_rate, slow_rate);

    if (success) {
        // Update homed status
        if (axis == 'X') _is_homed_x = true;
        else if (axis == 'Y') _is_homed_y = true;
        else if (axis == 'Z') _is_homed_z = true;

        // Set position based on homing direction:
        // If homing to max (HOME_DIR=1), position = MAX_POS
        // If homing to min (HOME_DIR=-1), position = 0
        long current_x = stepperControl.getCurrentXSteps();
        long current_y = stepperControl.getCurrentYSteps();
        long current_z = stepperControl.getCurrentZSteps();

        // What the count was where the switch closed: how far off, against the last homing, tells whether steps were lost.
        long found = axis == 'X' ? current_x : axis == 'Y' ? current_y : current_z;
        serialHandler.sendInfo((String(F("Homing ")) + String(axis) + F(": Switch at=") + String(found) + " steps").c_str());

        if (axis == 'X') {
            long home_pos = (HOME_DIR_X == 1) ? kinematics.mmToStepsX(X_MAX_POS) : 0;
            stepperControl.setCurrentPosition(home_pos, current_y, current_z);
            current_position_mm.x = (HOME_DIR_X == 1) ? X_MAX_POS : 0.0f;
        } else if (axis == 'Y') {
            long home_pos = (HOME_DIR_Y == 1) ? kinematics.mmToStepsY(Y_MAX_POS) : 0;
            stepperControl.setCurrentPosition(current_x, home_pos, current_z);
            current_position_mm.y = (HOME_DIR_Y == 1) ? Y_MAX_POS : 0.0f;
        } else if (axis == 'Z') {
            stepperControl.setCurrentPosition(current_x, current_y, 0);
            // Move Z to configured home position (above sensor) for pen clearance
            long z_home_steps = kinematics.mmToStepsZ(Z_HOME_POSITION);
            stepperControl.setAxisMaxSpeed('Z', MAX_VELOCITY_Z * Z_STEPS_PER_MM);
            stepperControl.setAxisAcceleration('Z', MAX_ACCEL_Z * Z_STEPS_PER_MM);
            stepperControl.moveAxisTo('Z', z_home_steps);
            stepperControl.enableSteppers();
            while (stepperControl.isAxisRunning('Z')) {
                wdt_reset();
                stepperControl.runAxis('Z');
                yield();
            }
            current_position_mm.z = Z_HOME_POSITION;
            serialHandler.sendInfo(F("Z moved to home position"));
        }

        return true;
    } else {
        serialHandler.sendError(ERR_HOMING_FAILED, F("Homing failed for axis"));
        // Where this axis stands is not known any more, whatever was known before
        if (axis == 'X') _is_homed_x = false;
        else if (axis == 'Y') _is_homed_y = false;
        else _is_homed_z = false;
        // Reset software position to 0 for the failed axis so the next homing attempt
        // moves the full max_travel distance and can reach the endstop from any position.
        long current_x = stepperControl.getCurrentXSteps();
        long current_y = stepperControl.getCurrentYSteps();
        long current_z = stepperControl.getCurrentZSteps();
        if (axis == 'X') stepperControl.setCurrentPosition(0, current_y, current_z);
        else if (axis == 'Y') stepperControl.setCurrentPosition(current_x, 0, current_z);
        else if (axis == 'Z') stepperControl.setCurrentPosition(current_x, current_y, 0);
        return false;
    }
}

// Perform homing sequence for all axes (Z, then X, then Y)
// Attempts all axes even if one fails, reports per-axis results.
bool Homing::homeAllAxes() {
    bool z_ok = false, x_ok = false, y_ok = false;

    // Print endstop states before homing for diagnostics
    serialHandler.sendInfo(F("Pre-homing endstop check:"));
    serialHandler.sendEndstopStatus(
        endstops.isTriggered('X'),
        endstops.isTriggered('Y'),
        endstops.isTriggered('Z'));

    // Home Z first (pen lift for safety)
    serialHandler.sendInfo(F("Homing Z axis..."));
    z_ok = homeAxis('Z');
    _is_homed_z = z_ok;

    if (z_ok) {
        // Z already moved to Z_HOME_POSITION in homeAxis('Z')
        // No additional Z move needed here
    }

    // Home X (attempt even if Z failed, but not after a stop)
    serialHandler.sendInfo(F("Homing X axis..."));
    x_ok = !broken_off && homeAxis('X');
    _is_homed_x = x_ok;

    // Home Y (attempt even if X failed)
    serialHandler.sendInfo(F("Homing Y axis..."));
    y_ok = !broken_off && homeAxis('Y');
    _is_homed_y = y_ok;

    // Report per-axis results
    char result_buf[64];
    snprintf(result_buf, sizeof(result_buf), "Homing result: X=%s Y=%s Z=%s",
             x_ok ? "OK" : "FAIL", y_ok ? "OK" : "FAIL", z_ok ? "OK" : "FAIL");
    serialHandler.sendInfo(result_buf);

    if (x_ok && y_ok && z_ok) {
        // The pen stays where the switches are: X at its right end, Y at the front; homeAxis has recorded that.
        // Moving to 0,0 here while G28 recorded X as 234 made the next move run the carriage into the frame.
        serialHandler.sendInfo(F("All axes homed."));
        return true;
    } else {
        serialHandler.sendError(ERR_HOMING_FAILED, result_buf);
        return false;
    }
}

// Internal helper for homing a single axis (Phase 1-4)
bool Homing::_singleAxisHomingSequence(char axis, long max_travel_steps, float fast_feedrate_mm_s, float slow_feedrate_mm_s) {
    stepperControl.enableSteppers(); // Enable steppers for homing

    int home_dir = _getHomeDir(axis);
    int backoff_dir = -home_dir;

    // Pre-check: if endstop is already triggered, back off to clear it first
    if (endstops.getRawState(axis)) {
        serialHandler.sendInfo(F("Endstop pre-triggered, clearing..."));
        if (!_moveAwayFromEndstop(axis, HOMING_BACKOFF_MM * 2, fast_feedrate_mm_s, backoff_dir)) {
            stepperControl.disableSteppers();
            return false;
        }
        delay(200); // Mechanical settle
        if (endstops.getRawState(axis)) {
            serialHandler.sendError(ERR_HOMING_FAILED, F("Cannot clear pre-triggered endstop"));
            stepperControl.disableSteppers();
            return false;
        }
    }

    // Phase 1: Fast approach towards endstop
    serialHandler.sendInfo(F("Homing Phase 1: Fast approach..."));
    if (!_moveUntilTriggered(axis, fast_feedrate_mm_s, max_travel_steps, HOMING_TIMEOUT_S * 1000UL, home_dir)) {
        stepperControl.disableSteppers();
        return false;
    }
    delay(200); // Mechanical settle after endstop contact

    // Phase 2: Backoff from endstop (no endstop validation — Marlin approach)
    serialHandler.sendInfo(F("Homing Phase 2: Backoff..."));
    if (!_moveAwayFromEndstop(axis, HOMING_BACKOFF_MM, fast_feedrate_mm_s, backoff_dir)) {
        stepperControl.disableSteppers();
        return false;
    }
    delay(200); // Mechanical settle before slow approach

    // Phase 3: Slow approach towards endstop (precision positioning)
    serialHandler.sendInfo(F("Homing Phase 3: Slow approach..."));
    // The maximum distance for the slow approach needs generous margin to account for any overshoot
    long slow_approach_max_steps = 0;
    if (axis == 'X') slow_approach_max_steps = kinematics.mmToStepsX(HOMING_BACKOFF_MM * 4);
    else if (axis == 'Y') slow_approach_max_steps = kinematics.mmToStepsY(HOMING_BACKOFF_MM * 4);
    else if (axis == 'Z') slow_approach_max_steps = kinematics.mmToStepsZ(HOMING_BACKOFF_MM * 4);
    if (!_moveUntilTriggered(axis, slow_feedrate_mm_s, slow_approach_max_steps, HOMING_TIMEOUT_S * 1000UL, home_dir)) {
        stepperControl.disableSteppers();
        return false;
    }

    // Phase 3.5: Endstop bump — move 1mm further INTO endstop for firm mechanical contact.
    // This prevents the Y mechanical switch from unclicking due to spring-back.
    // Motor stalls harmlessly against the endstop for the excess distance.
    {
        long bump_steps = 0;
        if (axis == 'X') bump_steps = kinematics.mmToStepsX(1.0);
        else if (axis == 'Y') bump_steps = kinematics.mmToStepsY(1.0);
        else if (axis == 'Z') bump_steps = kinematics.mmToStepsZ(1.0);

        float bump_speed = slow_feedrate_mm_s;
        float steps_per_mm = X_STEPS_PER_MM;
        float accel_base = MAX_ACCEL_X;
        if (axis == 'Y') { steps_per_mm = Y_STEPS_PER_MM; accel_base = MAX_ACCEL_Y; }
        else if (axis == 'Z') { steps_per_mm = Z_STEPS_PER_MM; accel_base = MAX_ACCEL_Z; }

        stepperControl.setAxisMaxSpeed(axis, bump_speed * steps_per_mm);
        stepperControl.setAxisAcceleration(axis, accel_base * steps_per_mm * HOMING_ACCEL_FACTOR);
        stepperControl.moveAxisBy(axis, home_dir * bump_steps);

        unsigned long bump_start = millis();
        while (stepperControl.isAxisRunning(axis)) {
            wdt_reset();
            stepperControl.runAxis(axis);
            if (millis() - bump_start > 3000UL) break; // 3s safety timeout
            yield();
        }
        stepperControl.stopAxisImmediate(axis);
        delay(100); // Settle
    }

    // Phase 4: Set zero position (handled by calling function homeAxis)
    // The motors stay on: let go and grabbed again they settled up to a quarter of a millimetre away.
    return true;
}

// Helper to move towards endstop until triggered or timeout
// direction: -1 to move in negative step direction, 1 to move in positive step direction
bool Homing::_moveUntilTriggered(char axis, float speed_mm_s, long max_distance_steps, unsigned long timeout_ms, int direction) {
    float speed_steps_per_s = speed_mm_s; // Will be multiplied by steps_per_mm below
    long current_axis_pos_at_start = 0; // Position when starting this move

    // Set appropriate speed and reduced acceleration for homing (smoother motion)
    if (axis == 'X') {
        speed_steps_per_s *= X_STEPS_PER_MM;
        stepperControl.setAxisMaxSpeed('X', speed_steps_per_s);
        stepperControl.setAxisAcceleration('X', MAX_ACCEL_X * X_STEPS_PER_MM * HOMING_ACCEL_FACTOR);
        current_axis_pos_at_start = stepperControl.getCurrentXSteps();
        stepperControl.moveAxisBy('X', direction * max_distance_steps);
    } else if (axis == 'Y') {
        speed_steps_per_s *= Y_STEPS_PER_MM;
        stepperControl.setAxisMaxSpeed('Y', speed_steps_per_s);
        stepperControl.setAxisAcceleration('Y', MAX_ACCEL_Y * Y_STEPS_PER_MM * HOMING_ACCEL_FACTOR);
        current_axis_pos_at_start = stepperControl.getCurrentYSteps();
        stepperControl.moveAxisBy('Y', direction * max_distance_steps);
    } else if (axis == 'Z') {
        speed_steps_per_s *= Z_STEPS_PER_MM;
        stepperControl.setAxisMaxSpeed('Z', speed_steps_per_s);
        stepperControl.setAxisAcceleration('Z', MAX_ACCEL_Z * Z_STEPS_PER_MM * HOMING_ACCEL_FACTOR);
        current_axis_pos_at_start = stepperControl.getCurrentZSteps();
        stepperControl.moveAxisBy('Z', direction * max_distance_steps);
    }

    serialHandler.sendInfo((String(F("Moving ")) + String(axis) + F(": Start pos=") + String(current_axis_pos_at_start) +
                           F(", target offset=") + String(direction * max_distance_steps) +
                           F(", speed=") + String(speed_steps_per_s) + " steps/s").c_str());

    unsigned long start_time = millis();
    unsigned long last_ui_update = 0; // Track last LCD update for spinner animation
    while (!endstops.getRawState(axis)) {
        wdt_reset(); // Feed watchdog timer to prevent reset during long homing moves

        if (millis() - start_time > timeout_ms) {
            // DIAGNOSTIC: Report timeout
            long final_pos = 0;
            if (axis == 'X') final_pos = stepperControl.getCurrentXSteps();
            else if (axis == 'Y') final_pos = stepperControl.getCurrentYSteps();
            else if (axis == 'Z') final_pos = stepperControl.getCurrentZSteps();
            serialHandler.sendInfo((String(F("TIMEOUT ")) + String(axis) + F(": Moved ") + String(abs(current_axis_pos_at_start - final_pos)) + " steps").c_str());
            stepperControl.stopAxis(axis);
            return false; // Homing timeout handled by calling function
        }

        stepperControl.runAxis(axis);

        // Stall detection: Check if we've traveled the full distance without hitting endstop
        if (!stepperControl.isAxisRunning(axis)) {
            // DIAGNOSTIC: Report stall detection
            long final_pos = 0;
            if (axis == 'X') final_pos = stepperControl.getCurrentXSteps();
            else if (axis == 'Y') final_pos = stepperControl.getCurrentYSteps();
            else if (axis == 'Z') final_pos = stepperControl.getCurrentZSteps();
            serialHandler.sendInfo((String(F("STALL ")) + String(axis) + F(": Moved ") + String(abs(current_axis_pos_at_start - final_pos)) +
                                   " steps, endstop never triggered").c_str());
            stepperControl.stopAxis(axis);
            return false; // Max travel reached without endstop trigger handled by calling function
        }

        if (millis() - last_ui_update >= 10) {      // the button, the sound, and one row of the running bar
            last_ui_update = millis();
            if (stopWhileMoving()) { broken_off = true; stepperControl.stopAxisImmediate(axis); return false; }
        }

        yield(); // Allow other tasks to run
    }

    // DIAGNOSTIC: Report successful endstop trigger
    long final_pos = 0;
    if (axis == 'X') final_pos = stepperControl.getCurrentXSteps();
    else if (axis == 'Y') final_pos = stepperControl.getCurrentYSteps();
    else if (axis == 'Z') final_pos = stepperControl.getCurrentZSteps();
    serialHandler.sendInfo((String(F("TRIGGERED ")) + String(axis) + F(": Moved ") + String(abs(current_axis_pos_at_start - final_pos)) + " steps").c_str());

    // Stop the stepper instantly (no deceleration overshoot)
    stepperControl.stopAxisImmediate(axis);

    return true;
}

// Helper to move away from endstop for a specified distance
// direction: -1 or 1, controlling which way to move (away from endstop)
bool Homing::_moveAwayFromEndstop(char axis, float distance_mm, float speed_mm_s, int direction) {
    long current_pos_steps = 0;
    long move_distance_steps = 0;
    float speed_steps_per_s = speed_mm_s; // Will be multiplied by steps_per_mm below
    long new_target_pos_steps = 0;

    // Set appropriate speed and reduced acceleration for homing backoff
    if (axis == 'X') {
        current_pos_steps = stepperControl.getCurrentXSteps();
        move_distance_steps = kinematics.mmToStepsX(distance_mm);
        speed_steps_per_s *= X_STEPS_PER_MM;
        new_target_pos_steps = current_pos_steps + direction * move_distance_steps;
        stepperControl.setAxisMaxSpeed('X', speed_steps_per_s);
        stepperControl.setAxisAcceleration('X', MAX_ACCEL_X * X_STEPS_PER_MM);
        stepperControl.moveAxisTo('X', new_target_pos_steps);
    } else if (axis == 'Y') {
        current_pos_steps = stepperControl.getCurrentYSteps();
        move_distance_steps = kinematics.mmToStepsY(distance_mm);
        speed_steps_per_s *= Y_STEPS_PER_MM;
        new_target_pos_steps = current_pos_steps + direction * move_distance_steps;
        stepperControl.setAxisMaxSpeed('Y', speed_steps_per_s);
        stepperControl.setAxisAcceleration('Y', MAX_ACCEL_Y * Y_STEPS_PER_MM);
        stepperControl.moveAxisTo('Y', new_target_pos_steps);
    } else if (axis == 'Z') {
        current_pos_steps = stepperControl.getCurrentZSteps();
        move_distance_steps = kinematics.mmToStepsZ(distance_mm);
        speed_steps_per_s *= Z_STEPS_PER_MM;
        new_target_pos_steps = current_pos_steps + direction * move_distance_steps;
        stepperControl.setAxisMaxSpeed('Z', speed_steps_per_s);
        stepperControl.setAxisAcceleration('Z', MAX_ACCEL_Z * Z_STEPS_PER_MM);
        stepperControl.moveAxisTo('Z', new_target_pos_steps);
    }

    serialHandler.sendInfo((String(F("Backoff ")) + String(axis) + ": " + String(distance_mm) + "mm (" + String(move_distance_steps) +
                           F(" steps) from ") + String(current_pos_steps) + " to " + String(new_target_pos_steps)).c_str());

    // Block until movement is complete (or timeout)
    // Calculate an approximate timeout based on distance and speed
    unsigned long timeout_calc_ms = (unsigned long)(distance_mm / speed_mm_s * 4000UL) + 2000UL; // 4x expected time + buffer (accel ramps need headroom)
    unsigned long start_time = millis();
    unsigned long last_ui_update_backoff = 0;
    while (stepperControl.isAxisRunning(axis)) {
        wdt_reset(); // Feed watchdog timer

        if (millis() - start_time > timeout_calc_ms) {
            serialHandler.sendInfo((String(F("Backoff ")) + String(axis) + F(" TIMEOUT after ") + String(millis() - start_time) + "ms").c_str());
            return false; // Backoff timeout handled by calling function
        }
        stepperControl.runAxis(axis);

        if (millis() - last_ui_update_backoff >= 10) {
            last_ui_update_backoff = millis();
            if (stopWhileMoving()) { broken_off = true; stepperControl.stopAxisImmediate(axis); return false; }
        }
        yield();
    }

    long final_pos = 0;
    if (axis == 'X') final_pos = stepperControl.getCurrentXSteps();
    else if (axis == 'Y') final_pos = stepperControl.getCurrentYSteps();
    else if (axis == 'Z') final_pos = stepperControl.getCurrentZSteps();
    serialHandler.sendInfo((String(F("Backoff ")) + String(axis) + F(" complete: final pos=") + String(final_pos)).c_str());

    return true;
}
