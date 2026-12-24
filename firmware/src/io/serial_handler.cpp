// SimplePlotter_Firmware/src/io/serial_handler.cpp

#include "serial_handler.h"

#include "../globals.h"
#include <ctype.h>
#include <stdlib.h>
#include <string.h>

unsigned long last_serial_time = 0;
bool stop_requested = false;
uint8_t stop_lines = 0;

// Global instance
SerialHandler serialHandler;

SerialHandler::SerialHandler() : _line_idx(0) {
    _serial_line[0] = '\0'; // Initialize buffer
}

void SerialHandler::init() {
    Serial.begin(BAUDRATE);
    // While (Serial) {}; // Wait for serial port to connect. Needed for native USB port only.
}

void SerialHandler::handleSerialInput() {
    while (Serial.available()) {
        char inChar = Serial.read();

        // Check for line termination characters
        if (inChar == '\n' || inChar == '\r') {
            if (_too_long) {
                _too_long = false;
                sendError(ERR_BUFFER_OVERFLOW, F("Incoming line too long"));
                sendOK();
            } else if (_line_idx > 0) { // Only process if there's actual content
                _serial_line[_line_idx] = '\0'; // Null-terminate the string
                processIncomingLine();
            }
            _line_idx = 0; // Reset for the next line
            _serial_line[0] = '\0'; // Clear buffer
        } else {
            // Store character if there's space
            if (_line_idx < GCODE_MAX_LENGTH) {
                _serial_line[_line_idx++] = inChar;
            } else {
                _too_long = true;
            }
        }
    }
}

void SerialHandler::processIncomingLine() {
    if (DEBUG_SERIAL_COMMUNICATION) {
        Serial.print(F("// Received: "));
        Serial.println(_serial_line);
    }

    // A star without the N in front is a numbered line that has lost its first character, not a command to be guessed at.
    if ((_serial_line[0] == 'N' || strchr(_serial_line, '*')) && !unwrap()) {
        Serial.print(F("resend:"));             // instead of an `ok`: nothing of that line was done
        Serial.println(_expected);
        return;
    }
    ParsedGCodeCommand cmd = gcodeParser.parse(_serial_line);

    if (cmd.type == GCODE_UNKNOWN) {
        serialHandler.sendError(ERR_UNKNOWN_COMMAND, _serial_line);
        serialHandler.sendOK(); // Send ok even for errors, allows PC to proceed
        return;
    }
    
    last_serial_time = millis();
    if (cmd.type == GCODE_M410) {       // does not wait its turn
        if (gate.shut() && !gate.braking()) {   // after the button's stop only the pen's lift moves, and that must not be cut short
            sendInfo(F("Stopped. Position kept."));
            sendOK();
            return;
        }
        stop_requested = true;
        stop_lines++;
        return;
    }
    if (isAtOnce(cmd.type)) {
        runAtOnce(cmd, true);
        return;
    }
    if (gate.refuses(cmd.type)) {
        refuse();
        return;
    }

    if (gcodeBuffer.isFull()) {
        serialHandler.sendError(ERR_BUFFER_OVERFLOW, F("Command buffer full"));
        serialHandler.sendOK(); // Send ok even for errors, allows PC to proceed
        return;
    }

    gcodeBuffer.push(cmd);
    // The main loop answers `ok` once the command is taken: a move when it is queued, anything else when it is done.
}

// `N<number> <command>*<sum>`: the sum takes 31 times itself and the next character, up to the star, in 16 bits
// (an xor misses two equal digits lost from one line). A character lost on the way
// can turn X164.627 into X14.627, which is a line across the page and no error. Number 0 begins the count anew.
bool SerialHandler::unwrap() {
    char* star = strrchr(_serial_line, '*');
    if (_serial_line[0] != 'N' || !star || !isdigit((unsigned char)star[1])) return false;
    uint16_t sum = 0;
    for (char* c = _serial_line; c < star; c++) sum = sum * 31 + (uint8_t)*c;
    char* end;
    if (strtoul(star + 1, &end, 10) != sum || *end) return false;
    unsigned long number = strtoul(_serial_line + 1, &end, 10);
    if (*end != ' ' || (number != 0 && number != _expected)) return false;
    _expected = number + 1;
    *star = '\0';
    memmove(_serial_line, end + 1, strlen(end + 1) + 1);
    return true;
}

void SerialHandler::sendOK() {
    Serial.println(F("ok"));
}

void SerialHandler::refuse() {
    Serial.println(F("error:stopped by button"));
    sendOK();
    gate.told();
}

void SerialHandler::sendError(ErrorCode code, const char* description) {
    Serial.print(F("error: "));
    Serial.print(code);
    if (description) {
        Serial.print(F(" - "));
        Serial.print(description);
    }
    Serial.println();
}

void SerialHandler::sendInfo(const char* message) {
    Serial.print(F("// "));
    Serial.println(message);
}

void SerialHandler::sendInfo(const __FlashStringHelper* message) {
    Serial.print(F("// "));
    Serial.println(message);
}

void SerialHandler::sendError(ErrorCode code, const __FlashStringHelper* description) {
    Serial.print(F("error: "));
    Serial.print(code);
    Serial.print(F(" - "));
    Serial.println(description);
}

void SerialHandler::sendPosition(float x, float y, float z) {
    Serial.print(F("X:"));
    Serial.print(x, 2);
    Serial.print(F(" Y:"));
    Serial.print(y, 2);
    Serial.print(F(" Z:"));
    Serial.print(z, 2);
    Serial.println();
}

void SerialHandler::sendFirmwareInfo() {
    Serial.print(F("FIRMWARE_NAME:SimplePlotter FIRMWARE_VERSION:"));
    Serial.print(F(FIRMWARE_VERSION_STRING));
    Serial.print(F(" PROTOCOL_VERSION:1.0 MACHINE_TYPE:PenPlotter BOARD_TYPE:"));
    Serial.print(F(BOARD_TYPE));
    Serial.println(F(" EXTRUDER_COUNT:0"));
}

void SerialHandler::sendEndstopStatus(bool x_min_triggered, bool y_min_triggered, bool z_min_triggered) {
    Serial.print(F("x_min: ")); Serial.println(x_min_triggered ? F("TRIGGERED") : F("open"));
    Serial.print(F("y_min: ")); Serial.println(y_min_triggered ? F("TRIGGERED") : F("open"));
    Serial.print(F("z_min: ")); Serial.println(z_min_triggered ? F("TRIGGERED") : F("open"));
}
