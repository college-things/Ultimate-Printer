// What the computer may ask for over Wi-Fi: one JSON object per line each way, as writemachine/daemon.py answers them.
// A program is stored here whole before its first line goes to the board, so a page does not need the Wi-Fi any more.
// There are no threads: whoever waits for the board or a servo calls `tick`, which answers "status" and "stop".
#pragma once
#include <ArduinoJson.h>
#include <cstdio>
#include <memory>
#include "link.h"
#include "turner.h"

struct Guest {                                // a connection; reading and writing never wait
    virtual ~Guest() = default;
    virtual int read(char* to, int most) = 0; // 0: nothing there yet; below 0: gone
    virtual bool write(const std::string& text) = 0;
};

struct Shelf {                                // where one program is kept
    virtual ~Shelf() = default;
    virtual bool begin() = 0;
    virtual bool put(const char* bytes, int count) = 0;
    virtual bool end() = 0;
    virtual bool open() = 0;                  // from its first line again
    virtual bool line(std::string& out) = 0;
    virtual void close() = 0;
};

class Service {
public:
    Service(Port& port, Motors& motors, Shelf& shelf, std::string key)
        : link(port), turner(motors, Link::nap), shelf(shelf), key(std::move(key)) {}
    std::function<void(const TurnSetup&)> keep = [](const TurnSetup&) {};
    std::function<void(JsonDocument&)> health = [](JsonDocument&) {};
    static constexpr size_t LONGEST = 4096, LARGEST = 800000, GUESTS = 3;
    Turner& pages() { return turner; }
    bool full() const { return guests.size() >= GUESTS; }
    void welcome(std::unique_ptr<Guest> guest) { guests.push_back({std::move(guest), "", Link::now()}); }

    // Reads what has come and answers one request at the most. Called again from within a request that takes long.
    void tick() {
        for (size_t i = 0; i < guests.size(); i++) {
            Visit& visit = guests[i];
            char some[128];
            int n = 0;
            while (visit.text.size() <= LONGEST && visit.text.find('\n') == std::string::npos && (n = visit.guest->read(some, sizeof some)) > 0) visit.text.append(some, n);
            const size_t end = visit.text.find('\n');
            if (end == std::string::npos) {
                if (n < 0 || visit.text.size() > LONGEST || Link::now() - visit.since > 10) guests.erase(guests.begin() + i--);
                continue;
            }
            Visit mine = std::move(visit);
            guests.erase(guests.begin() + i);
            const std::string text = mine.text.substr(0, end);
            mine.text.erase(0, end + 1);
            talk(mine, text);
            return;
        }
    }

    // The main loop: what may take minutes starts here and nowhere deeper.
    void loop() {
        tick();
        if (waits) { waits = false; run(); }
    }

private:
    struct Visit { std::unique_ptr<Guest> guest; std::string text; double since; };
    Link link;
    Turner turner;
    Shelf& shelf;
    const std::string key;
    std::vector<Visit> guests;
    bool stop = false;
    bool busy = false, waits = false, slept = false;
    int done = 0, total = 0;
    std::string state = "idle", error;
    double began = 0, took = 0;

    bool same(const char* given) const {      // takes as long whether the first letter is wrong or the last
        const std::string other = given ? given : "";
        unsigned char off = other.size() != key.size();
        for (size_t i = 0; i < key.size(); i++) off |= key[i] ^ (i < other.size() ? other[i] : 0);
        return !off;
    }

    void talk(Visit& visit, const std::string& text) {
        std::string out;
        {
            JsonDocument ask, reply;
            try {
                if (deserializeJson(ask, text)) throw std::runtime_error("not JSON");
                if (!same(ask["key"])) throw std::runtime_error("the key is wrong");
                answer(ask, reply, visit);
            } catch (const std::exception& e) { reply.clear(); reply["error"] = e.what(); }
            serializeJson(reply, out);
        }
        visit.guest->write(out + "\n");
    }

    void set(const char* what, const std::string& why = "") {
        state = what; error = why;
        if (std::string(what) != "writing" && began) took = Link::now() - began;
    }

