// 0.96" SSD1306 128x64 over I2C. Auto-detected at boot: if nothing answers on 0x3C/0x3D the
// brain simply runs as a light (no message, no error).
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <Arduino.h>
#include <Wire.h>
#include <string.h>

#include "display.h"
#include "faces.h"

namespace brain {

static Adafruit_SSD1306 *oled = nullptr;
static uint32_t lastDraw = 0;

static bool answers(uint8_t addr) {
  Wire.beginTransmission(addr);
  return Wire.endTransmission() == 0;
}

bool displayBegin() {
  Wire.begin(kPinSda, kPinScl, 400000);
  Wire.setTimeOut(20);
  uint8_t addr = answers(0x3C) ? 0x3C : (answers(0x3D) ? 0x3D : 0);
  if (addr == 0) {
    Wire.end();  // nothing there: give the pins back and stay a light
    return false;
  }
  oled = new Adafruit_SSD1306(128, 64, &Wire, -1);
  if (!oled->begin(SSD1306_SWITCHCAPVCC, addr, true, false)) {
    delete oled;
    oled = nullptr;
    return false;
  }
  oled->clearDisplay();
  oled->display();
  return true;
}

// Stash at 2x: only the line layer is lit on a one-colour screen.
static void drawFace(Face f, bool blink, int x0, int y0) {
  const uint8_t *bits = kFace_line[static_cast<int>(f)];
  for (int y = 0; y < kFaceSize; y++) {
    for (int x = 0; x < kFaceSize; x++) {
      bool on = bits[y * 3 + x / 8] & (0x80 >> (x % 8));
      if (blink && f != Face::Proud && y >= 10 && y <= 12 && ((x >= 5 && x <= 8) || (x >= 15 && x <= 18)))
        on = (y == 11) && ((x >= 6 && x <= 7) || (x >= 16 && x <= 17));
      if (on) oled->fillRect(x0 + x * 2, y0 + y * 2, 2, 2, SSD1306_WHITE);
    }
  }
}

void displayDraw(const View &v) {
  if (oled == nullptr) return;
  if (v.now - lastDraw < 50) return;  // about 20 frames a second
  lastDraw = v.now;

  oled->clearDisplay();
  oled->setTextColor(SSD1306_WHITE);
  oled->setTextWrap(false);

  drawFace(faceFor(v.look), blinkNow(v.now), 0, 0);

  const int rx = 52, rw = 128 - rx;
  oled->setTextSize(1);
  oled->setCursor(rx, 0);
  oled->print(lookLabel(v.look));
  if (v.selfTest) {  // under the bar, clear of the longest label
    oled->setCursor(rx, 45);
    oled->print("SELF-TEST");
  }

  bool busy = v.look == Look::Scanning || v.look == Look::Fixing;
  if (v.percent >= 0) {
    oled->setTextSize(2);
    oled->setCursor(rx, 14);
    oled->print(v.percent);
    oled->print('%');
    oled->drawRect(rx, 34, rw, 9, SSD1306_WHITE);
    int w = (rw - 4) * v.percent / 100;
    if (w > 0) oled->fillRect(rx + 2, 36, w, 5, SSD1306_WHITE);
  } else if (busy) {  // no percent given: a block sliding back and forth
    oled->drawRect(rx, 34, rw, 9, SSD1306_WHITE);
    int span = rw - 4 - 16;
    int p = static_cast<int>(v.now / 12 % (2 * span));
    if (p > span) p = 2 * span - p;
    oled->fillRect(rx + 2 + p, 36, 16, 5, SSD1306_WHITE);
  } else if (v.look == Look::Done) {
    oled->setTextSize(2);
    oled->setCursor(rx, 16);
    oled->print("OK");
  }

  if (v.text != nullptr && v.text[0] != '\0') {
    oled->setTextSize(1);
    int textPx = static_cast<int>(strlen(v.text)) * 6;
    int off = marqueeOffset(textPx, 128, v.now, 30);
    oled->setCursor(-off, 55);
    oled->print(v.text);
  }

  oled->display();
}

}  // namespace brain
