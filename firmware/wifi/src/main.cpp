// Wi-Fi and page turner for the plotter, on an ESP8266. Wiring and first start: README.md in this folder.
#include <Arduino.h>
#include <ArduinoJson.h>
#include <ESP8266WebServer.h>
#include <ESP8266WiFi.h>
#include <ESP8266mDNS.h>
#include <LittleFS.h>
#include <Servo.h>
#include "service.h"

// To the board goes D4, from it comes D7. USB keeps its own pins, D4 idles high as the start of the ESP needs it.
constexpr int PRESS = 5, ROLL = 4, SWEEP = 14, FORGET = 0;       // D1, D2, D5 and the FLASH button
constexpr int DOOR = 8771;
#ifdef BENCH
#define TO_BOARD Serial
#else
#define TO_BOARD Serial1
#endif

WiFiServer door(DOOR);
Service* service = nullptr;
void attend();                               // the network, from wherever something is waited for

double clockNow() { return micros64() / 1e6; }
void breathe(int ms) {
    const uint32_t began = millis();
    do { attend(); delay(1); } while (millis() - began < (uint32_t)ms);
}

struct BoardPort : Port {
    std::string rest;
    void write(const std::string& bytes) override { TO_BOARD.write((const uint8_t*)bytes.data(), bytes.size()); }
    std::string readLine() override {
        const uint32_t began = millis();
        do {
            while (Serial.available()) {
                const char c = Serial.read();
                if (c == '\n') { std::string line; line.swap(rest); if (!line.empty()) return line; }
                else if (c != '\r' && rest.size() < 200) rest += c;
            }
            attend();
            delay(1);
        } while (millis() - began < 100);
        return "";
    }
} board;

struct Servos : Motors {
    Servo lever, roller, arm;
    static void go(Servo& servo, int pin, float us) {
        if (!servo.attached()) servo.attach(pin, 500, 2500, (int)us);
        servo.writeMicroseconds((int)us);
    }
    static float at(float degrees) { return 500 + constrain(degrees, 0.f, 180.f) * 2000 / 180; }
    void press(float d) override { go(lever, PRESS, at(d)); }
    void roll(float speed) override { if (speed == 0) roller.detach(); else go(roller, ROLL, 1500 + constrain(speed, -1.f, 1.f) * 500); }
    void sweep(float d) override { go(arm, SWEEP, at(d)); }
    void rest() override { lever.detach(); roller.detach(); arm.detach(); }
} servos;

struct WifiGuest : Guest {
    WiFiClient line;
    explicit WifiGuest(const WiFiClient& c) : line(c) { line.setNoDelay(true); line.setTimeout(3000); }
    ~WifiGuest() override { line.stop(); }
    int read(char* to, int most) override {
        const int there = line.available();
        if (there > 0) return line.read((uint8_t*)to, std::min(there, most));
        return line.connected() ? 0 : -1;
    }
    bool write(const std::string& text) override { return line.write(text.data(), text.size()) == text.size() && line.flush(1000); }
};

struct FlashShelf : Shelf {
    File file;
    bool begin() override { LittleFS.remove("/page"); file = LittleFS.open("/page", "w"); return file; }
    bool put(const char* bytes, int count) override { return file.write((const uint8_t*)bytes, count) == (size_t)count; }
    bool end() override { file.close(); return true; }
    bool open() override { file = LittleFS.open("/page", "r"); return file; }
    void close() override { file.close(); }
    bool line(std::string& out) override {
        out.clear();
        if (!file.available()) return false;
        for (int c; (c = file.read()) >= 0 && c != '\n';) out += (char)c;
        return true;
    }
} shelf;

void attend() {
    if (!service) return;
    if (!service->full()) {
        WiFiClient guest = door.accept();
        if (guest) service->welcome(std::unique_ptr<Guest>(new WifiGuest(guest)));
    }
    service->tick();
    MDNS.update();
}

String readFile(const char* name) { File f = LittleFS.open(name, "r"); return f ? f.readString() : String(); }
void writeFile(const char* name, const String& text) { File f = LittleFS.open(name, "w"); f.print(text); f.close(); }

