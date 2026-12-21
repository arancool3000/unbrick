// Unbrick car dongle: reads engine fault codes over OBD-II (CAN, ISO 15765-4, 11-bit,
// 500 kbit/s) and shows them in plain English on a 0.96" SSD1306 OLED.
// Read-only by default: the only frames ever sent are standard OBD-II requests to 0x7DF and
// ISO-TP flow control to the ECU that is replying. Clearing codes (mode 04) needs a long press
// AND a second confirming press.
#include <Arduino.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include "driver/twai.h"
#include "obd.h"

// ---- pins (ESP32-S3 Super Mini) ----
static const gpio_num_t PIN_CAN_TX = GPIO_NUM_5;  // to SN65HVD230 "CTX"/"TX"
static const gpio_num_t PIN_CAN_RX = GPIO_NUM_6;  // to SN65HVD230 "CRX"/"RX"
static const int PIN_SDA = 8, PIN_SCL = 9;        // same as the Unbrick brain
static const int PIN_BUTTON = 4;                  // push button to GND

static Adafruit_SSD1306 oled(128, 64, &Wire, -1);

// ---- state ----
static const int MAX_DTCS = 24;
static obd::Dtc stored[MAX_DTCS], pending[MAX_DTCS];
static int nStored = 0, nPending = 0;
static bool milOn = false, carSeen = false;
static uint8_t milCount = 0;
static int coolant = -999; static unsigned rpm = 0, kmh = 0; static float volts = -1;
static bool haveRpm = false, haveKmh = false;

enum Screen { SCR_CODES, SCR_LIVE, SCR_BATTERY, SCR_COUNT };
static int screen = SCR_CODES, codeIndex = 0;
static bool confirmClear = false;
static uint32_t confirmUntil = 0;
static char banner[32] = "";

// ---- CAN ----
static bool canStart(twai_mode_t mode) {
    twai_driver_uninstall();  // harmless if not installed
    twai_general_config_t g = TWAI_GENERAL_CONFIG_DEFAULT(PIN_CAN_TX, PIN_CAN_RX, mode);
    g.rx_queue_len = 32;
    twai_timing_config_t t = TWAI_TIMING_CONFIG_500KBITS();
    // only accept the OBD reply IDs 0x7E8..0x7EF (11-bit IDs live in bits 31..21)
    twai_filter_config_t f;
    f.acceptance_code = 0x7E8u << 21;
    f.acceptance_mask = ~(0x7F8u << 21);
    f.single_filter = true;
    if (mode == TWAI_MODE_LISTEN_ONLY) f = TWAI_FILTER_CONFIG_ACCEPT_ALL();
    if (twai_driver_install(&g, &t, &f) != ESP_OK) return false;
    return twai_start() == ESP_OK;
}

static void canStop() { twai_stop(); twai_driver_uninstall(); }

static bool sendFrame(uint32_t id, const uint8_t d[8]) {
    twai_message_t m = {};
    m.identifier = id; m.data_length_code = 8;
    memcpy(m.data, d, 8);
    return twai_transmit(&m, pdMS_TO_TICKS(50)) == ESP_OK;
}

typedef void (*MsgHandler)(const uint8_t *msg, size_t len);

// Sends one OBD request to every engine computer and hands each complete reply to `h`.
// Returns the number of replies.
static int query(const uint8_t *req, uint8_t reqLen, MsgHandler h, uint32_t waitMs = 300) {
    static obd::IsoTpRx rx[8];
    for (auto &r : rx) r.reset();
    uint8_t f[8];
    if (!obd::buildSingleFrame(req, reqLen, f) || !sendFrame(obd::FUNCTIONAL_REQ_ID, f)) return 0;
    int replies = 0;
    uint32_t deadline = millis() + waitMs;
    while ((int32_t)(deadline - millis()) > 0) {
        twai_message_t m;
        if (twai_receive(&m, pdMS_TO_TICKS(10)) != ESP_OK) continue;
        if (m.extd || m.rtr || !obd::isResponseId(m.identifier)) continue;
        obd::IsoTpRx &r = rx[m.identifier - obd::RESP_ID_FIRST];
        switch (r.feed(m.data, m.data_length_code)) {
        case obd::IsoTpRx::SEND_FLOW_CONTROL: {
            uint8_t fc[8]; obd::buildFlowControl(fc);
            sendFrame(obd::requestIdFor(m.identifier), fc);
            deadline = millis() + waitMs;  // give the rest time to arrive
            break;
        }
        case obd::IsoTpRx::IN_PROGRESS: deadline = millis() + waitMs; break;
        case obd::IsoTpRx::COMPLETE:
            if (!obd::isNegative(r.message(), r.length())) { h(r.message(), r.length()); replies++; }
            break;
        default: break;
        }
    }
    return replies;
}

