#include "lcd.h"
#include <util/crc16.h>
#include <util/delay.h>
#include "../config.h"

static_assert(LCD_PINS_D4 == 23 && LCD_PINS_ENABLE == 17 && LCD_PINS_RS == 16, "the display's ports are written directly: PA1, PH0, PH1");

Lcd lcd;
static u8g2_t paint;                            // only paints into its 256 bytes; what it would send is not used

static uint8_t nothing(u8x8_t*, uint8_t, uint8_t, void*) { return 1; }

// Clock PA1, data PH0, select PH1. The dot is taken as the clock rises. Not shorter than U8g2 did it with this display
// (0.8 us a bit, 17 us a word): the datasheet asks for 0.4 us and, for a slow one, more time after each word.
static void bits(uint8_t b) {
    for (uint8_t i = 0; i < 8; i++) {
        PORTA &= ~_BV(1);                       // low first, then the data: low for 0.19 us, as it was, is too short for the chip
        if (b & 0x80) PORTH |= _BV(0); else PORTH &= ~_BV(0);
        b <<= 1;
        __builtin_avr_delay_cycles(3);
        PORTA |= _BV(1);
    }
}

static void word_(uint8_t b) {
    bits(b & 0xf0);
    bits(b << 4);
    _delay_us(3);
}

static void command(uint8_t b) {
    bits(0xf8);
    word_(b);
}

static void select(bool on) { if (on) PORTH |= _BV(1); else PORTH &= ~_BV(1); }

void Lcd::begin() {
    pinMode(LCD_PINS_D4, OUTPUT);
    pinMode(LCD_PINS_ENABLE, OUTPUT);
    pinMode(LCD_PINS_RS, OUTPUT);
    PORTA |= _BV(1);
    select(false);
    delay(100);
    select(true);
    command(0x38); _delay_us(100);              // the basic instructions
    command(0x08); _delay_us(100);              // off for now
    command(0x06); _delay_us(100);
    command(0x02); _delay_us(100);
    command(0x01); delay(12);                   // forgets its letters
    command(0x38); _delay_us(100);
    command(0x0c); _delay_us(100);              // on
    command(0x3e); _delay_us(100);              // the extended instructions, with the picture
    select(false);
    u8g2_Setup_st7920_s_128x64_2(&paint, U8G2_R0, nothing, nothing);
    u8g2_SetFontMode(&paint, 1);
    _known = false;
}

// A disturbed bit can become the instruction that shifts the whole picture sideways, and no repainting undoes that.
// So with every picture the display is told again how to stand. None of these touch the picture's memory.
void Lcd::settle() {
    select(true);
    command(0x38); _delay_us(80);               // the basic instructions
    command(0x02); _delay_us(80);               // home: no shift
    command(0x06); _delay_us(80);
    command(0x0c); _delay_us(80);               // on, no cursor
    command(0x3e); _delay_us(80);
    select(false);
}

void Lcd::send(uint8_t row, const uint8_t* dots) {
    select(true);
    command(0x3e);
    command(0x80 | (row & 31));
    command(0x80 | (row & 32 ? 8 : 0));
    bits(0xfa);
    for (uint8_t i = 0; i < 16; i++) word_(dots[i]);
    select(false);
}

void Lcd::piece() {
    if (!_view) return;
    if (_row == PAINT) {
        if (!_part) {
            u8g2_SetBufferCurrTileRow(&paint, _strip * 2);
            u8g2_ClearBuffer(&paint);
        }
        Canvas canvas(&paint);
        if (draw_view(canvas, *_view, _part)) { _part++; return; }
        _part = 0;
        _row = 0;
        return;
    }
    // Rows that have not changed cost 0.03 ms to find out; one that has ends the piece.
    while (_row < 16) {
        uint8_t row = _strip * 16 + _row;
        const uint8_t* dots = paint.tile_buf_ptr + _row * 16;
        uint16_t sum = 0xffff;
        for (uint8_t i = 0; i < 16; i++) sum = _crc_ccitt_update(sum, dots[i]);
        _row++;
        bool renew = (uint8_t)(row - _renew) < RENEWED;
        if (_known && sum == _sum[row] && !renew) continue;
        _sum[row] = sum;
        send(row, dots);
        break;
    }
    if (_row < 16) return;
    _row = PAINT;
    if (++_strip < 4) return;
    _view = nullptr;
    _known = true;
    settle();
    _renew = (_renew + RENEWED) & 63;
}

void Lcd::bar(uint8_t from, uint8_t wide) {
    uint8_t dots[16];
    uint8_t row = 58 + _bar_row;
    for (uint8_t i = 0; i < 16; i++) {
        uint8_t b = 0;
        for (uint8_t k = 0; k < 8; k++) {
            uint8_t x = i * 8 + k;
            b <<= 1;
            if (_bar_row == 0 || _bar_row == 4 || (uint8_t)(x - from) < wide) b |= 1;
        }
        dots[i] = b;
    }
    send(row, dots);
    _sum[row] = 0;                              // not what a picture would have there
    if (++_bar_row == 5) _bar_row = 0;
}
