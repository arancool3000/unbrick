// 1.47" ST7789 172x320 over SPI (build option: pio run -e screen-st7789).
// SPI screens cannot be asked "are you there?", so this build assumes the screen is fitted.
// Each frame is drawn into memory first and sent in one go, so nothing flickers.
#include <Adafruit_GFX.h>
#include <Adafruit_ST7789.h>
#include <Arduino.h>
#include <SPI.h>
#include <string.h>

#include "display.h"
#include "faces.h"

namespace brain {

static const int W = 320, H = 172;   // landscape
static Adafruit_ST7789 *tft = nullptr;
static GFXcanvas16 *canvas = nullptr;
static uint32_t lastDraw = 0;

static uint16_t rgb(uint8_t r, uint8_t g, uint8_t b) {
  return static_cast<uint16_t>(((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3));
}

bool displayBegin() {
  canvas = new GFXcanvas16(W, H);
  if (canvas == nullptr || canvas->getBuffer() == nullptr) {  // not enough memory: stay a light
    delete canvas;
    canvas = nullptr;
    return false;
  }
  pinMode(kPinTftBl, OUTPUT);
  digitalWrite(kPinTftBl, HIGH);
  SPI.begin(kPinTftSck, -1, kPinTftMosi, kPinTftCs);
  tft = new Adafruit_ST7789(&SPI, kPinTftCs, kPinTftDc, kPinTftRst);
  tft->init(172, 320);
  tft->setSPISpeed(40000000);
  tft->setRotation(1);
  tft->fillScreen(0);
  return true;
}

static uint16_t accent(Look l) {
  switch (l) {
    case Look::Idle: return rgb(235, 220, 200);
    case Look::Scanning: return rgb(40, 120, 255);
    case Look::Fixing: return rgb(255, 150, 20);
    case Look::Attention: return rgb(255, 50, 50);
    case Look::Done: return rgb(40, 220, 90);
    case Look::Error: return rgb(255, 70, 40);
    case Look::Waiting: return rgb(150, 120, 255);
  }
  return rgb(255, 255, 255);
}

static bool pix(const uint8_t *bits, int x, int y) { return bits[y * 3 + x / 8] & (0x80 >> (x % 8)); }

// Stash in colour, each pixel drawn as an s x s block.
static void drawFace(Face f, bool blink, int x0, int y0, int s) {
  const int i = static_cast<int>(f);
  const uint16_t fur = rgb(200, 105, 46), cream = rgb(243, 227, 204), line = rgb(52, 30, 16);
  for (int y = 0; y < kFaceSize; y++) {
    for (int x = 0; x < kFaceSize; x++) {
      bool ln = pix(kFace_line[i], x, y), fu = pix(kFace_fur[i], x, y), cr = pix(kFace_cream[i], x, y);
      if (blink && f != Face::Proud && y >= 10 && y <= 12 && ((x >= 5 && x <= 8) || (x >= 15 && x <= 18))) {
        cr = false;
        ln = (y == 11) && ((x >= 6 && x <= 7) || (x >= 16 && x <= 17));
      }
      if (!fu && !ln) continue;
      canvas->fillRect(x0 + x * s, y0 + y * s, s, s, ln ? line : (cr ? cream : fur));
    }
  }
}

void displayDraw(const View &v) {
  if (tft == nullptr) return;
  if (v.now - lastDraw < 66) return;  // about 15 frames a second
  lastDraw = v.now;

  const uint16_t bg = rgb(16, 16, 20), fg = rgb(240, 240, 240), dim = rgb(70, 70, 80);
  const uint16_t ac = accent(v.look);
  canvas->fillScreen(bg);
  canvas->setTextWrap(false);

  drawFace(faceFor(v.look), blinkNow(v.now), 10, 12, 5);   // 120 x 120

  const int rx = 146, rw = W - rx - 10;
  canvas->setTextColor(ac);
  canvas->setTextSize(3);
  canvas->setCursor(rx, 14);
  canvas->print(lookLabel(v.look));
  if (v.selfTest) {
    canvas->setTextSize(1);
    canvas->setTextColor(dim);
    canvas->setCursor(W - 10 - 9 * 6, 2);
    canvas->print("SELF-TEST");
  }

  bool busy = v.look == Look::Scanning || v.look == Look::Fixing;
  if (v.percent >= 0) {
    canvas->setTextColor(fg);
    canvas->setTextSize(4);
    canvas->setCursor(rx, 50);
    canvas->print(v.percent);
    canvas->print('%');
    canvas->drawRoundRect(rx, 94, rw, 18, 5, dim);
    int w = (rw - 6) * v.percent / 100;
    if (w > 0) canvas->fillRoundRect(rx + 3, 97, w, 12, 3, ac);
  } else if (busy) {
    canvas->drawRoundRect(rx, 94, rw, 18, 5, dim);
    int span = rw - 6 - 40;
    int p = static_cast<int>(v.now / 6 % (2 * span));
    if (p > span) p = 2 * span - p;
    canvas->fillRoundRect(rx + 3 + p, 97, 40, 12, 3, ac);
  }

  if (v.text != nullptr && v.text[0] != '\0') {
    canvas->setTextColor(fg);
    canvas->setTextSize(2);
    int textPx = static_cast<int>(strlen(v.text)) * 12;
    int off = marqueeOffset(textPx, W - 20, v.now, 60);
    canvas->setCursor(10 - off, 145);
    canvas->print(v.text);
  }

  tft->drawRGBBitmap(0, 0, canvas->getBuffer(), W, H);
}

}  // namespace brain