static void addCodes(const uint8_t *msg, size_t len, uint8_t mode, obd::Dtc *list, int *n) {
    obd::Dtc tmp[MAX_DTCS];
    int got = obd::parseDtcResponse(msg, len, mode, tmp, MAX_DTCS);
    for (int i = 0; i < got && *n < MAX_DTCS; i++) {
        bool dup = false;
        for (int j = 0; j < *n; j++) dup |= !strcmp(list[j].code, tmp[i].code);
        if (!dup) list[(*n)++] = tmp[i];
    }
}
static void onStatus(const uint8_t *m, size_t l) {
    bool mil; uint8_t c;
    if (obd::parseMonitorStatus(m, l, &mil, &c)) { milOn |= mil; milCount += c; }
}
static void onStored(const uint8_t *m, size_t l) { addCodes(m, l, 0x03, stored, &nStored); }
static void onPending(const uint8_t *m, size_t l) { addCodes(m, l, 0x07, pending, &nPending); }
static void onLive(const uint8_t *m, size_t l) {
    int c; unsigned u; float v;
    if (obd::parseCoolantC(m, l, &c)) coolant = c;
    if (obd::parseRpm(m, l, &u)) { rpm = u; haveRpm = true; }
    if (obd::parseSpeedKmh(m, l, &u)) { kmh = u; haveKmh = true; }
    if (obd::parseModuleVolts(m, l, &v)) volts = v;
}
static void onIgnore(const uint8_t *, size_t) {}

static bool readCodes() {
    milOn = false; milCount = 0; nStored = nPending = 0;
    static const uint8_t q0101[] = {0x01, 0x01}, q03[] = {0x03}, q07[] = {0x07};
    if (!query(q0101, 2, onStatus)) return false;
    query(q03, 1, onStored, 500);
    query(q07, 1, onPending, 500);
    if (codeIndex >= nStored + nPending) codeIndex = 0;
    return true;
}

static void readLive() {
    static const uint8_t pids[] = {0x05, 0x0C, 0x0D, 0x42};
    for (uint8_t p : pids) { uint8_t q[] = {0x01, p}; query(q, 2, onLive, 150); }
}

// ---- display ----
static void header(const char *t) {
    oled.clearDisplay(); oled.setTextSize(1); oled.setTextColor(SSD1306_WHITE);
    oled.setCursor(0, 0); oled.print(t);
    oled.drawFastHLine(0, 10, 128, SSD1306_WHITE); oled.setCursor(0, 14);
}

static void drawCodes() {
    int total = nStored + nPending;
    char t[32];
    snprintf(t, sizeof t, "Codes %d  lamp %s", total, milOn ? "ON" : "off");
    header(t);
    if (total == 0) {
        oled.println("No engine fault");
        oled.println("codes stored.");
        oled.println();
        oled.println("(Engine/emissions");
        oled.println(" only, not ABS/airbag)");
        return;
    }
    const obd::Dtc &d = codeIndex < nStored ? stored[codeIndex] : pending[codeIndex - nStored];
    oled.setTextSize(2); oled.print(d.code); oled.setTextSize(1);
    snprintf(t, sizeof t, " %d/%d", codeIndex + 1, total); oled.println(t);
    oled.println(codeIndex < nStored ? "stored" : "pending (not confirmed)");
    const char *txt = obd::describe(d.code);
    if (!txt) {
        switch (d.code[0]) {
        case 'P': txt = d.code[1] == '0' || d.code[1] == '2' ? "Engine/emissions fault, look it up"
                                                              : "Maker-specific engine code, look it up"; break;
        case 'U': txt = "Network/communication fault"; break;
        case 'C': txt = "Chassis fault (brakes/steering)"; break;
        default:  txt = "Body fault"; break;
        }
    }
    oled.print(txt);  // the GFX library wraps long lines
}

