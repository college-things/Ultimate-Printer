// SimplePlotter_Firmware/src/main.cpp

#include <Arduino.h>
#include "config.h"
#include "motion/stepper_control.h"
#include "motion/kinematics.h"
#include "motion/homing.h"
#include "gcode/parser.h"
#include "gcode/buffer.h"
#include "io/serial_handler.h"
#include "io/endstops.h"
#include "ui/ui.h"
#include "ui/knob.h"
#include "ui/lcd.h"
#include "io/sd_card.h"
#include "motion/planner.h"
#include "globals.h"
#include "io/sound.h"
#include <avr/wdt.h>

// Machine state variables
Point3D current_position_mm(0.0, 0.0, 0.0); // Current machine position in millimeters
bool absolute_mode = true; // G90 (absolute) or G91 (relative) positioning
float current_feedrate_mm_min = 0; // Current feedrate in mm/min (for G0/G1)
float speed_factor = 100.0; // M220 S<percent> (100% by default)

// Endstop-aware jog: static state for callback
static bool _jog_check_x = false;
static bool _jog_check_y = false;
static bool _jog_check_z = false;

static bool jogEndstopCheck() {
    if (_jog_check_x && endstops.isTriggered('X')) return true;
    if (_jog_check_y && endstops.isTriggered('Y')) return true;
    if (_jog_check_z && endstops.isTriggered('Z')) return true;
    return stopWhileMoving();
}

// Stepper idle timeout management definitions (declared extern in globals.h)
long stepper_disable_timeout_ms = 0; // Default: 0 (no timeout)
unsigned long last_stepper_activity_time = 0;

// Moves are stepped by the planner's timer. Homing, G91 jogs and the display's pen test still run on AccelStepper, with
// the planner idle; the position is handed over each way.
static bool has_waiting = false;            // a command taken from the buffer that cannot run yet
static ParsedGCodeCommand waiting;
static unsigned long first_queued_time = 0;
static float guard_height = 0;              // M810: lift to here
static unsigned long guard_ms = 0;          // after this much silence; 0 is off

// The display, the knob and the button's stop
float pen_up_z = PEN_UP_Z;
float pen_down_z = PEN_DOWN_Z;
Gate gate;
static Ui ui(gate);
static View view;
static Button button;
static Knob knob;
static uint32_t moves_made = 0;
static bool stop_from_display = false;      // a homing begun at the display was broken off: the computer has nothing to do with it
static bool homing_from_display = false;

static void takePlannerPosition() {
    long steps[3];
    planner.get_position(steps);
    stepperControl.setCurrentPosition(steps[0], steps[1], steps[2]);
}

static void givePlannerPosition() {
    long steps[3] = {stepperControl.getCurrentXSteps(), stepperControl.getCurrentYSteps(), stepperControl.getCurrentZSteps()};
    planner.set_position(steps);
}

static void positionFromSteps() {
    long steps[3];
    planner.get_position(steps);
    current_position_mm = kinematics.stepsToMm(steps);
}

// Motors without current can be pushed, or slip under their load: where the axes stand is not known any more.
static void letGo() {
    stepperControl.disableSteppers();
    homing.setHomed(false, false, false);
}

// Lifts the pen straight up from where it stands.
static bool liftPen(float height) {
    if (!homing.isHomedZ() || stepperControl.is_steppers_disabled() || current_position_mm.z >= height - 0.01f) return false;
    float up[3] = {current_position_mm.x, current_position_mm.y, height};
    if (!planner.line_to(up, MAX_VELOCITY_Z)) return false;
    planner.release();
    current_position_mm.z = height;
    return true;
}

// The button was held while the machine worked. From here on no move of the computer runs (gcode/gate.h): canRun() says
// no until finishStop() has emptied the buffer, and SerialHandler refuses the lines that come later.
static void requestStop() {
    gate.stop();
    stop_requested = true;
    ui.stopped();
}

// M410, or the button: brakes, forgets what was waiting, keeps the position. Every forgotten line still gets its answer:
// `ok` after an M410, the refusal after the button.
static void finishStop() {
    planner.stop();
    if (!planner.stopped()) return;
    stop_requested = false;
    positionFromSteps();
    takePlannerPosition();
    bool by_button = gate.braking();
    if (sd_exec_state == SD_EXEC_RUNNING || sd_exec_state == SD_EXEC_PAUSED) {
        sd_exec_state = by_button ? SD_EXEC_IDLE : SD_EXEC_DONE;
        sdCard.closeFile();
    }
    if (has_waiting) { if (by_button) serialHandler.refuse(); else serialHandler.sendOK(); }
    has_waiting = false;
    ParsedGCodeCommand dropped;
    while (gcodeBuffer.pop(dropped)) { if (by_button) serialHandler.refuse(); else serialHandler.sendOK(); }
    if (by_button) {
        liftPen(guard_height > 0 ? guard_height : pen_up_z);
        gate.braked();
    }
    serialHandler.sendInfo(F("Stopped. Position kept."));
    for (; stop_lines; stop_lines--) serialHandler.sendOK();
}

