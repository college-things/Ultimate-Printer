// The page in small: where the pen has been down since the page began, one dot for 4 mm.

#ifndef INK_H
#define INK_H

#include <stdint.h>
#include <string.h>

class Ink {
public:
    static const uint8_t ACROSS = 56, DOWN = 48;      // 224 x 192 mm of the plate, from X 10 on
    void clear() { memset(_dots, 0, sizeof _dots); }
    void line(float x0, float y0, float x1, float y1);          // machine millimetres
    void move(float x, float y) { _x = column(x); _y = row(y); }
    bool at(uint8_t x, uint8_t y) const { return _dots[y][x >> 3] & 0x80 >> (x & 7); }
    const uint8_t* line_of(uint8_t y) const { return _dots[y]; }
    uint8_t pen_x() const { return _x; }
    uint8_t pen_y() const { return _y; }

private:
    static uint8_t place(float mm, uint8_t most) { return mm <= 0 ? 0 : mm >= 4.0f * most ? most - 1 : (uint8_t)(mm * 0.25f); }
    static uint8_t column(float x) { return place(x - 10, ACROSS); }
    static uint8_t row(float y) { return place(y, DOWN); }
    uint8_t _dots[DOWN][ACROSS / 8];
    uint8_t _x = 0, _y = 0;
};

#endif