    void answer(JsonDocument& ask, JsonDocument& reply, Visit& in) {
        const std::string what = ask["do"] | "";
        if (what == "status") {
            JsonObject job = reply["job"].to<JsonObject>();
            job["state"] = state;
            if (state != "idle") {
                job["line"] = done; job["percent"] = state == "done" ? 100 : total ? 100 * done / total : 0;
                job["repeats"] = link.repeats;
                job["seconds"] = state == "writing" ? Link::now() - began : took;
            }
            if (!error.empty()) job["error"] = error;
            reply["slept"] = slept; reply["turner"] = turner.setup.ready; health(reply);
            return;
        }
        if (what == "stop") { reply["stopping"] = busy; stop = true; return; }
        // Everything else needs the board or the paper for itself.
        if (busy) throw std::runtime_error("a job is running: wait or send stop");
        busy = true;
        struct Leave { bool& busy; bool stays = false; ~Leave() { if (!stays) busy = false; } } leave{busy};
        stop = false;
        if (what == "send") {
            JsonArray all = reply["replies"].to<JsonArray>();
            for (JsonVariant each : ask["lines"].as<JsonArray>()) {
                if (stop) throw std::runtime_error("stopped");
                const std::string command = each | "";
                JsonArray said = all.add<JsonArray>();
                for (auto& text : link.send(command)) {
                    if (text.find("auto-disabled") != std::string::npos) slept = true;
                    said.add(text);
                }
                if (Link::starts(command, "G28 Z") || (Link::starts(command, "G92 Z") && command.substr(command.size() - 2) == "S1")) slept = false;
            }
        } else if (what == "run") {
            store(in, ask["bytes"] | 0, ask["lines"] | 0, ask["sum"] | 0u);
            link.penUp = ask["pen_up"] | "";
            done = 0; began = Link::now();
            set("writing");
            waits = true;
            leave.stays = true;
            reply["started"] = true;
        } else if (what == "turn") {
            turner.turn(ask["attempt"] | 1, stop);
            reply["turned"] = true;           // the arm went over; whether a leaf went with it only the camera knows
        } else if (what == "turner") {        // numbers found by trying
            TurnSetup& s = turner.setup;
            JsonObject given = ask["set"].as<JsonObject>();
            TurnSetup next = s;
            next.up = given["up"] | s.up; next.touch = given["touch"] | s.touch; next.most = given["most"] | s.most;
            next.speed = given["speed"] | s.speed; next.rollS = given["roll_s"] | s.rollS; next.sweepS = given["sweep_s"] | s.sweepS;
            next.right = given["right"] | s.right; next.under = given["under"] | s.under; next.left = given["left"] | s.left;
            next.ready = given["ready"] | s.ready;
            for (float angle : {next.up, next.touch, next.most, next.right, next.under, next.left})
                if (!(angle >= 0 && angle <= 180)) throw std::runtime_error("an angle lies outside 0 to 180");
            if (!(next.speed >= -1 && next.speed <= 1) || !(next.rollS > 0 && next.rollS <= 5) || !(next.sweepS >= 0.5f && next.sweepS <= 10))
                throw std::runtime_error("a speed or a time lies outside what is allowed");
            if (!given.isNull()) { s = next; keep(s); }
            JsonObject now = reply["setup"].to<JsonObject>();
            now["up"] = s.up; now["touch"] = s.touch; now["most"] = s.most; now["speed"] = s.speed; now["roll_s"] = s.rollS;
            now["right"] = s.right; now["under"] = s.under; now["left"] = s.left; now["sweep_s"] = s.sweepS; now["ready"] = s.ready;
        } else throw std::runtime_error("unknown request " + what);
    }

    // The program follows the request as plain text. Its sum makes sure that all of it came.
    void store(Visit& in, size_t bytes, int lines, uint32_t sum) {
        if (!bytes || bytes > LARGEST) throw std::runtime_error("the program is empty or too long");
        if (!shelf.begin()) throw std::runtime_error("no room for the program");
        uint32_t seen = 0; size_t got = 0; bool kept = true;
        char some[512];
        double heard = Link::now();
        while (got < bytes) {
            int n;
            if (!in.text.empty()) {
                n = std::min({bytes - got, in.text.size(), sizeof some});
                std::copy(in.text.begin(), in.text.begin() + n, some);
                in.text.erase(0, n);
            } else n = in.guest->read(some, std::min(bytes - got, sizeof some));
            if (n < 0 || (!n && Link::now() - heard > 10)) break;
            if (!n) { Link::nap(1); continue; }
            heard = Link::now();
            for (int i = 0; i < n; i++) seen = seen * 31 + (unsigned char)some[i];
            kept = kept && shelf.put(some, n);
            got += n;
        }
        kept = shelf.end() && kept;
        if (got < bytes || seen != sum) throw std::runtime_error("the program did not arrive whole: send it again");
        if (!kept) throw std::runtime_error("no room for the program");
        total = lines;
    }

    void run() {
        std::string how = "done", why;
        try {
            if (!shelf.open()) throw PlotterError("the program is gone");
            link.stream([&](std::string& out) { return shelf.line(out); }, [&](int i) { done = i; }, stop);
        } catch (const Stopped&) { how = "stopped";
        } catch (const std::exception& e) { how = "failed"; why = e.what(); }
        shelf.close();
        set(how.c_str(), why);
        busy = false;
    }
};
