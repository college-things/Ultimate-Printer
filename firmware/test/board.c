// Runs the built firmware instruction by instruction in simavr: a computer on the serial line, switches, motors, the
// button and the display are played by this file. It says how long things took on the board and saves what the display
// shows. Built and run by firmware/test/board.sh, which needs
// the sources of simavr (github.com/buserror/simavr).
//
//   board firmware.bin symbols.txt < script
//
// Script lines:  send <line>            waits for its ok           raw <line>      does not wait
//                stream <file> [n]      n lines on the way at once (6), as writemachine/legacy.py does
//                run <ms>               time passes                press <delay ms> <held ms>   the button
//                turn <detents>         the knob                   shot <file.pgm> the display
//                clear / stats <name>   measure from here / print  latency <us>    the computer's answer time
//                expect <text>          fails unless a reply since the last `clear` contains it
//                still <name>           remembers where the motors are; `moved <name>` prints how far they went since,
//                                                `stayed <name>` also fails if they went at all
//                at <name>              where the motors are            count <n> <text>   fails unless replies hold it n times
//                replies / beep <name>  prints the replies / what the beeper did since the last `clear`
//                bounds <queue> <bytes> <stack>   fails if since `clear` the queue was shorter, or more bytes waited to be
//                                                read, or less stack was never touched
//                talk <fd>              the computer is whoever holds the other end of this socket, until it closes it
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <fcntl.h>
#include <unistd.h>
#include "avr_ioport.h"
#include "avr_uart.h"
#include "sim_avr.h"
#include "sim_interrupts.h"
#include "sim_irq.h"

#define HZ 16000000ULL
#define BYTE_CYCLES (HZ * 10 / 115200)
enum { VECTOR_STEP = 17, VECTOR_RX = 25 };

static avr_t* avr;
static uint32_t a_planner, a_head, a_rx_head, a_loop, a_stack_top;
static uint8_t screen[64][16];
static long steps[3] = {37440 - 800, 800, 2400};       // near the switches, so that homing is short
static const long HOME[3] = {37440, 0, 0};
static int dir[3];
static uint64_t last_step;

// --- the display: ST7920, serial, one bit at each rising clock ---
static int lcd_cs, lcd_data, lcd_bits, lcd_rs, lcd_have, lcd_x, lcd_y, lcd_half, lcd_nibbles;
static uint8_t lcd_byte, lcd_high;
static uint64_t lcd_fell, lcd_low = ~0ULL, lcd_told, lcd_setup = ~0ULL, lcd_last_clock, lcd_last_word, lcd_min_clock = ~0ULL, lcd_min_word = ~0ULL, lcd_words;
static void lcd_word(int rs, uint8_t v) {
    if (avr->cycle - lcd_last_word < lcd_min_word) lcd_min_word = avr->cycle - lcd_last_word;
    lcd_last_word = avr->cycle;
    lcd_words++;
    if (rs) {
        int row = lcd_y + (lcd_x >= 8 ? 32 : 0), column = (lcd_x & 7) * 2 + lcd_half;
        if (row < 64) screen[row][column] = v;
        if (lcd_half) lcd_x = (lcd_x + 1) & 15;
        lcd_half ^= 1;
    } else if (v & 0x80) {
        if (!lcd_have) { lcd_y = v & 0x3f; lcd_have = 1; } else { lcd_x = v & 15; lcd_half = 0; lcd_have = 0; }
    }
}
static void lcd_clock(avr_irq_t* irq, uint32_t value, void* p) {
    (void)irq; (void)p;
    if (!value) { lcd_fell = avr->cycle; return; }
    if (!lcd_cs) return;
    if (avr->cycle - lcd_fell < lcd_low) lcd_low = avr->cycle - lcd_fell;
    if (avr->cycle - lcd_told < lcd_setup) lcd_setup = avr->cycle - lcd_told;
    if (avr->cycle - lcd_last_clock < lcd_min_clock) lcd_min_clock = avr->cycle - lcd_last_clock;
    lcd_last_clock = avr->cycle;
    lcd_byte = lcd_byte << 1 | lcd_data;
    if (++lcd_bits < 8) return;
    lcd_bits = 0;
    if ((lcd_byte & 0xf8) == 0xf8) { lcd_rs = lcd_byte >> 1 & 1; lcd_nibbles = 0; return; }
    if (!lcd_nibbles) { lcd_high = lcd_byte; lcd_nibbles = 1; return; }
    lcd_nibbles = 0;
    lcd_word(lcd_rs, (lcd_high & 0xf0) | lcd_byte >> 4);
}
static void lcd_select(avr_irq_t* irq, uint32_t value, void* p) { (void)irq; (void)p; lcd_cs = value; lcd_bits = lcd_nibbles = 0; }
static void lcd_line(avr_irq_t* irq, uint32_t value, void* p) { (void)irq; (void)p; if (lcd_data != (int)value) lcd_told = avr->cycle; lcd_data = value; }

