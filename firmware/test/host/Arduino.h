// Stands in for Arduino.h on a computer, as far as the files under test need it.
#pragma once
#include <avr/pgmspace.h>
#include <ctype.h>
#include <math.h>
#include <stdlib.h>
typedef uint8_t byte;
#define constrain(v, low, high) ((v) < (low) ? (low) : (v) > (high) ? (high) : (v))
