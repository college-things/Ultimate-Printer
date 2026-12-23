// Stands in for the board's header on a computer: flash and memory are one.
#pragma once
#include <stdio.h>
#include <string.h>
#include <stdint.h>
#define PROGMEM
#define PSTR(s) (s)
#define pgm_read_byte(p) (*(const uint8_t*)(p))
#define pgm_read_word(p) (*(const uint16_t*)(p))
#define pgm_read_ptr(p) (*(const void* const*)(p))
#define memcpy_P memcpy
#define strncpy_P strncpy
#define strchr_P strchr
#define strlen_P strlen
#define snprintf_P snprintf
