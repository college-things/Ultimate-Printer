#include "scene.h"
#include <math.h>

// Millimetres on the plate: x to the right, y from the far edge to the near one, z up.
static const float PLATE = 220, THICK = 13;                                 // a notebook of 60 sheets, a little thicker than life
static const float FOLD = 30, EDGE = 192, FAR = 8, NEAR = 212;
static const float STRAP_X[2] = {42, 172};
static const float STRAP_WIDE = 9;

// The eye is in front of the machine and looks down at the plate.
static Spot project(float x, float y, float z) {
    const float SINE = 0.42f, COSINE = 0.91f;                               // of the angle it looks down at
    float down = (y - 110) * SINE - z * COSINE, away = 520 - (y - 110) * COSINE - z * SINE;
    float scale = 188 / away;
    return {(int16_t)lroundf(64 + (x - 110) * scale), (int16_t)lroundf(30 + down * scale)};
}

static float ease(float t) { return t <= 0 ? 0 : t >= 1 ? 1 : t * t * (3 - 2 * t); }

void Scene::band(uint8_t which, float away) {
    Band& b = _bands[which];
    b.shown = away < 0.98f;
    if (!b.shown) return;
    float lift = 70 * away, x = STRAP_X[which] + (which ? 75 : -75) * away * away;
    const float Y[4] = {0, FAR, NEAR, PLATE}, Z[4] = {0, THICK, THICK, 0};
    for (uint8_t i = 0; i < 4; i++) {
        float z = Z[i] + lift * (i == 1 || i == 2 ? 1.0f : 0.75f);
        b.left[i] = project(x - STRAP_WIDE / 2, Y[i], z);
        b.right[i] = project(x + STRAP_WIDE / 2, Y[i], z);
    }
}

void Scene::prepare(uint32_t ms) {
    float t = (ms % LOOP_MS) / 1000.0f;
    _step = t < 2.2f ? STRAPS_OFF : t < 5.2f ? TURN : t < 7.2f ? STRAPS_ON : HANDS_OFF;
    for (uint8_t i = 0; i < 2; i++) {
        float off = ease((t - 0.7f - 0.45f * i) / 0.9f), on = ease((t - 5.3f - 0.45f * i) / 0.9f);
        band(i, off - on);
    }
    float turn = (t - 2.4f) / 2.5f;
    _turned = turn >= 1;
    _turning = turn > 0 && !_turned;
    if (!_turning) return;
    float x = FOLD, z = THICK, piece = (EDGE - FOLD) / PIECES;
    for (uint8_t i = 0; i <= PIECES; i++) {
        _back[i] = project(x, FAR, z);
        _front[i] = project(x, NEAR, z);
        // The free edge is lifted first, the part at the fold follows.
        float angle = (float)M_PI * ease(turn * 1.7f - 0.7f * (1 - (i + 0.5f) / PIECES));
        x += piece * cosf(angle);
        z += piece * 0.48f * sinf(angle);                // held lower than a stiff page would stand, to fit the display
    }
}

// Rows of writing, or the empty rulings, on a page given by its far and its near edge.
void Scene::lines(Canvas& c, const Spot* back, const Spot* front, uint8_t pieces, bool written) const {
    for (uint8_t row = 0; row < 7; row++) {
        // Equal steps on the page are smaller on the screen at its far side.
        static const uint8_t SHARE[7] PROGMEM = {24, 53, 84, 117, 152, 189, 229};
        int16_t share = pgm_read_byte(&SHARE[row]);
        for (uint8_t i = 0; i < pieces; i++) {
            if (row == 6 && written && i * 2 >= pieces) break;
            int16_t x0 = back[i].x + ((int32_t)(front[i].x - back[i].x) * share >> 8), y0 = back[i].y + ((int32_t)(front[i].y - back[i].y) * share >> 8);
            int16_t x1 = back[i + 1].x + ((int32_t)(front[i + 1].x - back[i + 1].x) * share >> 8);
            int16_t y1 = back[i + 1].y + ((int32_t)(front[i + 1].y - back[i + 1].y) * share >> 8);
            if (!written) { c.line(x0, y0, x1, y1, 0x1111); continue; }
            uint16_t word = 0xb6db >> (row & 3);
            c.line(x0, y0, x1, y1, word);
            c.line(x0, y0 - 1, x1, y1 - 1, ~word & (row & 1 ? 0xf7ef : 0xdfbd));
        }
    }
}

