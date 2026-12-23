#include "canvas.h"

static const uint8_t LONGEST = 30;

extern "C" const uint8_t* u8g2_font_get_glyph_data(u8g2_t* u8g2, uint16_t encoding);

// The letters are kept as runs of empty and set dots, in numbers of a few bits each (U8g2's font format). U8g2's own
// drawing takes about 1 ms a letter on the board; this one, which only knows upright letters, about a fifth of that.
struct Runs {
    const uint8_t* at;
    uint8_t from;
    uint8_t take(uint8_t count) {
        uint8_t value = pgm_read_byte(at) >> from;
        from += count;
        if (from >= 8) {
            at++;
            from -= 8;
            if (from) value |= pgm_read_byte(at) << (count - from);
        }
        return value & ((1 << count) - 1);
    }
    int8_t take_signed(uint8_t count) { return (int8_t)take(count) - (1 << (count - 1)); }
};

void Canvas::text(int16_t x, int16_t y, const uint8_t* font, const char* words) {
    if (!sees(y - 34, y + 4)) return;                   // no letter is higher; the font says how high it really is
    u8g2_SetFont(g, font);
    if (!sees(y - g->font_info.max_char_height, y + 4)) return;
    const u8g2_font_info_t& f = g->font_info;
    for (; *words; words++) {
        const uint8_t* data = u8g2_font_get_glyph_data(g, (uint8_t)*words);
        if (!data) continue;
        Runs runs = {data, 0};
        uint8_t w = runs.take(f.bits_per_char_width), h = runs.take(f.bits_per_char_height);
        int16_t left = x + runs.take_signed(f.bits_per_char_x);
        int16_t high = y - h - runs.take_signed(f.bits_per_char_y);
        x += runs.take_signed(f.bits_per_delta_x);
        if (!w || !sees(high, high + h - 1)) continue;
        uint8_t across = 0, down = 0;
        while (down < h && high + down < bottom()) {
            uint8_t empty = runs.take(f.bits_per_0), set = runs.take(f.bits_per_1);
            do {
                for (across += empty; across >= w; down++) across -= w;
                for (uint8_t left_over = set; left_over;) {
                    uint8_t run = w - across < left_over ? w - across : left_over;
                    row(high + down, left + across, left + across + run - 1);
                    left_over -= run;
                    across += run;
                    if (across == w) { across = 0; down++; }
                }
            } while (runs.take(1));
        }
    }
}

int16_t Canvas::width(const uint8_t* font, const char* words) {
    u8g2_SetFont(g, font);
    return u8g2_GetStrWidth(g, words);
}

void Canvas::text_P(int16_t x, int16_t y, const uint8_t* font, const char* words) {
    if (!sees(y - 34, y + 4)) return;
    char copy[LONGEST + 1];
    strncpy_P(copy, words, LONGEST);
    copy[LONGEST] = 0;
    text(x, y, font, copy);
}

void Canvas::middle(int16_t x, int16_t y, const uint8_t* font, const char* words) {
    if (sees(y - 34, y + 4)) text(x - width(font, words) / 2, y, font, words);
}

void Canvas::middle_P(int16_t x, int16_t y, const uint8_t* font, const char* words) {
    if (!sees(y - 34, y + 4)) return;
    char copy[LONGEST + 1];
    strncpy_P(copy, words, LONGEST);
    copy[LONGEST] = 0;
    middle(x, y, font, copy);
}

void Canvas::right(int16_t x, int16_t y, const uint8_t* font, const char* words) {
    if (sees(y - 34, y + 4)) text(x - width(font, words), y, font, words);
}

void Canvas::dot(int16_t x, int16_t y) {
    if (x < 0 || x > 127 || y < top() || y >= bottom()) return;
    uint8_t* at = g->tile_buf_ptr + (uint16_t)(y - top()) * 16 + (x >> 3);
    uint8_t bit = 0x80 >> (x & 7);
    if (_color == 1) *at |= bit; else if (_color == 0) *at &= ~bit; else *at ^= bit;
}

// `dashes` is walked bit by bit along the line: 0xffff is unbroken, 0x1111 dotted.
void Canvas::line(int16_t x0, int16_t y0, int16_t x1, int16_t y1, uint16_t dashes) {
    int16_t low = y0 < y1 ? y0 : y1, high = y0 < y1 ? y1 : y0;
    if (!sees(low, high)) return;
    int16_t dx = x1 - x0, dy = y1 - y0;
    int8_t sx = dx < 0 ? -1 : 1, sy = dy < 0 ? -1 : 1;
    if (dx < 0) dx = -dx;
    if (dy < 0) dy = -dy;
    int16_t error = (dx > dy ? dx : -dy) / 2;
    for (;;) {
        if (dashes & 1) dot(x0, y0);
        dashes = dashes >> 1 | dashes << 15;
        if (x0 == x1 && y0 == y1) return;
        int16_t e = error;
        if (e > -dx) { error -= dy; x0 += sx; }
        if (e < dy) { error += dx; y0 += sy; }
    }
}

