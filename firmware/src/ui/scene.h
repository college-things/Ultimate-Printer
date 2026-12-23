// The notebook on the bed, seen from where a person stands: straps off, the page turned, straps on, hands away.

#ifndef SCENE_H
#define SCENE_H

#include "canvas.h"

class Scene {
public:
    enum Step : uint8_t { STRAPS_OFF, TURN, STRAPS_ON, HANDS_OFF };
    static const uint16_t LOOP_MS = 9600;

    void prepare(uint32_t ms);                  // once for each picture: puts everything where it is at this moment
    void draw(Canvas& c) const;                 // for each strip
    Step step() const { return _step; }

private:
    static const uint8_t PIECES = 7;            // the turning page is a chain of so many flat pieces
    Step _step = STRAPS_OFF;
    bool _turning = false, _turned = false;
    Spot _back[PIECES + 1], _front[PIECES + 1]; // the turning page's far and near edge
    struct Band { bool shown; Spot left[4], right[4]; } _bands[2];
    void band(uint8_t which, float away);
    void lines(Canvas& c, const Spot* back, const Spot* front, uint8_t pieces, bool written) const;
};

#endif
