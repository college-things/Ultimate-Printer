// The computer's side of the plotter's serial line, as in writemachine/legacy.py: numbered lines, five on the way at once,
// a damaged one sent again, the pen lifted after a stop or an error. Nothing here knows of Arduino, so that it can be
// tested on a computer (test/).
#pragma once
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <deque>
#include <functional>
#include <stdexcept>
#include <string>
#include <vector>

struct Port {
    virtual ~Port() = default;
    virtual void write(const std::string& bytes) = 0;
    // One line without its end; empty when none came within a tenth of a second or so. Answers the network meanwhile.
    virtual std::string readLine() = 0;
};

// Seconds since the start, and a pause in which the network is still answered. Each platform has its own.
double clockNow();
void breathe(int ms);

struct PlotterError : std::runtime_error { using runtime_error::runtime_error; };
struct Stopped : PlotterError { using PlotterError::PlotterError; };

class Link {
public:
    explicit Link(Port& port) : port(port) {}

    std::string penUp = "G1 Z3.00 F600";
    int repeats = 0;
    double replyTimeout = 150;

    // One command, and what came back before its `ok`.
    std::vector<std::string> send(const std::string& line) {
        port.write(line + "\n");
        std::vector<std::string> replies;
        const double started = now();
        while (true) {
            std::string text = port.readLine();
            if (text.empty()) {
                if (now() - started > replyTimeout) throw PlotterError("no answer to: " + line);
                continue;
            }
            if (text == "ok") {
                for (auto& said : replies) if (starts(said, "error:")) fail(line, said);
                return replies;
            }
            replies.push_back(text);
        }
    }

    // Runs a program. `next` gives its lines and says false at the end. On an error or a stop the pen is lifted first.
    void stream(const std::function<bool(std::string&)>& next, const std::function<void(int)>& progress, const bool& stop) {
        waiting.clear(); first = 1; stuck = 0; last = -1; merged = asked = false; repeats = 0;
        try {
            const auto [major, minor] = version();
            if (major < 2 || (major == 2 && minor < 1)) throw PlotterError("the plotter's board needs firmware 2.1 for Wi-Fi");
            const size_t z = penUp.find('Z');
            if (z == std::string::npos) throw PlotterError("no height to lift the pen to");
            send("M810 Z" + penUp.substr(z + 1, penUp.find(' ', z) - z - 1) + " S4");   // should this side go silent
            countFromZero();
            std::string line;
            int index = 0;
            while (next(line)) {
                check(stop);
                progress(index++);
                if (starts(line, "; pause")) {
                    while (!waiting.empty() || asked) answer(stop);
                    send("M400");
                    const double until = now() + atof(line.c_str() + 7);
                    while (now() < until) { check(stop); nap(20); }
                    continue;
                }
                if (line.empty() || line[0] == ';') continue;
                while (waiting.size() >= WINDOW || asked) answer(stop);
                put(first + (long)waiting.size(), line);
                waiting.push_back(line);
            }
            while (!waiting.empty() || asked) answer(stop);
            send("M400");
            send("M810 S0");
        } catch (...) {
            try {
                breakOff();
                send("M108");                 // after its own button the board refuses every move until it is told to go on
                send("G90");                  // the height to lift to is not a distance
                send(penUp);
                send("M810 S0");
            } catch (const std::exception&) {}
            throw;
        }
    }

    static std::string numbered(long number, const std::string& line) {
        const std::string body = "N" + std::to_string(number) + " " + line;
        uint32_t total = 0;
        for (unsigned char byte : body) total = (total * 31 + byte) & 0xFFFF;
        return body + "*" + std::to_string(total);
    }

    static double now() { return clockNow(); }
    static void nap(int ms) { breathe(ms); }
    static bool starts(const std::string& text, const char* with) { return text.rfind(with, 0) == 0; }

private:
    static constexpr size_t WINDOW = 5;       // the board keeps 8 lines, and its input holds 256 characters
    static constexpr long PROBE = 999999999;  // no program is that long