void Scene::draw(Canvas& c) const {
    // The plate and its front face.
    Spot a = project(0, 0, 0), b = project(PLATE, 0, 0), d = project(PLATE, PLATE, 0), e = project(0, PLATE, 0);
    c.line(a.x, a.y, b.x, b.y); c.line(b.x, b.y, d.x, d.y); c.line(d.x, d.y, e.x, e.y); c.line(e.x, e.y, a.x, a.y);
    c.line(e.x, e.y + 2, d.x, d.y + 2);
    // The notebook: a block with its page on top.
    Spot top[4] = {project(FOLD, FAR, THICK), project(EDGE, FAR, THICK), project(EDGE, NEAR, THICK), project(FOLD, NEAR, THICK)};
    Spot low[2] = {project(FOLD, NEAR, 0), project(EDGE, NEAR, 0)};
    c.color(0);
    c.quad(top);
    Spot side[4] = {top[3], top[2], low[1], low[0]};
    c.quad(side);
    c.color(1);
    for (uint8_t i = 0; i < 4; i++) c.line(top[i].x, top[i].y, top[(i + 1) & 3].x, top[(i + 1) & 3].y);
    c.line(top[3].x, top[3].y, low[0].x, low[0].y);
    c.line(top[2].x, top[2].y, low[1].x, low[1].y);
    c.line(low[0].x, low[0].y, low[1].x, low[1].y);
    c.line(low[0].x + 1, low[0].y - 2, low[1].x - 1, low[1].y - 2, 0x5555);         // the sheets
    Spot margin = {(int16_t)(top[0].x + 9), (int16_t)(top[3].x + 12)}, end = {(int16_t)(top[1].x - 8), (int16_t)(top[2].x - 11)};
    Spot far_side[2] = {{margin.x, top[0].y}, {end.x, top[1].y}}, near_side[2] = {{margin.y, top[3].y}, {end.y, top[2].y}};
    if (!_turning) lines(c, far_side, near_side, 1, !_turned);
    else lines(c, far_side, near_side, 1, false);

    if (_turning) {
        for (uint8_t i = 0; i < PIECES; i++) {
            Spot piece[4] = {_back[i], _back[i + 1], _front[i + 1], _front[i]};
            c.color(0);
            c.quad(piece);
            c.color(1);
            c.line(_back[i].x, _back[i].y, _back[i + 1].x, _back[i + 1].y);
            c.line(_front[i].x, _front[i].y, _front[i + 1].x, _front[i + 1].y);
        }
        c.line(_back[PIECES].x, _back[PIECES].y, _front[PIECES].x, _front[PIECES].y);
        c.line(_back[0].x, _back[0].y, _front[0].x, _front[0].y);
        if (_front[PIECES].x > _front[0].x + 34) lines(c, _back, _front, PIECES, true);     // its written side is still to be seen
    }
    for (uint8_t i = 0; i < 2; i++) {
        const Band& s = _bands[i];
        if (!s.shown) continue;
        for (uint8_t k = 0; k < 3; k++) {
            Spot piece[4] = {s.left[k], s.right[k], s.right[k + 1], s.left[k + 1]};
            c.color(1);
            c.quad(piece);
            c.color(0);
            c.line(s.left[k].x - 1, s.left[k].y, s.left[k + 1].x - 1, s.left[k + 1].y);
            c.line(s.right[k].x + 1, s.right[k].y, s.right[k + 1].x + 1, s.right[k + 1].y);
        }
        c.color(1);
    }
}
