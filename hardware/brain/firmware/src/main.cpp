// Unbrick Brain firmware: ESP32-S3 Super Mini.
//
// The brain is a status light (and optionally a small screen) for the Unbrick stick.
// It appears to the computer ONLY as a USB serial port (CDC) named "Unbrick Brain":
// no keyboard, no mouse, no storage. It never types, never stores files, and its firmware
// cannot be changed over that serial port; updating it needs BOOT held while plugging in.
// One gap this firmware cannot close: for a moment at every power-up, before setup() runs,
// the chip's built-in "USB JTAG/serial debug unit" is on the USB pins (with the chip's MAC as
// its serial number) and a computer that is quick enough could reset it into update mode.
// Only secure boot closes that (README.md, "Hardening").
//
// Protocol: see protocol.h. Light patterns: see patterns.cpp. Wiring: README.md.
#include <Arduino.h>

// Refuse to build anything that would add other USB functions (storage, DFU updater) at boot.
#if ARDUINO_USB_MODE || ARDUINO_USB_CDC_ON_BOOT || ARDUINO_USB_MSC_ON_BOOT || ARDUINO_USB_DFU_ON_BOOT
#error "Build with the USB settings in platformio.ini: TinyUSB, one CDC port, nothing else"
#endif

#include "USB.h"
#include "USBCDC.h"
#include "display.h"
#include "patterns.h"
#include "protocol.h"

#ifndef BRAIN_FW_VERSION
#define BRAIN_FW_VERSION "dev"
#endif
#ifndef BRAIN_SELFTEST_AT_BOOT
#define BRAIN_SELFTEST_AT_BOOT 0
#endif

using namespace brain;

static const int kPinRgb = 48;   // onboard WS2812 RGB LED
static const int kPinBoot = 0;   // BOOT button (read as a normal button once running)

static USBCDC hostPort;
static LineReader reader;

// what the host last asked for
static State hostState = State::Idle;
static int8_t hostPercent = -1;
static char hostText[kMaxText + 1] = "";
static bool hostSeen = false;
static uint32_t lastLineMs = 0;

// what is on show
static Look shownLook = Look::Waiting;
static uint32_t lookStart = 0;
static bool screen = false;

// self-test: cycles every look on the LED (and screen) with no computer attached
static bool selfTest = false;
static uint32_t selfTestStart = 0;
struct TestStep {
  Look look;
  uint32_t ms;
  uint32_t lookOffset;  // start part-way into the look (shows "done" after its 30 s, dimmed)
  bool ramp;            // percent climbs 0..100 during the step
  const char *text;
};
static const TestStep kSteps[] = {
    {Look::Idle, 5000, 0, false, "Self-test: idle (soft white breathing)"},
    {Look::Scanning, 5000, 0, true, "Self-test: scanning (blue sweep)"},
    {Look::Fixing, 5000, 0, true, "Self-test: fixing (amber pulse)"},
    {Look::Attention, 4000, 0, false, "Self-test: attention (red blink)"},
    {Look::Done, 3000, 0, false, "Self-test: done (steady green)"},
    {Look::Done, 3000, kDoneBrightMs, false, "Self-test: done, later (dimmed)"},
    {Look::Error, 4000, 0, false, "Self-test: error (red and amber)"},
    {Look::Waiting, 6000, 0, false, "Self-test: waiting for the computer"},
};
static const int kStepCount = sizeof(kSteps) / sizeof(kSteps[0]);

static void showRgb(RGB c) {
  static RGB last = {1, 2, 3};
  if (c.r == last.r && c.g == last.g && c.b == last.b) return;
  last = c;
  neopixelWrite(kPinRgb, c.r, c.g, c.b);
}

static void handle(const Command &c) {
  switch (c.type) {
    case CmdType::State:
      hostState = c.state;
      hostPercent = c.percent;
      break;
    case CmdType::Text:
      strncpy(hostText, c.text, kMaxText);
      hostText[kMaxText] = '\0';
      break;
    case CmdType::Ping: {
      // Reply only if it fits in the USB buffer right now: the core's write() waits for room
      // with no time limit, so a computer that sends PING but never reads must not freeze the light.
      static const char kPong[] = "PONG unbrick-brain " BRAIN_FW_VERSION "\n";
      const size_t n = sizeof(kPong) - 1;
      if (hostPort.availableForWrite() >= static_cast<int>(n)) hostPort.write(reinterpret_cast<const uint8_t *>(kPong), n);
      break;
    }
    case CmdType::None:
      return;  // ignored, no reply
  }
  hostSeen = true;
  lastLineMs = millis();
  selfTest = false;  // a real computer talking ends the self-test
}

static void readHost() {
  int budget = 512;  // never let a flood of bytes starve the light
  while (budget-- > 0 && hostPort.available() > 0) {
    int b = hostPort.read();
    if (b < 0) break;
    if (reader.feed(static_cast<uint8_t>(b))) handle(parseLine(reader.line(), reader.length()));
  }
}

// BOOT button: a short press while running starts or stops the self-test.
static void readButton(uint32_t now) {
  static bool down = false;
  static uint32_t downAt = 0;
  bool pressed = digitalRead(kPinBoot) == LOW;
  if (pressed && !down) {
    down = true;
    downAt = now;
  } else if (!pressed && down) {
    down = false;
    if (now - downAt >= 40) {
      selfTest = !selfTest;
      selfTestStart = now;
    }
  }
}

void setup() {
  pinMode(kPinBoot, INPUT_PULLUP);
  neopixelWrite(kPinRgb, 0, 0, 0);

  // USB: one CDC serial interface and nothing else.
  USB.productName("Unbrick Brain");
  USB.manufacturerName("Unbrick");
  USB.serialNumber("0");          // fixed: the chip's unique ID is never shown to the computer
  hostPort.enableReboot(false);   // ignore the "1200 baud / DTR-RTS" tricks that reboot into the updater
  hostPort.setTxTimeoutMs(5);     // never wait long for the USB buffer (the light comes first)
  hostPort.begin();
  USB.begin();

  screen = displayBegin();

  selfTest = BRAIN_SELFTEST_AT_BOOT;
  selfTestStart = millis();
  lookStart = millis();
}

void loop() {
  uint32_t now = millis();
  readHost();
  readButton(now);

  View v;
  v.now = now;
  v.selfTest = selfTest;

  if (selfTest) {
    uint32_t total = 0;
    for (int i = 0; i < kStepCount; i++) total += kSteps[i].ms;
    uint32_t t = (now - selfTestStart) % total;
    int i = 0;
    while (t >= kSteps[i].ms) t -= kSteps[i++].ms;
    const TestStep &s = kSteps[i];
    v.look = s.look;
    v.msInLook = s.lookOffset + t;
    uint32_t rampMs = s.ms - 500;   // reach 100% half a second before the step ends
    v.percent = !s.ramp ? -1 : static_cast<int8_t>(t >= rampMs ? 100 : t * 100 / rampMs);
    v.text = s.text;
  } else {
    Look look = chooseLook(hostState, hostSeen, now - lastLineMs);
    if (look != shownLook) {
      shownLook = look;
      lookStart = now;
    }
    v.look = shownLook;
    v.msInLook = now - lookStart;
    v.percent = (look == Look::Waiting) ? -1 : hostPercent;
    v.text = (look == Look::Waiting) ? (hostSeen ? "Waiting for Unbrick..." : "Ready when Unbrick starts")
                                     : hostText;
  }

  showRgb(lightFor(v.look, v.msInLook));
  if (screen) displayDraw(v);
  delay(10);
}
