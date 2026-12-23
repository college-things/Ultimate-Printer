// The display itself: an ST7920 on three wires, switched by hand. A picture is made in small pieces, one for each pass of
// the main loop, so that commands are read and moves planned in between:
//   - painting one strip of 16 rows into memory, or a part of it, or
//   - sending one row of 128 dots, about 0.35 ms. A row that is the same as last time is not sent.
// No interrupt is ever held off: nothing else uses these pins' ports from an interrupt.

#ifndef LCD_H
#define LCD_H

#include <Arduino.h>
#include "view.h"

class Lcd {
public:
    void begin();
    void start(const View& view) { _view = &view; _strip = _part = 0; _row = PAINT; }   // a new picture; `view` must live until it is done
    bool busy() const { return _view; }
    void piece();                               // the next small piece of it
    void whole(const View& view) { start(view); while (busy()) piece(); }
    void bar(uint8_t from, uint8_t wide);       // straight to rows 58 to 62, one row a call: while the motors are stepped by hand

private:
    static const uint8_t PAINT = 255;
    static const uint8_t RENEWED = 4;           // rows sent anew with each picture even if they look the same: a disturbed display heals
    void send(uint8_t row, const uint8_t* dots);
    void settle();

    const View* _view = nullptr;
    uint8_t _strip = 0, _part = 0, _row = PAINT, _renew = 0, _bar_row = 0;
    uint16_t _sum[64];
    bool _known = false;                        // the sums say what the display shows
};

extern Lcd lcd;

#endif