// A pencil left standing on the paper because the computer went away is lifted.
static void guardSilence() {
    if (!guard_ms || millis() - last_serial_time < guard_ms || !planner.idle() || has_waiting || !gcodeBuffer.isEmpty()) return;
    if (liftPen(guard_height)) serialHandler.sendInfo(F("No word from the computer: pen lifted."));
}

// Asked every few milliseconds by whatever steps the motors by hand and so keeps the main loop waiting. True: break off.
bool stopWhileMoving() {
    uint32_t now = millis();
    static uint8_t at = 0;
    sound.update(now);
    if (homing.homing_now) { at += 1; lcd.bar(at & 127, 24); }
    if (button.update(!digitalRead(BTN_ENC), now) != Button::LONG) return false;
    if (homing_from_display) stop_from_display = true; else requestStop();
    return true;
}

void showHoming(char axis) {
    ui.homing(axis);
    ui.update(millis(), 0, Button::NOTHING, 0);
    ui.fill(view);
    lcd.whole(view);
}

// G28, and the display's own homing
static bool homeAxes(bool x, bool y, bool z, bool all) {
    takePlannerPosition();
    stepperControl.enableSteppers(); // Ensure steppers are enabled for homing
    homing.broken_off = false;
    homing.homing_now = true;
    bool done;
    if (all) {
        done = homing.homeAllAxes();
    } else {
        done = true;
        if (x) done &= homing.homeAxis('X');
        if (y && !homing.broken_off) done &= homing.homeAxis('Y');
        if (z && !homing.broken_off) done &= homing.homeAxis('Z');
        done &= !homing.broken_off;
    }
    homing.homing_now = false;
    ui.homing(0);
    stepperControl.enableSteppers();    // homing lets go of the motors; hold what it found
    givePlannerPosition();
    positionFromSteps();
    // homeAxis records the position of each axis it homes. The other axes keep theirs: resetting every
    // axis homed earlier, as this used to, lost the position of any axis that had moved since.
    last_stepper_activity_time = millis();
    if (done) sound.play(HOMED); else if (!gate.shut()) sound.play(TROUBLE);
    return done;
}

// Lines that do not wait their turn. From the card they are done without an answer.
void runAtOnce(const ParsedGCodeCommand& cmd, bool answer) {
    switch (cmd.type) {
        case GCODE_M70: ui.screen(cmd.panel.s, cmd.panel.r); break;
        case GCODE_M73: ui.progress(cmd.panel); break;
        case GCODE_M117: ui.message(cmd.words.text); break;
        case GCODE_M300: ui.sound(cmd.panel); break;
        case GCODE_M71:
            if (!answer) return;
            Serial.print(F("button:")); Serial.print(ui.clicks());
            Serial.print(F(" stop:")); Serial.println(gate.stops());
            gate.told();
            break;
        case GCODE_M108:
            if (!gate.open() && answer) { serialHandler.refuse(); return; }
            break;
        default: break;
    }
    if (answer) serialHandler.sendOK();
}

// --- what the display asks of the machine ------------------------------------------------------------------------------

extern unsigned int __heap_start;           // of avr-libc: where the heap begins and ends
extern void* __brkval;

static char card_files[SD_MAX_FILES][SD_MAX_FILENAME];

namespace machine {
    bool moving() { return !planner.idle() || has_waiting || !gcodeBuffer.isEmpty() || stop_requested; }
    bool working() { return moving() || guard_ms || sd_exec_state == SD_EXEC_RUNNING || sd_exec_state == SD_EXEC_PAUSED; }
    bool armed() { return guard_ms; }
    bool computer_heard() { return last_serial_time && millis() - last_serial_time < 60000UL; }
    bool homed(char axis) { return axis == 'X' ? homing.isHomedX() : axis == 'Y' ? homing.isHomedY() : axis == 'Z' ? homing.isHomedZ() : homing.isHomed(); }
    bool motors_on() { return !stepperControl.is_steppers_disabled(); }
    float place(char axis) { return axis == 'X' ? current_position_mm.x : axis == 'Y' ? current_position_mm.y : current_position_mm.z; }
    uint32_t moves_made() { return ::moves_made; }
    float speed() { return speed_factor; }
    void set_speed(float percent) { speed_factor = percent; }

    int free_ram() {
        int here;
        return (int)&here - (__brkval ? (int)__brkval : (int)&__heap_start);
    }

    void home(char axis) {
        if (working()) return;
        homing_from_display = true;
        homeAxes(axis == 'X', axis == 'Y', axis == 'Z', axis == 'A');
        homing_from_display = stop_from_display = false;
    }