static void drawLive() {
    header("Live data");
    char l[32];
    if (coolant > -999) snprintf(l, sizeof l, "Coolant  %d C", coolant); else strcpy(l, "Coolant  --");
    oled.println(l);
    if (haveRpm) snprintf(l, sizeof l, "Engine   %u rpm", rpm); else strcpy(l, "Engine   --");
    oled.println(l);
    if (haveKmh) snprintf(l, sizeof l, "Speed    %u km/h", kmh); else strcpy(l, "Speed    --");
    oled.println(l);
}

static void drawBattery() {
    header("Battery");
    if (volts < 0) { oled.println("Car did not report"); oled.println("its voltage."); return; }
    oled.setTextSize(2); oled.printf("%.1f V\n", volts); oled.setTextSize(1);
    if (volts < 12.0f) oled.println("Low: charge battery");
    else if (volts < 13.2f) oled.println("Engine off / not charging");
    else if (volts <= 14.8f) oled.println("Charging normally");
    else oled.println("Too high: check charging");
}

static void drawConfirm() {
    header("CLEAR ALL CODES?");
    oled.println("Turns off the engine");
    oled.println("lamp and wipes test");
    oled.println("results. Engine OFF,");
    oled.println("ignition ON.");
    oled.println("Press again = YES");
    oled.print("Wait = cancel");
}

static void draw() {
    if (!carSeen) {
        header("Unbrick car dongle");
        oled.println("Waiting for car...");
        oled.println();
        oled.println("Turn ignition on.");
        if (banner[0]) oled.println(banner);
    } else if (confirmClear) drawConfirm();
    else if (screen == SCR_CODES) drawCodes();
    else if (screen == SCR_LIVE) drawLive();
    else drawBattery();
    oled.display();
}

// ---- button: short press / long press (>1.5 s) ----
enum Press { NONE, SHORT, LONG };
static Press readButton() {
    static bool down = false, longFired = false; static uint32_t t0 = 0;
    bool now = digitalRead(PIN_BUTTON) == LOW;
    if (now && !down) { down = true; longFired = false; t0 = millis(); }
    else if (now && down && !longFired && millis() - t0 > 1500) { longFired = true; return LONG; }
    else if (!now && down) { down = false; if (!longFired && millis() - t0 > 30) return SHORT; }
    return NONE;
}

static void waitForCar() {
    // 1) listen quietly: a car with a live CAN bus on the OBD port shows traffic or at least
    //    lets us start cleanly. Many cars (gateways) are silent, so this is only a hint.
    if (canStart(TWAI_MODE_LISTEN_ONLY)) {
        twai_message_t m;
        bool heard = twai_receive(&m, pdMS_TO_TICKS(1500)) == ESP_OK;
        snprintf(banner, sizeof banner, heard ? "Bus traffic seen" : "Bus quiet");
        canStop();
    }
    // 2) ask politely (mode 01 PID 01) every 2 s until an engine computer answers
    canStart(TWAI_MODE_NORMAL);
    while (!readCodes()) {
        draw();
        twai_status_info_t s;
        if (twai_get_status_info(&s) == ESP_OK && s.state == TWAI_STATE_BUS_OFF) {
            twai_initiate_recovery();  // nobody acked: no car (yet). recover and retry
            delay(200); twai_start();
        }
        delay(2000);
    }
    carSeen = true;
}

void setup() {
    pinMode(PIN_BUTTON, INPUT_PULLUP);
    Wire.begin(PIN_SDA, PIN_SCL);
    oled.begin(SSD1306_SWITCHCAPVCC, 0x3C);
    oled.setTextWrap(true);
    draw();
    waitForCar();
    draw();
}

void loop() {
    static uint32_t lastPoll = 0;
    Press p = readButton();
    if (confirmClear) {
        if (p == SHORT) {
            static const uint8_t q04[] = {0x04};
            query(q04, 1, onIgnore, 1000);
            confirmClear = false;
            delay(1500); readCodes();
        } else if ((int32_t)(millis() - confirmUntil) > 0) confirmClear = false;
        draw(); return;
    }
    if (p == LONG && screen == SCR_CODES) { confirmClear = true; confirmUntil = millis() + 8000; draw(); return; }
    if (p == SHORT) {
        if (screen == SCR_CODES && codeIndex + 1 < nStored + nPending) codeIndex++;
        else { codeIndex = 0; screen = (screen + 1) % SCR_COUNT; }
        draw();
    }
    uint32_t every = screen == SCR_CODES ? 10000 : 1000;
    if (millis() - lastPoll > every) {
        lastPoll = millis();
        if (screen == SCR_CODES) readCodes(); else readLive();
        draw();
    }
    delay(10);
}
