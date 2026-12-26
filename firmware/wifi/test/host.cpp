// The service of the ESP8266 on this computer: host <tcp port> <fd of the plotter's line> <file>. The servos say what they do.
#include <chrono>
#include <csignal>
#include <cstdlib>
#include <fcntl.h>
#include <netinet/in.h>
#include <poll.h>
#include <sys/socket.h>
#include <thread>
#include <unistd.h>
#include "../src/service.h"

int door;
Service* service;
double clockNow() { return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count(); }

struct Visitor : Guest {
    int fd;
    explicit Visitor(int fd) : fd(fd) { fcntl(fd, F_SETFL, O_NONBLOCK); }
    ~Visitor() override { close(fd); }
    int read(char* to, int most) override {
        const int n = ::read(fd, to, most);
        return n > 0 ? n : n < 0 && errno == EAGAIN ? 0 : -1;
    }
    bool write(const std::string& s) override { return ::write(fd, s.data(), s.size()) == (ssize_t)s.size(); }
};
void attend() {
    if (!service->full()) { const int fd = accept(door, nullptr, nullptr); if (fd >= 0) service->welcome(std::unique_ptr<Guest>(new Visitor(fd))); }
    service->tick();
}
void breathe(int ms) {
    const double until = clockNow() + ms / 1000.0;
    do { attend(); std::this_thread::sleep_for(std::chrono::milliseconds(1)); } while (clockNow() < until);
}
struct Line : Port {
    int fd; std::string rest;
    void write(const std::string& s) override { (void)!::write(fd, s.data(), s.size()); }
    std::string readLine() override {
        size_t end;
        const double until = clockNow() + 0.1;
        while ((end = rest.find('\n')) == std::string::npos) {
            attend();
            pollfd p{fd, POLLIN, 0};
            char some[512];
            const int n = poll(&p, 1, 1) > 0 ? read(fd, some, sizeof some) : 0;
            if (n > 0) rest.append(some, n);
            else if (clockNow() > until) return "";
        }
        std::string out = rest.substr(0, end); rest.erase(0, end + 1);
        while (!out.empty() && out.back() == '\r') out.pop_back();
        return out;
    }
};
struct Told : Motors {
    void say(const char* what, float v) { printf("%s %.2f\n", what, v); fflush(stdout); }
    void press(float d) override { say("press", d); }
    void roll(float s) override { say("roll", s); }
    void sweep(float d) override { say("sweep", d); }
    void rest() override { say("rest", 0); }
};
struct Paper : Shelf {
    const char* name; FILE* file = nullptr;
    bool begin() override { return (file = fopen(name, "w")); }
    bool put(const char* b, int n) override { return (int)fwrite(b, 1, n, file) == n; }
    bool end() override { const bool ok = !fclose(file); file = nullptr; return ok; }
    bool open() override { return (file = fopen(name, "r")); }
    void close() override { if (file) fclose(file); file = nullptr; }
    bool line(std::string& out) override {
        out.clear();
        int c = fgetc(file);
        if (c == EOF) return false;
        for (; c != EOF && c != '\n'; c = fgetc(file)) out += (char)c;
        return true;
    }
};
int main(int, char** given) {
    signal(SIGPIPE, SIG_IGN);
    door = socket(AF_INET, SOCK_STREAM, 0);
    const int yes = 1;
    setsockopt(door, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof yes);
    sockaddr_in at{};
    at.sin_family = AF_INET; at.sin_port = htons(atoi(given[1])); at.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (bind(door, (sockaddr*)&at, sizeof at) || listen(door, 4)) return 1;
    fcntl(door, F_SETFL, O_NONBLOCK);
    Line line; line.fd = atoi(given[2]);
    Told motors; Paper paper; paper.name = given[3];
    Service all(line, motors, paper, "0123456789abcdef");
    service = &all;
    while (true) { attend(); service->loop(); std::this_thread::sleep_for(std::chrono::milliseconds(1)); }
}