    // One notch of the knob. The planner steps it, so the display goes on meanwhile.
    bool jog(char axis, float mm) {
        if (!homed(axis)) return false;
        if (planner.queued() > 3) return true;          // the knob is faster than the motor: the rest is let go by
        Point3D goal = current_position_mm;
        float& along = axis == 'X' ? goal.x : axis == 'Y' ? goal.y : goal.z;
        float before = along;
        along = constrain(along + mm, 0.0f, axis == 'X' ? (float)X_MAX_POS : axis == 'Y' ? (float)Y_MAX_POS : (float)Z_MAX_POS);
        if (along == before) return false;
        stepperControl.enableSteppers();
        float to[3] = {goal.x, goal.y, goal.z};
        planner.line_to(to, axis == 'Z' ? (float)MAX_VELOCITY_Z : 40.0f);
        planner.release();
        current_position_mm = goal;
        return true;
    }

    void try_pen() {
        if (working() || !homing.isHomedZ()) return;
        stepperControl.enableSteppers();
        float to[3] = {current_position_mm.x, current_position_mm.y, pen_down_z};
        planner.line_to(to, MAX_VELOCITY_Z);
        to[2] = pen_up_z;
        planner.line_to(to, MAX_VELOCITY_Z);
        planner.release();
        current_position_mm.z = pen_up_z;
    }

    void test_z_motor() {
        if (working()) return;
        stepperControl.testZMotorDirect(800, 500);
        homing.setHomed(homing.isHomedX(), homing.isHomedY(), false);   // it has moved without being counted
    }

    Card card() { return (Card)sd_exec_state; }
    void set_card(Card state) { sd_exec_state = (SDExecState)state; }
    uint8_t card_percent() { return sdCard.progressPercent(); }
    uint8_t list_card() {
        if (!sdCard.isPresent()) return 0;
        if (!sdCard.isInitialized()) sdCard.init();
        return sdCard.listGCodeFiles(card_files, SD_MAX_FILES);
    }
    const char* card_file(uint8_t index) { return card_files[index]; }
    bool start_card(uint8_t index) {
        if (working() || !sdCard.openFile(card_files[index])) return false;
        sd_exec_state = SD_EXEC_RUNNING;
        return true;
    }
}

// The knob, the sounds and the display, at every pass: never more than one small piece of a picture, and none at all while
// the planner's queue is low and there are moves to put into it.
static void userInterface() {
    static uint32_t pictured = 0;
    uint32_t now = millis();
    sound.update(now);
    int8_t turned = knob.update(digitalRead(BTN_EN1), digitalRead(BTN_EN2));
    Button::Event press = button.update(!digitalRead(BTN_ENC), now);
    if (ui.update(now, turned, press, button.held(now))) requestStop();
    if (ui.keeps_motors(now)) last_stepper_activity_time = now;

    bool running = !planner.idle();
    if (running && planner.queued() < 8 && (has_waiting || !gcodeBuffer.isEmpty() || Serial.available())) return;
    if (lcd.busy()) { lcd.piece(); return; }
    uint32_t since = millis() - pictured;       // a homing begun at the display may have taken its time in update()
    if (since < 60) return;
    if (!ui.changed() && since < (running ? max((uint16_t)1000, ui.picture_every()) : ui.picture_every())) return;
    pictured = millis();
    ui.fill(view);
    lcd.start(view);
}

// G38.2 Z<lowest> F<mm/min>: down until the probe's switch changes, then stops. Reports the height it changed at.
static void probeDown(const ParsedGCodeCommand& cmd) {
    if (!homing.isHomedZ() || !cmd.move.has_z) { serialHandler.sendError(ERR_NOT_HOMED, F("G38.2 needs Z homed and a Z")); return; }
    if (cmd.move.z_val < 0 || cmd.move.z_val > current_position_mm.z) { serialHandler.sendError(ERR_OUT_OF_RANGE, F("G38.2 only goes down")); return; }
    stepperControl.enableSteppers();
    bool before = digitalRead(PROBE_PIN);
    float goal[3] = {current_position_mm.x, current_position_mm.y, cmd.move.z_val};
    planner.line_to(goal, cmd.move.has_f ? cmd.move.f_val / 60 : 1.0f);
    planner.release();
    bool touched = false;
    float height = 0;
    uint8_t changed = 0;
    while (!planner.idle()) {
        wdt_reset();
        serialHandler.handleSerialInput();
        stopWhileMoving();
        if (stop_requested) break;                      // finishStop() takes it from here
        changed = (bool)digitalRead(PROBE_PIN) != before ? changed + 1 : 0;
        if (changed == 1 && !touched) { long at[3]; planner.get_position(at); height = kinematics.stepsToMmZ(at[2]); }
        if (changed >= 5 && !touched) { touched = true; planner.stop(); }
        delayMicroseconds(200);
    }
    if (stop_requested) return;
    if (touched) planner.stopped();
    positionFromSteps();
    if (!touched) { serialHandler.sendError(ERR_ENDSTOP_HIT, F("G38.2 reached Z without touching")); return; }
    Serial.print(F("PRB:"));
    Serial.println(height, 3);
}

