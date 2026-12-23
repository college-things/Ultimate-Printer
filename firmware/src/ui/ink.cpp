#include "ink.h"

void Ink::line(float x0, float y0, float x1, float y1) {
    int8_t x = column(x0), y = row(y0), ex = column(x1), ey = row(y1);
    _x = ex; _y = ey;
    int8_t dx = ex - x, dy = ey - y, sx = dx < 0 ? -1 : 1, sy = dy < 0 ? -1 : 1;
    if (dx < 0) dx = -dx;
    if (dy < 0) dy = -dy;
    int8_t error = (dx > dy ? dx : -dy) / 2;
    for (;;) {
        _dots[(uint8_t)y][(uint8_t)x >> 3] |= 0x80 >> (x & 7);
        if (x == ex && y == ey) return;
        int8_t e = error;
        if (e > -dx) { error -= dy; x += sx; }
        if (e < dy) { error += dx; y += sy; }
    }
}
