// Drawing for the display: text through U8g2's fonts, lines and polygons straight into its strip buffer. The picture is
// drawn four times, once for each strip of 16 rows, so everything outside the strip is left early. firmware/test/screens.sh compiles
// the same code on a computer and saves the screens as pictures.

#ifndef CANVAS_H
#define CANVAS_H

#include <stdint.h>
#include <string.h>
#include <clib/u8g2.h>

#include <avr/pgmspace.h>

#define FONT_SMALL u8g2_font_helvR08_tr         // 8 rows of capitals, 2 below
#define FONT_BOLD u8g2_font_helvB08_tr
#define FONT_TITLE u8g2_font_helvB10_tr
#define FONT_HEAD u8g2_font_helvR14_tr          // 14 rows, thin: the one word a screen is about
#define FONT_TINY u8g2_font_5x7_tr
#define FONT_BIG u8g2_font_logisoso24_tn
#define FONT_HUGE u8g2_font_logisoso32_tn

struct Spot { int16_t x, y; };

class Canvas {
public:
    explicit Canvas(u8g2_t* screen) : g(screen) {}
    u8g2_t* const g;

    int16_t top() const { return g->pixel_curr_row; }
    int16_t bottom() const { return g->pixel_curr_row + g->pixel_buf_height; }     // the first row below
    bool sees(int16_t from, int16_t to) const { return to >= top() && from < bottom(); }
    void color(uint8_t c) { _color = c; u8g2_SetDrawColor(g, c); }

    // `y` is the line the letters stand on. The texts named _P are in flash.
    void text(int16_t x, int16_t y, const uint8_t* font, const char* words);
    void text_P(int16_t x, int16_t y, const uint8_t* font, const char* words);
    void middle(int16_t x, int16_t y, const uint8_t* font, const char* words);
    void middle_P(int16_t x, int16_t y, const uint8_t* font, const char* words);
    void right(int16_t x, int16_t y, const uint8_t* font, const char* words);
    int16_t width(const uint8_t* font, const char* words);

    void dot(int16_t x, int16_t y);
    void line(int16_t x0, int16_t y0, int16_t x1, int16_t y1, uint16_t dashes = 0xffff);
    void quad(const Spot corners[4]);           // filled, corners in order round it
    void box(int16_t x, int16_t y, int16_t w, int16_t h);
    void frame(int16_t x, int16_t y, int16_t w, int16_t h, uint8_t round = 0);
    void disc(int16_t x, int16_t y, int16_t radius);
    void circle(int16_t x, int16_t y, int16_t radius);
    void picture(int16_t x, int16_t y, uint8_t w, uint8_t h, const uint8_t* bits, uint8_t times = 1);  // XBM, in flash

    void bytes(int16_t x, int16_t y, const uint8_t* dots, uint8_t count);      // from memory, one row; x a multiple of 8

private:
    uint8_t _color = 1;
    void row(int16_t y, int16_t from, int16_t to);
};

#endif