// Moves only need room in the queue; questions can be answered at any time; the rest waits for the machine to stand still.
static bool canRun(const ParsedGCodeCommand& cmd) {
    if (stop_requested) return false;
    switch (cmd.type) {
        case GCODE_G0: case GCODE_G1:
            return absolute_mode ? !planner.full() : planner.idle();
        case GCODE_M114: case GCODE_M115: case GCODE_M119: case GCODE_M203: case GCODE_M204: case GCODE_M220: case GCODE_M810:
            return true;
        default:
            planner.release();
            return planner.idle();
    }
}

void setup() {
    // Disable watchdog timer first in case a previous reset was due to WDT
    wdt_disable(); 
    wdt_enable(WDTO_8S); // Enable watchdog timer with 8-second timeout

    // Initialize serial communication
    serialHandler.init();
    serialHandler.sendFirmwareInfo();
    serialHandler.sendInfo(F("SimplePlotter Firmware starting..."));

    // Initialize endstops
    endstops.init();

    // Initialize stepper control
    stepperControl.init();

    PlannerLimits limits = {{X_STEPS_PER_MM, Y_STEPS_PER_MM, Z_STEPS_PER_MM}, {MAX_VELOCITY_XY, MAX_VELOCITY_XY, MAX_VELOCITY_Z},
                            {MAX_ACCEL_X, MAX_ACCEL_Y, MAX_ACCEL_Z}, JUNCTION_DEVIATION_MM};
    planner.init(limits);
    planner_start_timer();
    pinMode(PROBE_PIN, INPUT_PULLUP);

    // Set initial position of steppers (corresponds to 0,0,0)
    stepperControl.setCurrentPosition(0, 0, 0);

    // Initial feedrate set to a default (e.g., rapid feedrate)
    current_feedrate_mm_min = MAX_VELOCITY_XY * 60; // Convert mm/s to mm/min

    // Setup SD detect pin
    pinMode(SD_DETECT_PIN, INPUT_PULLUP);

    // Display, knob and beeper
    pinMode(BTN_EN1, INPUT_PULLUP);
    pinMode(BTN_EN2, INPUT_PULLUP);
    pinMode(BTN_ENC, INPUT_PULLUP);
    beeper_init();
    lcd.begin();
    ui.begin(millis());

    // Initialize stepper timeout. Use DISABLE_STEPPERS_AFTER_IDLE_S from config.h
    if (DISABLE_STEPPERS_AFTER_IDLE_S > 0) {
        stepper_disable_timeout_ms = (long)DISABLE_STEPPERS_AFTER_IDLE_S * 1000UL;
    } else {
        stepper_disable_timeout_ms = 0; // Never disable
    }
    last_stepper_activity_time = millis(); // Initial activity

    sound.play(GREETING);
}