    Port& port;
    std::deque<std::string> waiting;
    long first = 1, last = -1;                // the number of the line that is answered next, and the one last asked for
    int stuck = 0;
    bool merged = false, asked = false;       // two lines reached the board as one; the board was asked what it waits for

    [[noreturn]] static void fail(const std::string& line, const std::string& said) {
        if (said.find("stopped by button") != std::string::npos) throw Stopped("stopped with the plotter's button");
        throw PlotterError(line + " -> " + said);
    }
    static void check(const bool& stop) { if (stop) throw Stopped("stopped"); }
    void put(long number, const std::string& line) { port.write(numbered(number, line) + "\n"); }

    std::pair<int, int> version() {
        for (auto& said : send("M115")) {
            const size_t at = said.find("FIRMWARE_VERSION:");
            int major = 0, minor = 0;
            if (at != std::string::npos && sscanf(said.c_str() + at + 17, "%d.%d", &major, &minor) == 2) return {major, minor};
        }
        return {0, 0};
    }

    void countFromZero() {
        for (int go = 0; go < 20; go++) {
            put(0, "M400");
            const double started = now();
            while (now() - started < 5) {
                const std::string text = port.readLine();
                if (text == "ok") return;
                if (starts(text, "resend:")) break;
                if (starts(text, "error:")) fail("M400", text);
            }
        }
        throw PlotterError("the line to the plotter is too bad: look at the wires");
    }

    std::string heard() {
        const std::string text = port.readLine();
        if (text.find("Incoming line too long") != std::string::npos) { merged = true; return ""; }
        if (merged && text == "ok") { merged = false; return ""; }
        if (starts(text, "error:")) fail(waiting.empty() ? "nothing" : waiting.front(), text);
        return text;
    }

    void taken() {
        if (waiting.empty()) throw PlotterError("the plotter answers more lines than it was sent");
        waiting.pop_front();
        first++;
    }

    static bool wants(const std::string& text, long& number) {
        if (!starts(text, "resend:") || text.size() < 8) return false;
        for (size_t i = 7; i < text.size(); i++) if (text[i] < '0' || text[i] > '9') return false;
        number = atol(text.c_str() + 7);
        return true;
    }

    void again(long wanted) {
        double quiet = now();
        while (first < wanted || now() - quiet < 0.3) {      // the lines under way are turned down one by one
            const std::string text = heard();
            long number;
            if (!text.empty()) quiet = now();
            if (text == "ok") taken();
            else if (wants(text, number)) wanted = std::max(wanted, std::min(number, first + (long)waiting.size()));
            else if (now() - quiet > replyTimeout) throw PlotterError("no answer to: " + (waiting.empty() ? "the last lines" : waiting.front()));
        }
        asked = false;
        if (waiting.empty()) return;                          // it has them all: it was only busy
        repeats++;
        stuck = first == last ? stuck + 1 : 0;
        last = first;
        if (stuck > 20) throw PlotterError("the line to the plotter is too bad: look at the wires");
        for (size_t i = 0; i < waiting.size(); i++) put(first + (long)i, waiting[i]);
    }

    void answer(const bool& stop) {
        const double started = now();
        double nudged = started;
        const long before = first;
        while (true) {
            const std::string text = heard();
            long number;
            if (text == "ok") return taken();
            if (starts(text, "resend:")) {
                if (wants(text, number)) {
                    again(std::min(number, first + (long)waiting.size()));
                    if (first > before || waiting.empty()) return;
                }
                nudged = now();
                continue;
            }
            check(stop);
            if (!text.empty()) continue;
            if (now() - nudged > (asked ? 10 : 2)) {          // a line may have been lost whole
                put(PROBE, "M400");
                asked = true; nudged = now();
            }
            if (now() - started > replyTimeout) throw PlotterError("no answer to: " + (waiting.empty() ? "the last lines" : waiting.front()));
        }
    }

    void breakOff() {                                         // the board brakes, forgets what is queued and keeps its place
        port.write("M410\n");
        waiting.push_back("M410");
        const double started = now();
        while (!waiting.empty() && now() - started < 10) if (port.readLine() == "ok") waiting.pop_front();
    }
};