// --- pins read by the board ---
static void pin(char port, int bit, int level) {        // stronger than the board's pull-up, whenever that is switched on
    static uint8_t mask[16], value[16];
    int i = port - 'A';
    mask[i] |= 1 << bit;
    value[i] = (value[i] & ~(1 << bit)) | level << bit;
    avr_ioport_external_t outside = {.name = port, .mask = mask[i], .value = value[i]};
    avr_ioctl(avr, AVR_IOCTL_IOPORT_SET_EXTERNAL(port), &outside);
    avr_raise_irq(avr_io_getirq(avr, AVR_IOCTL_IOPORT_GETIRQ(port), bit), level);
}
static void switches(void) {
    pin('E', 5, steps[0] >= HOME[0]);       // X, optical, high when closed, at the right end
    pin('J', 1, steps[1] > HOME[1]);        // Y, button, low when closed
    pin('D', 3, steps[2] <= HOME[2]);       // Z, optical
}
static uint64_t step_count, high_since[3], shortest_pulse = ~0ULL;
static void on_step(avr_irq_t* irq, uint32_t value, void* p) {
    (void)irq;
    int axis = (int)(intptr_t)p;
    if (!value) { if (avr->cycle - high_since[axis] < shortest_pulse) shortest_pulse = avr->cycle - high_since[axis]; return; }
    high_since[axis] = avr->cycle;
    int up = axis == 0 ? !dir[0] : dir[axis];
    steps[axis] += up ? 1 : -1;
    step_count++;
    last_step = avr->cycle;
    if (steps[0] >= HOME[0] - 2 || steps[1] < 3 || steps[2] < 3) switches();
}
static void on_dir(avr_irq_t* irq, uint32_t value, void* p) { (void)irq; dir[(int)(intptr_t)p] = value; }

// --- the beeper ---
static uint64_t beep_rise, beep_edges, beep_first; static double beep_hz, beep_duty;
static void on_beep(avr_irq_t* irq, uint32_t value, void* p) {
    (void)irq; (void)p;
    static uint64_t fall;
    if (!value) { fall = avr->cycle; return; }
    if (beep_rise && avr->cycle - beep_rise < HZ / 50) { beep_hz = (double)HZ / (avr->cycle - beep_rise); beep_duty = (double)(fall - beep_rise) / (avr->cycle - beep_rise); }
    if (!beep_edges++) beep_first = avr->cycle;
    beep_rise = avr->cycle;
}

// --- how late the interrupts are ---
static uint64_t pending[2], worst[2], total[2], count[2];
static void on_pending(avr_irq_t* irq, uint32_t value, void* p) { (void)irq; int i = (int)(intptr_t)p; if (value) pending[i] = avr->cycle; }
static void on_running(avr_irq_t* irq, uint32_t value, void* p) {
    (void)irq;
    int i = (int)(intptr_t)p;
    if (!value) return;
    uint64_t late = avr->cycle - pending[i];
    if (late > worst[i]) worst[i] = late;
    total[i] += late; count[i]++;
}