void Canvas::row(int16_t y, int16_t from, int16_t to) {
    if (from < 0) from = 0;
    if (to > 127) to = 127;
    if (from > to || y < top() || y >= bottom()) return;
    uint8_t* line = g->tile_buf_ptr + (uint16_t)(y - top()) * 16;
    uint8_t a = from >> 3, b = to >> 3, first = 0xff >> (from & 7), last = 0xff << (7 - (to & 7));
    if (a == b) { first &= last; last = 0; }
    for (uint8_t i = a; i <= b; i++) {
        uint8_t bits = i == a ? first : i == b ? last : 0xff;
        if (_color == 1) line[i] |= bits; else if (_color == 0) line[i] &= ~bits; else line[i] ^= bits;
    }
}

void Canvas::quad(const Spot corners[4]) {
    int16_t low = corners[0].y, high = low;
    for (uint8_t i = 1; i < 4; i++) {
        if (corners[i].y < low) low = corners[i].y;
        if (corners[i].y > high) high = corners[i].y;
    }
    if (low < top()) low = top();
    if (high >= bottom()) high = bottom() - 1;
    if (low > high) return;
    int32_t at[4], slope[4];                            // where each side is on the row, and its change from row to row, in 1/256
    for (uint8_t i = 0; i < 4; i++) {
        const Spot &a = corners[i], &b = corners[(i + 1) & 3];
        slope[i] = a.y == b.y ? 0 : (int32_t)(b.x - a.x) * 256 / (b.y - a.y);
        at[i] = (int32_t)a.x * 256 + slope[i] * (low - a.y) + 128;
    }
    for (int16_t y = low; y <= high; y++) {
        int16_t from = 999, to = -999;
        for (uint8_t i = 0; i < 4; i++) {
            const Spot &a = corners[i], &b = corners[(i + 1) & 3];
            int16_t x = at[i] >> 8;
            at[i] += slope[i];
            if (a.y == b.y) {
                if (a.y != y) continue;
                if (a.x < from) from = a.x;
                if (a.x > to) to = a.x;
                x = b.x;
            } else if ((y < a.y && y < b.y) || (y > a.y && y > b.y)) continue;
            if (x < from) from = x;
            if (x > to) to = x;
        }
        row(y, from, to);
    }
}

void Canvas::box(int16_t x, int16_t y, int16_t w, int16_t h) {
    int16_t from = y < top() ? top() : y, to = y + h < bottom() ? y + h : bottom();
    for (; from < to; from++) row(from, x, x + w - 1);
}

void Canvas::frame(int16_t x, int16_t y, int16_t w, int16_t h, uint8_t round) {
    row(y, x + round, x + w - 1 - round);
    row(y + h - 1, x + round, x + w - 1 - round);
    int16_t from = y + round, to = y + h - 1 - round;
    if (from < top()) from = top();
    for (; from <= to && from < bottom(); from++) { dot(x, from); dot(x + w - 1, from); }
    if (round > 1) { dot(x + 1, y + 1); dot(x + w - 2, y + 1); dot(x + 1, y + h - 2); dot(x + w - 2, y + h - 2); }
}

void Canvas::disc(int16_t x, int16_t y, int16_t radius) {
    if (sees(y - radius, y + radius)) u8g2_DrawDisc(g, x, y, radius, U8G2_DRAW_ALL);
}

void Canvas::circle(int16_t x, int16_t y, int16_t radius) {
    if (sees(y - radius, y + radius)) u8g2_DrawCircle(g, x, y, radius, U8G2_DRAW_ALL);
}

void Canvas::picture(int16_t x, int16_t y, uint8_t w, uint8_t h, const uint8_t* bits, uint8_t times) {
    if (!sees(y, y + h * times - 1)) return;
    uint8_t across = (w + 7) >> 3;
    for (uint8_t j = 0; j < h; j++) {
        int16_t place = y + j * times;
        if (!sees(place, place + times - 1)) continue;
        for (uint8_t i = 0; i < w; i++) {
            if (!(pgm_read_byte(bits + j * across + (i >> 3)) >> (i & 7) & 1)) continue;
            for (uint8_t k = 0; k < times; k++) row(place + k, x + i * times, x + i * times + times - 1);
        }
    }
}

void Canvas::bytes(int16_t x, int16_t y, const uint8_t* dots, uint8_t count) {
    if (y < top() || y >= bottom()) return;
    uint8_t* at = g->tile_buf_ptr + (uint16_t)(y - top()) * 16 + (x >> 3);
    while (count--) *at++ |= *dots++;
}