[[noreturn]] void setup_page(const String& key) {   // a network of its own with a page that asks for the house's Wi-Fi
    ESP8266WebServer web(80);
    WiFi.mode(WIFI_AP);
    WiFi.softAP("Plotter-setup", key);
    web.on("/", HTTP_GET, [&] {
        web.send(200, "text/html; charset=utf-8",
                 "<meta name=viewport content='width=device-width'><title>Plotter</title><body style='font:18px sans-serif;max-width:22em;margin:2em auto'>"
                 "<h2>Wi-Fi для плоттера</h2><form method=post><p>Сеть (2,4 ГГц)<br><input name=s maxlength=32 required style='font:inherit;width:100%'>"
                 "<p>Пароль<br><input name=p type=password maxlength=63 style='font:inherit;width:100%'><p><button style='font:inherit'>Сохранить</button></form>");
    });
    web.on("/", HTTP_POST, [&] {
        writeFile("/ssid", web.arg("s")); writeFile("/pass", web.arg("p"));
        web.send(200, "text/plain; charset=utf-8", "Сохранено. Плата перезапускается.");
        delay(800);
        ESP.restart();
    });
    web.begin();
    for (uint32_t said = 0;; delay(2)) {
        web.handleClient();
        if (!said || millis() - said > 5000) {
            said = millis();
            Serial.printf("Join the Wi-Fi \"Plotter-setup\", password %s, and open http://192.168.4.1\n", key.c_str());
        }
    }
}

void setup() {
    Serial.setRxBufferSize(1024);
    Serial.begin(115200);
    Serial.println();
    pinMode(FORGET, INPUT_PULLUP);
    WiFi.persistent(false);
    if (!LittleFS.begin()) Serial.println("the flash could not be formatted");
    String key = readFile("/key");
    if (key.length() != 16) {
        char made[17];
        WiFi.mode(WIFI_STA);                 // the radio gives the random numbers their noise
        delay(100);
        snprintf(made, sizeof made, "%08x%08x", (unsigned)ESP.random(), (unsigned)ESP.random());
        key = made;
        writeFile("/key", key);
    }
    const String ssid = readFile("/ssid");
    if (ssid.isEmpty()) setup_page(key);
    WiFi.mode(WIFI_STA);
    WiFi.setSleepMode(WIFI_NONE_SLEEP);      // answers at once instead of every tenth of a second
    WiFi.setAutoReconnect(true);
    WiFi.hostname("plotter");
    WiFi.begin(ssid, readFile("/pass"));
    for (int i = 0; i < 200 && !WiFi.isConnected(); i++) delay(100);
    if (WiFi.isConnected()) Serial.printf("On Wi-Fi as %s (plotter.local). Key for the Mac: %s\n", WiFi.localIP().toString().c_str(), key.c_str());
    else Serial.println("No Wi-Fi yet; it goes on trying. Another network: hold FLASH for five seconds");
    MDNS.begin("plotter");
    door.begin();
    door.setNoDelay(true);
    Serial.flush();
#ifndef BENCH
    Serial.swap();                           // from here on the plotter's line, and nothing more is said over USB
    Serial1.begin(115200);
    Serial1.print("\n");                     // ends whatever the pins said while the ESP started
    delay(300);
#endif
    while (Serial.available()) Serial.read();
    service = new Service(board, servos, shelf, key.c_str());
    TurnSetup& turn = service->pages().setup;
    File f = LittleFS.open("/turn", "r");
    if (f && f.size() == sizeof turn) f.read((uint8_t*)&turn, sizeof turn);
    f.close();
    service->keep = [](const TurnSetup& s) { File f = LittleFS.open("/turn", "w"); f.write((const uint8_t*)&s, sizeof s); f.close(); };
    service->health = [](JsonDocument& reply) {
        reply["signal"] = WiFi.RSSI(); reply["memory"] = ESP.getFreeHeap(); reply["stack"] = ESP.getFreeContStack();
    };
}

void loop() {
    static uint32_t held = millis();
    attend();
    service->loop();
    if (digitalRead(FORGET)) held = millis();
    else if (millis() - held > 5000) {       // FLASH held for five seconds: another Wi-Fi
        LittleFS.remove("/ssid"); LittleFS.remove("/pass");
        ESP.restart();
    }
    delay(1);
}