// --- the computer ---
static char out[1 << 20]; static size_t out_from, out_to; static uint64_t out_next, out_ready;
static char line[4096], *log_text; static size_t line_length, log_length, log_size;
static int talk_fd = -1;
static int oks, errors, latency_us = 3000; static uint64_t last_ok;
static void on_uart(avr_irq_t* irq, uint32_t value, void* p) {
    (void)irq; (void)p;
    if (talk_fd >= 0) { char c = value; if (write(talk_fd, &c, 1) < 0) {} }
    if (log_length + 2 > log_size) log_text = realloc(log_text, log_size = log_size * 2 + 4096);
    log_text[log_length++] = value; log_text[log_length] = 0;
    if (value == '\r') return;
    if (value != '\n') { if (line_length < sizeof line - 1) line[line_length++] = value; return; }
    line[line_length] = 0; line_length = 0;
    if (!strcmp(line, "ok")) { oks++; last_ok = avr->cycle; }
    if (!strncmp(line, "error:", 6)) errors++;
}
static void type(const char* text) {
    if (out_from == out_to) { out_from = out_to = 0; out_ready = avr->cycle + (uint64_t)latency_us * (HZ / 1000000) / 2; }
    size_t n = strlen(text); memcpy(out + out_to, text, n); out_to += n; out[out_to++] = '\n';
}

