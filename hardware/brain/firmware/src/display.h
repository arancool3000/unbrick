// Unbrick Brain: optional screen. Light builds (BRAIN_SCREEN=0) get empty stand-ins.
#pragma once
#include <stdint.h>

#include "patterns.h"
#include "protocol.h"

#ifndef BRAIN_SCREEN
#define BRAIN_SCREEN 0
#endif

namespace brain {

// Wiring (ESP32-S3 Super Mini side-header pins; see README.md):
//   SSD1306 0.96" I2C 128x64 : SDA GPIO8, SCL GPIO9, address 0x3C (or 0x3D), 3V3, GND
//   ST7789 1.47" SPI 172x320 : SCK GPIO12, MOSI(SDA) GPIO11, CS GPIO10, DC GPIO13, RST GPIO7, BL GPIO6
static const int kPinSda = 8, kPinScl = 9;
static const int kPinTftSck = 12, kPinTftMosi = 11, kPinTftCs = 10, kPinTftDc = 13, kPinTftRst = 7, kPinTftBl = 6;

struct View {
  Look look;
  uint32_t msInLook;
  uint32_t now;
  int8_t percent;       // -1 = none
  const char *text;     // may be empty
  bool selfTest;
};

#if BRAIN_SCREEN
bool displayBegin();               // true when a screen answered (SSD1306) or is built in (ST7789)
void displayDraw(const View &v);   // call often; it redraws only when needed
#else
inline bool displayBegin() { return false; }
inline void displayDraw(const View &) {}
#endif

// Shared helpers for the drivers.
inline bool blinkNow(uint32_t now) { return (now % 4200) < 140; }

// Horizontal scroll for text wider than the box: pause, glide, pause, jump back.
inline int marqueeOffset(int textPx, int boxPx, uint32_t now, int pxPerSec) {
  if (textPx <= boxPx) return 0;
  int travel = textPx - boxPx;
  uint32_t glideMs = static_cast<uint32_t>(travel) * 1000u / static_cast<uint32_t>(pxPerSec);
  uint32_t period = 1500u + glideMs + 1500u;
  uint32_t t = now % period;
  if (t < 1500u) return 0;
  if (t >= 1500u + glideMs) return travel;
  return static_cast<int>((t - 1500u) * static_cast<uint32_t>(pxPerSec) / 1000u);
}

}  // namespace brain