void loop() {
    wdt_reset(); // Pet the watchdog timer

    // Handle incoming serial data and populate G-code buffer
    serialHandler.handleSerialInput();

    if (stop_requested) finishStop();
    if (!planner.idle()) {
        last_stepper_activity_time = millis();
        if (millis() - first_queued_time > 40) planner.release();
    }
    guardSilence();

    userInterface();

    // Check for stepper timeout
    if (stepper_disable_timeout_ms > 0 && millis() - last_stepper_activity_time > (unsigned long)stepper_disable_timeout_ms) {
        if (!stepperControl.is_steppers_disabled()) {
            letGo();
            serialHandler.sendInfo(F("Steppers auto-disabled due to idle timeout."));
        }
    }

    // Feed G-code lines from SD card when executing
    if (sd_exec_state == SD_EXEC_RUNNING && !gcodeBuffer.isFull()) {
        char lineBuf[GCODE_MAX_LENGTH];
        if (sdCard.readLine(lineBuf, GCODE_MAX_LENGTH)) {
            // Skip empty lines and comments
            if (lineBuf[0] != '\0' && lineBuf[0] != ';') {
                // Strip inline comments
                char* semi = strchr(lineBuf, ';');
                if (semi) *semi = '\0';
                // Parse and add to buffer
                ParsedGCodeCommand sdCmd = gcodeParser.parse(lineBuf);
                if (isAtOnce(sdCmd.type)) runAtOnce(sdCmd, false);
                else if (sdCmd.type != GCODE_UNKNOWN) gcodeBuffer.push(sdCmd);
            }
        } else {
            // File done
            sd_exec_state = SD_EXEC_DONE;
            sound.play(FINISHED);
            sdCard.closeFile();
        }
    }

    // Take the next command as soon as it can run
    if (!has_waiting && !gcodeBuffer.isEmpty()) has_waiting = gcodeBuffer.pop(waiting);
    if (has_waiting) {
        ParsedGCodeCommand cmd = waiting;
        if (canRun(cmd)) {
            has_waiting = false;
            // Process the command
            switch (cmd.type) {
                case GCODE_G0: // Rapid Move
                case GCODE_G1: { // Linear Move
                    Point3D target_mm = current_position_mm;
                    float feedrate_mm_min = current_feedrate_mm_min;

                    // Apply parameters
                    if (cmd.move.has_x) target_mm.x = cmd.move.x_val;
                    if (cmd.move.has_y) target_mm.y = cmd.move.y_val;
                    if (cmd.move.has_z) target_mm.z = cmd.move.z_val;
                    if (cmd.move.has_f) feedrate_mm_min = current_feedrate_mm_min = cmd.move.f_val;    // F stays until the next one

                    // Apply relative positioning if G91 is active
                    if (!absolute_mode) {
                        if (cmd.move.has_x) target_mm.x = current_position_mm.x + cmd.move.x_val;
                        if (cmd.move.has_y) target_mm.y = current_position_mm.y + cmd.move.y_val;
                        if (cmd.move.has_z) target_mm.z = current_position_mm.z + cmd.move.z_val;
                    }
                    
                    // Apply speed factor (M220)
                    if (speed_factor != 100.0f) {
                        feedrate_mm_min = feedrate_mm_min * (speed_factor / 100.0);
                    }

                    // Convert feedrate to mm/s
                    float feedrate_mm_s = feedrate_mm_min / 60.0;

                    // Calculate Euclidean distance for jump detection
                    float dx = target_mm.x - current_position_mm.x;
                    float dy = target_mm.y - current_position_mm.y;
                    float dz = target_mm.z - current_position_mm.z;
                    float jump_distance_sq = (dx*dx) + (dy*dy) + (dz*dz);

                    if (jump_distance_sq > (MAX_ALLOWED_JUMP_MM * MAX_ALLOWED_JUMP_MM)) {
                        serialHandler.sendError(ERR_OUT_OF_RANGE, F("Impossible position jump detected"));
                        serialHandler.sendOK();
                        break;
                    }

                    // Check soft limits — only in absolute mode (G90).
                    // In relative mode (G91), jogging must work without homing.
                    if (absolute_mode) {
                        // Per-axis homing check: only require homing for axes being commanded
                        if ((cmd.move.has_x && !homing.isHomedX()) ||
                            (cmd.move.has_y && !homing.isHomedY()) ||
                            (cmd.move.has_z && !homing.isHomedZ())) {
                            serialHandler.sendError(ERR_NOT_HOMED, F("Required axis not homed"));
                            serialHandler.sendOK();
                            break;
                        }
                        if (!kinematics.isValidPosition(target_mm)) {
                            serialHandler.sendError(ERR_OUT_OF_RANGE, F("Target position out of bounds"));
                            serialHandler.sendOK();
                            break;
                        }
                    }

                    if (absolute_mode) {
                        stepperControl.enableSteppers();
                        if (planner.idle()) first_queued_time = millis();
                        float goal[3] = {target_mm.x, target_mm.y, target_mm.z};
                        planner.line_to(goal, feedrate_mm_s);
                        if (cmd.move.has_x || cmd.move.has_y) {
                            bool down = cmd.type == GCODE_G1 && target_mm.z < (guard_height > 0 ? guard_height : pen_up_z) - 0.4f;
                            ui.ink(current_position_mm.x, current_position_mm.y, target_mm.x, target_mm.y, down);
                        }
                        current_position_mm = target_mm;
                        moves_made++;
                        last_stepper_activity_time = millis();
                        serialHandler.sendOK();
                        break;
                    }
                    takePlannerPosition();

                    // Convert target mm to steps
                    long target_steps[3];
                    kinematics.mmToSteps(target_mm, target_steps);

                    // Compute per-axis speeds proportional to move vector so all axes arrive together
                    float total_dist = sqrtf(dx*dx + dy*dy + dz*dz);
                    float vx, vy, vz;
                    if (total_dist > 0.001f) {
                        vx = feedrate_mm_s * (fabsf(dx) / total_dist);
                        vy = feedrate_mm_s * (fabsf(dy) / total_dist);
                        vz = feedrate_mm_s * (fabsf(dz) / total_dist);
                    } else {
                        vx = feedrate_mm_s;
                        vy = feedrate_mm_s;
                        vz = MAX_VELOCITY_Z;
                    }
                    vz = min(vz, (float)MAX_VELOCITY_Z);

                    // Set speeds and accelerations for movement
                    stepperControl.setMaxSpeed(
                        vx * X_STEPS_PER_MM,
                        vy * Y_STEPS_PER_MM,
                        vz * Z_STEPS_PER_MM
                    );
                    // Use configured MAX_ACCEL for G0/G1
                    stepperControl.setAcceleration(
                        MAX_ACCEL_X * X_STEPS_PER_MM,
                        MAX_ACCEL_Y * Y_STEPS_PER_MM,
                        MAX_ACCEL_Z * Z_STEPS_PER_MM
                    );

                    // Debug: log target steps (disabled by default to avoid flooding serial)
#ifdef DEBUG_MOVES
                    {
                        char dbg[96];
                        snprintf(dbg, sizeof(dbg), "MOVE to X=%ld Y=%ld Z=%ld (from X=%ld Y=%ld Z=%ld)",
                                 target_steps[0], target_steps[1], target_steps[2],
                                 stepperControl.getCurrentXSteps(),
                                 stepperControl.getCurrentYSteps(),
                                 stepperControl.getCurrentZSteps());
                        serialHandler.sendInfo(dbg);
                    }
#endif

                    // Move to target
                    stepperControl.enableSteppers();
                    stepperControl.moveTo(target_steps[0], target_steps[1], target_steps[2]);

                    // Endstop-safe jogging: in relative mode, check endstops for axes moving toward home
                    char endstop_triggered = '\0';
                    if (!absolute_mode) {
                        // Check if jog is moving TOWARD the home endstop for each axis
                        // HOME_DIR_X=1 means endstop is at max, so positive jog = toward endstop
                        // HOME_DIR_Y=-1 means endstop is at min, so negative jog = toward endstop
                        _jog_check_x = cmd.move.has_x && ((HOME_DIR_X < 0) ? (cmd.move.x_val < -0.001f) : (cmd.move.x_val > 0.001f));
                        _jog_check_y = cmd.move.has_y && ((HOME_DIR_Y < 0) ? (cmd.move.y_val < -0.001f) : (cmd.move.y_val > 0.001f));
                        _jog_check_z = cmd.move.has_z && ((HOME_DIR_Z < 0) ? (cmd.move.z_val < -0.001f) : (cmd.move.z_val > 0.001f));

                        {
                            bool stopped = stepperControl.runBlockingWithCheck(jogEndstopCheck);
                            if (stopped) {
                                if (_jog_check_x && endstops.isTriggered('X')) endstop_triggered = 'X';
                                else if (_jog_check_y && endstops.isTriggered('Y')) endstop_triggered = 'Y';
                                else if (_jog_check_z && endstops.isTriggered('Z')) endstop_triggered = 'Z';
                            }
                            _jog_check_x = _jog_check_y = _jog_check_z = false;
                        }
                        if (stop_requested) {           // the button was held: finishStop() does the rest
                            givePlannerPosition();
                            serialHandler.refuse();
                            break;
                        }
                    } else {
                        stepperControl.runBlocking();
                    }
                    // Steppers stay enabled - idle timeout handles disabling

                    // Handle endstop hit during jog: auto-home the triggered axis
                    if (endstop_triggered != '\0') {
                        // Read actual stepper positions since move was interrupted
                        current_position_mm.x = (float)stepperControl.getCurrentXSteps() / X_STEPS_PER_MM;
                        current_position_mm.y = (float)stepperControl.getCurrentYSteps() / Y_STEPS_PER_MM;
                        current_position_mm.z = (float)stepperControl.getCurrentZSteps() / Z_STEPS_PER_MM;

                        char msg[64];
                        snprintf(msg, sizeof(msg), "Endstop hit on %c during jog, auto-homing", endstop_triggered);
                        serialHandler.sendInfo(msg);
                        homing.broken_off = false;
                        homing.homing_now = true;
                        homing.homeAxis(endstop_triggered);
                        homing.homing_now = false;
                        ui.homing(0);
                        // homeAxis has recorded the new position of that axis, in steps and in mm.
                    } else {
                        // Normal completion
                        current_position_mm = target_mm;
                    }
                    givePlannerPosition();
                    moves_made++;
                    last_stepper_activity_time = millis();
                    serialHandler.sendOK();
                    break;
                }
                case GCODE_G28: { // Home
                    const G28Params& home = cmd.g28_args;
                    bool homing_success = homeAxes(home.home_x, home.home_y, home.home_z, home.home_all);
                    if (homing.broken_off) { serialHandler.refuse(); break; }
                    if (homing_success) serialHandler.sendInfo(F("Homing complete."));
                    else serialHandler.sendError(ERR_HOMING_FAILED, F("Partial homing - check serial log for details."));
                    serialHandler.sendOK();
                    break;
                }
                case GCODE_M84: { // Disable Steppers
                    if (cmd.m84_args.has_s) {
                        if (cmd.m84_args.s_val == 0) { // M84 S0 means disable indefinitely
                            stepper_disable_timeout_ms = 0; // Never timeout
                            letGo();
                            serialHandler.sendInfo(F("Steppers permanently disabled (timeout 0)."));
                        } else { // M84 S<seconds>
                            stepper_disable_timeout_ms = (long)cmd.m84_args.s_val * 1000UL;
                            letGo(); // Disable now, then re-enable on next activity
                            last_stepper_activity_time = millis(); // Reset timer
                            serialHandler.sendInfo((String(F("Stepper timeout set to ")) + String(cmd.m84_args.s_val) + "s. Steppers disabled.").c_str());
                        }
                    } else { // M84 without S means disable immediately and use default timeout from config.h
                        letGo();
                        if (DISABLE_STEPPERS_AFTER_IDLE_S > 0) {
                            stepper_disable_timeout_ms = (long)DISABLE_STEPPERS_AFTER_IDLE_S * 1000UL;
                        } else {
                            stepper_disable_timeout_ms = 0; // Never disable
                        }
                        last_stepper_activity_time = millis(); // Reset timer
                        serialHandler.sendInfo(F("Steppers disabled. Default timeout applied."));
                    }
                    serialHandler.sendOK();
                    break;
                }
                case GCODE_G90: // Absolute Positioning
                    absolute_mode = true;
                    serialHandler.sendInfo(F("Absolute positioning mode (G90)"));
                    serialHandler.sendOK();
                    break;
                case GCODE_G91: // Relative Positioning
                    absolute_mode = false;
                    serialHandler.sendInfo(F("Relative positioning mode (G91)"));
                    serialHandler.sendOK();
                    break;
                case GCODE_G92: { // Set Position
                    // Set current position to new values without moving
                    if (cmd.g92_args.has_x) current_position_mm.x = cmd.g92_args.x_val;
                    if (cmd.g92_args.has_y) current_position_mm.y = cmd.g92_args.y_val;
                    if (cmd.g92_args.has_z) current_position_mm.z = cmd.g92_args.z_val;
                    
                    // Also update AccelStepper's internal position for consistency
                    long new_x_steps = kinematics.mmToStepsX(current_position_mm.x);
                    long new_y_steps = kinematics.mmToStepsY(current_position_mm.y);
                    long new_z_steps = kinematics.mmToStepsZ(current_position_mm.z);
                    stepperControl.setCurrentPosition(new_x_steps, new_y_steps, new_z_steps);
                    givePlannerPosition();
                    // Z cannot be homed with a pen in the holder that reaches too low. The screws hold it where it was when
                    // the motors were let go, so it may be named again, but only by someone who saw that nothing moved it.
                    if (cmd.g92_args.vouched) {
                        stepperControl.enableSteppers();
                        homing.setHomed(homing.isHomedX() || cmd.g92_args.has_x, homing.isHomedY() || cmd.g92_args.has_y, homing.isHomedZ() || cmd.g92_args.has_z);
                    }
                    serialHandler.sendInfo(F("Current position set."));
                    last_stepper_activity_time = millis(); // Update activity
                    serialHandler.sendOK();
                    break;
                }
                case GCODE_M220: { // Set Speed Factor
                    if (cmd.m220_args.has_s) {
                        speed_factor = constrain(cmd.m220_args.s_val, 1, 999); // Constrain between 1% and 999%
                        serialHandler.sendInfo((String(F("Speed factor set to ")) + String(speed_factor) + "%").c_str());
                    }
                    serialHandler.sendOK();
                    break;
                }
                case GCODE_M0:   // Unconditional Stop
                    serialHandler.sendInfo(F("M0: Stop."));
                    while(!gcodeBuffer.isEmpty()) {
                        ParsedGCodeCommand dummy_cmd;
                        gcodeBuffer.pop(dummy_cmd);
                        serialHandler.sendOK();             // each line has one answer, also a forgotten one
                    }
                    if (sd_exec_state == SD_EXEC_RUNNING || sd_exec_state == SD_EXEC_PAUSED) {
                        sd_exec_state = SD_EXEC_DONE;
                        sdCard.closeFile();
                    }
                    letGo();
                    serialHandler.sendOK();
                    break;
                case GCODE_M24:  // Resume execution
                    if (sd_exec_state == SD_EXEC_PAUSED) {
                        sd_exec_state = SD_EXEC_RUNNING;
                        serialHandler.sendInfo(F("Execution resumed."));
                    } else {
                        serialHandler.sendInfo(F("Nothing to resume."));
                    }
                    serialHandler.sendOK();
                    break;
                case GCODE_M25:  // Pause execution
                    if (sd_exec_state == SD_EXEC_RUNNING) {
                        sd_exec_state = SD_EXEC_PAUSED;
                        serialHandler.sendInfo(F("Execution paused."));
                    } else {
                        serialHandler.sendInfo(F("Not running."));
                    }
                    serialHandler.sendOK();
                    break;
                case GCODE_M114: // Get Current Position
                {
                    long now_steps[3];
                    planner.get_position(now_steps);
                    Point3D now_mm = kinematics.stepsToMm(now_steps);
                    serialHandler.sendPosition(now_mm.x, now_mm.y, now_mm.z);
                }
                    serialHandler.sendOK();
                    break;
                case GCODE_M115: // Get Firmware Info (already sent by SerialHandler during setup)
                    serialHandler.sendFirmwareInfo(); // Resend if requested again
                    serialHandler.sendOK();
                    break;
                case GCODE_M119: // Get Endstop Status
                    serialHandler.sendEndstopStatus(endstops.isTriggered('X'), endstops.isTriggered('Y'), endstops.isTriggered('Z'));
                    serialHandler.sendInfo(digitalRead(PROBE_PIN) ? F("probe: open") : F("probe: closed"));
                    serialHandler.sendOK();
                    break;
                case GCODE_M400:
                    serialHandler.sendOK();
                    break;
                case GCODE_M203:
                    if (cmd.move.has_z) {
                        float top = constrain(cmd.move.z_val, 1.0f, (float)TOP_VELOCITY_Z);
                        planner.set_z(top, MAX_ACCEL_Z * max(1.0f, top / (float)MAX_VELOCITY_Z));
                    }
                    serialHandler.sendOK();
                    break;
                case GCODE_M204:
                    if (cmd.m220_args.has_s) planner.set_accel(constrain(cmd.m220_args.s_val, 50, 3000));
                    serialHandler.sendOK();
                    break;
                case GCODE_M810:
                    if (cmd.move.has_z) guard_height = constrain(cmd.move.z_val, 0, Z_MAX_POS);
                    if (cmd.move.has_s) guard_ms = (unsigned long)(constrain(cmd.move.s_val, 0, 600) * 1000);
                    serialHandler.sendOK();
                    break;
                case GCODE_G38:
                    probeDown(cmd);
                    if (gate.braking()) serialHandler.refuse(); else serialHandler.sendOK();
                    break;
                case GCODE_M410: // Taken in SerialHandler; only a file on the card can bring one here
                    stop_requested = true;
                    stop_lines++;
                    break;
                case GCODE_M503: // Report Settings
                    serialHandler.sendInfo(F("Reporting settings (placeholder)..."));
                    // Current position
                    serialHandler.sendInfo((String(F("Current position (mm): X:")) + String(current_position_mm.x) + 
                                            " Y:" + String(current_position_mm.y) + 
                                            " Z:" + String(current_position_mm.z)).c_str());
                    // Positioning mode
                    serialHandler.sendInfo((String(F("Positioning mode: ")) + String(absolute_mode ? "Absolute" : "Relative")).c_str());
                    // Speed factor
                    serialHandler.sendInfo((String(F("Speed factor: ")) + String(speed_factor) + "%").c_str());
                    // Stepper timeout
                    serialHandler.sendInfo((String(F("Stepper timeout (ms): ")) + String(stepper_disable_timeout_ms)).c_str());
                    // Homing status
                    serialHandler.sendInfo((String(F("Homed: X:")) + String(homing.isHomedX() ? "true" : "false") +
                                            " Y:" + String(homing.isHomedY() ? "true" : "false") +
                                            " Z:" + String(homing.isHomedZ() ? "true" : "false")).c_str());
                    // Feedrates
                    serialHandler.sendInfo((String(F("Max XY Speed (mm/s): ")) + String(MAX_VELOCITY_XY)).c_str());
                    serialHandler.sendInfo((String(F("Max Z Speed (mm/s): ")) + String(MAX_VELOCITY_Z)).c_str());
                    serialHandler.sendOK();
                    break;
                case GCODE_M999: { // Motor Raw Test (per-axis diagnostic)
                    char test_axis = cmd.m999_args.axis;
                    char msg_buf[80];
                    snprintf(msg_buf, sizeof(msg_buf), "M999: Testing %c motor with raw pin toggles...", test_axis);
                    serialHandler.sendInfo(msg_buf);

                    uint8_t step_pin = 0;
                    if (test_axis == 'X') step_pin = X_STEP_PIN;
                    else if (test_axis == 'Y') step_pin = Y_STEP_PIN;
                    else step_pin = Z_STEP_PIN;
                    snprintf(msg_buf, sizeof(msg_buf), "Sending 800 steps at 1kHz to %c_STEP_PIN (%d)...", test_axis, step_pin);
                    serialHandler.sendInfo(msg_buf);

                    stepperControl.testMotorDirect(test_axis, 800, 500);
                    // It has moved without being counted
                    homing.setHomed(homing.isHomedX() && test_axis != 'X', homing.isHomedY() && test_axis != 'Y', homing.isHomedZ() && test_axis != 'Z');

                    snprintf(msg_buf, sizeof(msg_buf), "M999: %c raw test complete. Did the motor move?", test_axis);
                    serialHandler.sendInfo(msg_buf);
                    serialHandler.sendInfo(F("If YES: AccelStepper config issue. If NO: hardware issue (wiring/driver/current)."));
                    serialHandler.sendOK();
                    break;
                }
                case GCODE_M70: case GCODE_M71: case GCODE_M73: case GCODE_M108: case GCODE_M117: case GCODE_M300:
                    runAtOnce(cmd, true);                   // never waits in the buffer; here for completeness
                    break;
                case GCODE_UNKNOWN:
                    // Should be caught by SerialHandler, but defensive check
                    serialHandler.sendError(ERR_UNKNOWN_COMMAND, F("Unknown command encountered in main loop."));
                    serialHandler.sendOK();
                    break;
            }
        }
    }
}