// --- measuring ---
static uint32_t slow[64]; static int slow_count;           // passes over 2 ms, by whole milliseconds
static uint64_t since, loop_last, loop_worst, loops, rx_worst;
static int least_queue = 99, watch_queue; static long queue_histogram[17];
static uint16_t lowest_stack = 0xffff;
static uint64_t press_from, press_to;
static uint8_t* ram(uint32_t a) { return avr->data + (a & 0xffff); }
static int queued(void) { return (ram(a_head)[0] - ram(a_head)[1]) & 15; }
static void clear(void) {
    since = avr->cycle; loop_last = avr->cycle; loop_worst = loops = rx_worst = 0; least_queue = 99;
    memset(worst, 0, sizeof worst); memset(total, 0, sizeof total); memset(count, 0, sizeof count); memset(queue_histogram, 0, sizeof queue_histogram);
    memset(slow, 0, sizeof slow); slow_count = 0;
    log_length = 0; oks = errors = 0; step_count = 0; lcd_words = 0; lcd_min_clock = lcd_min_word = ~0ULL; shortest_pulse = ~0ULL;
    beep_edges = beep_first = 0;
    if (log_text) log_text[0] = 0;
}
static void step(void) {
    if (out_from < out_to && avr->cycle >= out_next && avr->cycle >= out_ready) {
        avr_raise_irq(avr_io_getirq(avr, AVR_IOCTL_UART_GETIRQ('0'), UART_IRQ_INPUT), (uint8_t)out[out_from++]);
        out_next = avr->cycle + BYTE_CYCLES;
    }
    if (press_to) {
        static int down;
        int now = avr->cycle >= press_from && avr->cycle < press_to;
        if (now != down) { down = now; pin('C', 2, !down); }
        if (avr->cycle >= press_to) press_to = 0;
    }
    int state = avr_run(avr);
    if (state == cpu_Done || state == cpu_Crashed) { printf("the board crashed at %x\n", avr->pc); exit(1); }
    uint16_t sp = avr->data[R_SPL] | avr->data[R_SPH] << 8;
    if (sp < lowest_stack && sp > 0x200) lowest_stack = sp;
    if (avr->pc == a_loop) {
        uint64_t took = avr->cycle - loop_last;
        if (took > loop_worst) loop_worst = took;
        loop_last = avr->cycle; loops++;
        int whole = took / (HZ / 1000); if (whole >= 2) { slow[whole > 63 ? 63 : whole]++; slow_count++; }
        if (watch_queue) { int q = queued(); queue_histogram[q]++; if (q < least_queue) least_queue = q; }
    }
}
static void run_until(uint64_t cycle) {
    while (avr->cycle < cycle) {
        step();
        unsigned f = (ram(a_rx_head)[0] - ram(a_rx_head)[1]) & 255;
        if (f > rx_worst) rx_worst = f;
    }
}
static double ms(uint64_t cycles) { return cycles / (HZ / 1000.0); }
static void run_ms(double t) { run_until(avr->cycle + (uint64_t)(t * HZ / 1000)); }
static void talk(int fd) {
    fcntl(fd, F_SETFL, O_NONBLOCK);
    talk_fd = fd;
    for (;;) {
        if (out_from == out_to) out_from = out_to = 0;
        ssize_t n = read(fd, out + out_to, sizeof out - out_to);
        if (n == 0) break;
        if (n > 0) out_to += n;
        run_until(avr->cycle + HZ / 2000);
    }
    talk_fd = -1;
}
static void wait_ok(int wanted, double most_ms) {
    uint64_t end = avr->cycle + (uint64_t)(most_ms * HZ / 1000);
    while (oks < wanted) { run_until(avr->cycle + 400); if (avr->cycle > end) { printf("NO ANSWER; replies so far:\n%s\n", log_text); exit(1); } }
}
static void stream(const char* path, int window) {
    FILE* f = fopen(path, "r"); char text[256]; if (!f) { perror(path); exit(1); }
    int sent = 0, start = oks, stopped = 0, before = errors; uint64_t began = avr->cycle, first = 0;
    while (fgets(text, sizeof text, f)) {
        text[strcspn(text, "\r\n")] = 0;
        if (!text[0] || text[0] == ';') continue;
        while (sent - (oks - start) >= window) {
            int had = oks; run_until(avr->cycle + 400);
            if (oks != had) run_until(last_ok + (uint64_t)latency_us * 8);     // the computer hears of it half the latency later
            if (avr->cycle - began > 3600 * HZ) { printf("STUCK\n"); exit(1); }
        }
        if (errors != before) { stopped = 1; break; }
        type(text); sent++;
        if (sent == 20) { watch_queue = 1; }
        if (!first) first = avr->cycle;
    }
    fclose(f);
    watch_queue = 0;
    wait_ok(start + sent, 600000);
    printf("streamed %s: %d lines, %d ok, %d errors, %.2f s%s\n", path, sent, oks - start, errors - before, ms(avr->cycle - began) / 1000, stopped ? ", broken off" : "");
}
static void shot(const char* path) {
    FILE* f = fopen(path, "wb"); int lit = 0; if (!f) { perror(path); exit(1); }
    fprintf(f, "P5\n128 64\n255\n");
    for (int y = 0; y < 64; y++) for (int x = 0; x < 128; x++) { int on = screen[y][x / 8] >> (7 - x % 8) & 1; lit += on; fputc(on ? 255 : 0, f); }
    fclose(f); printf("%s: %d pixels lit\n", path, lit);
}

// simavr's own file readers are left out: they need libelf.
const char* sim_default_mcu = "atmega2560";
int elf_read_firmware(const char* file, void* firmware) { (void)file; (void)firmware; return -1; }

static uint32_t symbol(const char* path, const char* name) {
    FILE* f = fopen(path, "r"); char text[512]; uint32_t found = 0; size_t n = strlen(name);
    while (f && fgets(text, sizeof text, f)) { char* s = strrchr(text, ' '); if (s && !strncmp(s + 1, name, n) && (s[1 + n] == '\n' || s[1 + n] == '.')) { found = strtoul(text, 0, 16); break; } }
    if (f) fclose(f);
    if (!found) printf("(symbol %s not found)\n", name);
    return found;
}

