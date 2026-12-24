// SimplePlotter_Firmware/src/io/serial_handler.h

#ifndef SERIAL_HANDLER_H
#define SERIAL_HANDLER_H

#include <Arduino.h>
#include "../config.h"
#include "../gcode/commands.h" // For ParsedGCodeCommand
#include "../gcode/parser.h"   // For GCodeParser
#include "../gcode/buffer.h"   // For GCodeBuffer

// Error Codes as defined in Work_Plan
enum ErrorCode {
    ERR_NONE = 0,
    ERR_UNKNOWN_COMMAND = 1,
    ERR_INVALID_SYNTAX = 2,
    ERR_OUT_OF_RANGE = 3,
    ERR_ENDSTOP_HIT = 4,
    ERR_HOMING_FAILED = 5,
    ERR_NOT_HOMED = 6,
    ERR_BUFFER_OVERFLOW = 7,
    ERR_TIMEOUT = 8, // Added for general timeouts, e.g., serial response
    ERR_EMPTY_COMMAND = 9 // Added for empty lines after parsing
};

class SerialHandler {
public:
    SerialHandler();

    void init();
    void handleSerialInput(); // To be called in main loop()

    // Send responses to the host
    void sendOK();
    void refuse();              // the answer to a line that a stop with the button has undone: an error, then its `ok`
    void sendError(ErrorCode code, const char* description = nullptr);
    void sendInfo(const char* message);
    // Fixed texts stay in flash: the board has 8 KB of RAM and they took a quarter of it.
    void sendInfo(const __FlashStringHelper* message);
    void sendError(ErrorCode code, const __FlashStringHelper* description);
    void sendPosition(float x, float y, float z);
    void sendFirmwareInfo();
    void sendEndstopStatus(bool x_min_triggered, bool y_min_triggered, bool z_min_triggered);

private:
    char _serial_line[GCODE_MAX_LENGTH + 1]; // Buffer for incoming serial line
    byte _line_idx;                          // Current index in _serial_line
    bool _too_long = false;                  // the rest of this line is let go by, and it is answered once, at its end

    uint32_t _expected = 0;                  // the number the next numbered line must have

    void processIncomingLine(); // Parses and queues a complete line
    bool unwrap();              // takes the number and the sum off a numbered line; false: it was damaged or out of turn
};

extern SerialHandler serialHandler; // Global instance

#endif // SERIAL_HANDLER_H