int main(int argc, char** argv) {
    if (argc < 3) return 2;
    avr = avr_make_mcu_by_name("atmega2560");
    avr_init(avr);
    avr->frequency = HZ; avr->log = LOG_NONE;
    FILE* f = fopen(argv[1], "rb"); size_t n = fread(avr->flash, 1, avr->flashend, f); fclose(f);
    avr->codeend = n;
    a_planner = symbol(argv[2], "planner"); a_loop = symbol(argv[2], "_ZN13SerialHandler17handleSerialInputEv");
    a_rx_head = symbol(argv[2], "Serial"); a_stack_top = symbol(argv[2], "_end");
    a_head = a_planner + 40 + 16 * 76;      // Planner: its limits, 16 blocks, _head, _tail
    a_rx_head += 25;                        // HardwareSerial: Print 4, Stream 8, six addresses, _written, then _rx_buffer_head, _tail
    uint32_t flags = 0;
    avr_ioctl(avr, AVR_IOCTL_UART_GET_FLAGS('0'), &flags); flags &= ~(AVR_UART_FLAG_STDIO | AVR_UART_FLAG_POLL_SLEEP);
    avr_ioctl(avr, AVR_IOCTL_UART_SET_FLAGS('0'), &flags);
    avr_irq_register_notify(avr_io_getirq(avr, AVR_IOCTL_UART_GETIRQ('0'), UART_IRQ_OUTPUT), on_uart, 0);
#define WATCH(port, bit, f, p) avr_irq_register_notify(avr_io_getirq(avr, AVR_IOCTL_IOPORT_GETIRQ(port), bit), f, (void*)(intptr_t)(p))
    WATCH('F', 0, on_step, 0); WATCH('F', 6, on_step, 1); WATCH('L', 3, on_step, 2);
    WATCH('F', 1, on_dir, 0); WATCH('F', 7, on_dir, 1); WATCH('L', 1, on_dir, 2);
    WATCH('A', 1, lcd_clock, 0); WATCH('H', 0, lcd_line, 0); WATCH('H', 1, lcd_select, 0); WATCH('C', 0, on_beep, 0);
    int vectors[2] = {VECTOR_STEP, VECTOR_RX};
    for (int i = 0; i < 2; i++) {
        avr_irq_t* q = avr_get_interrupt_irq(avr, vectors[i]);
        avr_irq_register_notify(q + AVR_INT_IRQ_PENDING, on_pending, (void*)(intptr_t)i);
        avr_irq_register_notify(q + AVR_INT_IRQ_RUNNING, on_running, (void*)(intptr_t)i);
    }
    switches(); pin('C', 2, 1); pin('C', 4, 1); pin('C', 6, 1); pin('L', 0, 1); pin('D', 2, 1);
    char text[512], a[256]; long kept[3] = {0}; int failed = 0;
    while (fgets(text, sizeof text, stdin)) {
        text[strcspn(text, "\n")] = 0;
        double u = 0, v = 0; int w = 6;
        if (!text[0] || text[0] == '#') continue;
        if (!strncmp(text, "send ", 5)) { int want = oks + 1; type(text + 5); wait_ok(want, 300000); }
        else if (!strncmp(text, "raw ", 4)) type(text + 4);
        else if (sscanf(text, "stream %255s %d", a, &w) >= 1) stream(a, w);
        else if (sscanf(text, "run %lf", &u) == 1) run_ms(u);
        else if (sscanf(text, "talk %d", &w) == 1) talk(w);
        else if (sscanf(text, "bounds %d %lf %lf", &w, &u, &v) == 3) {
            int stack = lowest_stack - (int)(a_stack_top & 0xffff), good = least_queue >= w && rx_worst <= u && stack >= v && lcd_low >= 5 && lcd_setup >= 4;
            if (!good) failed = 1;
            printf("%s: queue never below %d, at most %d bytes unread, %d bytes of stack never touched, display clock low for %.2f us, its data ready %.2f us before\n", good ? "yes" : "NO ", least_queue, (int)rx_worst, stack, lcd_low / 16.0, lcd_setup / 16.0);
        }
        else if (sscanf(text, "latency %d", &w) == 1) latency_us = w;
        else if (sscanf(text, "press %lf %lf", &u, &v) == 2) { press_from = avr->cycle + (uint64_t)(u * HZ / 1000); press_to = press_from + (uint64_t)(v * HZ / 1000); }
        else if (sscanf(text, "turn %d", &w) == 1) {
            for (int i = 0; i < abs(w); i++) { int p = w > 0 ? 4 : 6, q = w > 0 ? 6 : 4; pin('C', p, 0); run_ms(12); pin('C', q, 0); run_ms(12); pin('C', p, 1); run_ms(12); pin('C', q, 1); run_ms(12); }
        }
        else if (sscanf(text, "shot %255s", a) == 1) shot(a);
        else if (!strcmp(text, "clear")) clear();
        else if (!strncmp(text, "still", 5)) memcpy(kept, steps, sizeof kept);
        else if (!strncmp(text, "moved", 5)) printf("%s: X %+.3f Y %+.3f Z %+.3f mm\n", text, (steps[0] - kept[0]) / 160.0, (steps[1] - kept[1]) / 160.0, (steps[2] - kept[2]) / 800.0);
        else if (!strncmp(text, "stayed", 6)) { int good = !memcmp(kept, steps, sizeof kept); if (!good) failed = 1; printf("%s: %s\n", good ? "yes" : "NO ", text); }
        else if (!strncmp(text, "at", 2)) printf("%s: X %.3f Y %.3f Z %.3f mm\n", text, steps[0] / 160.0, steps[1] / 160.0, steps[2] / 800.0);
        else if (!strncmp(text, "expect ", 7)) { int ok = log_text && strstr(log_text, text + 7); if (!ok) { failed = 1; } printf("%s: %s\n", ok ? "yes" : "NO ", text + 7); }
        else if (!strncmp(text, "count ", 6)) { int want = 0, at = 0; sscanf(text + 6, "%d %n", &want, &at); int have = 0; for (char* s = log_text; s && (s = strstr(s, text + 6 + at)); s++) have++; if (have != want) failed = 1; printf("%s: %d times %s\n", have == want ? "yes" : "NO ", have, text + 6 + at); }
        else if (!strncmp(text, "replies", 7)) printf("--- replies\n%s---\n", log_text ? log_text : "");
        else if (!strncmp(text, "beep", 4)) printf("%s: %llu pulses, last %.0f Hz, %.1f%% high\n", text, (unsigned long long)beep_edges, beep_hz, 100 * beep_duty);
        else if (!strncmp(text, "stats", 5)) {
            printf("%s: %.2f s, %llu steps\n", text, ms(avr->cycle - since) / 1000, (unsigned long long)step_count);
            printf("  loop: %llu passes, mean %.2f ms, worst %.2f ms\n", (unsigned long long)loops, loops ? ms(avr->cycle - since) / loops : 0, ms(loop_worst));
            if (slow_count) { printf("  passes over 2 ms:"); for (int i = 2; i < 64; i++) if (slow[i]) printf(" %d ms:%u", i, slow[i]); printf("\n"); }
            printf("  step interrupt late: mean %.1f us, worst %.1f us; receive interrupt worst %.1f us (a byte takes 87)\n", count[0] ? total[0] / 16.0 / count[0] : 0, worst[0] / 16.0, worst[1] / 16.0);
            printf("  receive buffer: at most %llu of 255 bytes\n", (unsigned long long)rx_worst);
            if (least_queue < 99) { printf("  queue at each pass:"); for (int i = 0; i < 16; i++) printf(" %d:%ld", i, queue_histogram[i]); printf("\n"); }
            printf("  display: %llu words, shortest clock %.2f us, shortest word %.1f us; shortest step pulse %.2f us\n", (unsigned long long)lcd_words, lcd_min_clock / 16.0, lcd_min_word / 16.0, shortest_pulse / 16.0);
            printf("  stack: %d bytes never touched\n", lowest_stack - (int)(a_stack_top & 0xffff));
        }
        else { printf("not understood: %s\n", text); return 2; }
    }
    return failed;
}
