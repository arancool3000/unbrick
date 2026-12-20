#include "patterns.h"

#include <math.h>

namespace brain {

static const float kPi = 3.14159265f;

Look chooseLook(State s, bool hostSeen, uint32_t msSinceLastLine) {
  bool quiet = !hostSeen || msSinceLastLine >= kHostSilentMs;
  switch (s) {
    case State::Idle: return quiet ? Look::Waiting : Look::Idle;
    case State::Scanning: return quiet ? Look::Waiting : Look::Scanning;
    case State::Fixing: return quiet ? Look::Waiting : Look::Fixing;
    case State::Attention: return Look::Attention;
    case State::Done: return Look::Done;
    case State::Error: return Look::Error;
  }
  return Look::Waiting;
}

// 0..1 phase within a period
static float phase(uint32_t ms, uint32_t period) { return static_cast<float>(ms % period) / period; }

// smooth 0..1..0 over one period
static float breathe(uint32_t ms, uint32_t period) { return 0.5f - 0.5f * cosf(2.0f * kPi * phase(ms, period)); }

static RGB scaled(uint8_t r, uint8_t g, uint8_t b, float level, uint8_t maxB) {
  if (level < 0) level = 0;
  if (level > 1) level = 1;
  float k = powf(level, 2.2f) * maxB / 255.0f;  // perceptual (gamma) brightness, then the cap
  RGB c;
  c.r = static_cast<uint8_t>(r * k + 0.5f);
  c.g = static_cast<uint8_t>(g * k + 0.5f);
  c.b = static_cast<uint8_t>(b * k + 0.5f);
  return c;
}

RGB lightFor(Look look, uint32_t t, uint8_t maxB) {
  switch (look) {
    case Look::Idle:  // slow soft white breathing
      return scaled(255, 214, 170, 0.25f + 0.75f * breathe(t, 5000), maxB);
    case Look::Scanning: {  // blue sweep: quick rise, long fade, like a radar pass
      float p = phase(t, 1600);
      float lvl = p < 0.2f ? p / 0.2f : powf(1.0f - (p - 0.2f) / 0.8f, 2.0f);
      return scaled(0, 80, 255, 0.15f + 0.85f * lvl, maxB);
    }
    case Look::Fixing: {  // amber pulse
      float s = sinf(kPi * phase(t, 1000));
      return scaled(255, 110, 0, 0.3f + 0.7f * s * s * s * s, maxB);
    }
    case Look::Attention:  // red blink
      return (t % 600) < 300 ? scaled(255, 0, 0, 1.0f, maxB) : RGB{0, 0, 0};
    case Look::Done: {  // steady green for 30 s, then a slow fade to a dim glow
      if (t < kDoneBrightMs) return scaled(0, 255, 40, 1.0f, maxB);
      float f = (t - kDoneBrightMs) / 1500.0f;
      if (f > 1) f = 1;
      return scaled(0, 255, 40, 1.0f - 0.6f * f, maxB);
    }
    case Look::Error:  // red and amber, alternating
      return (t % 1000) < 500 ? scaled(255, 0, 0, 1.0f, maxB) : scaled(255, 110, 0, 1.0f, maxB);
    case Look::Waiting:  // gentle dim lavender glow
      return scaled(120, 70, 255, 0.15f + 0.45f * breathe(t, 6000), maxB);
  }
  return RGB{0, 0, 0};
}

Face faceFor(Look look) {
  switch (look) {
    case Look::Scanning:
    case Look::Fixing: return Face::Focused;
    case Look::Attention:
    case Look::Error: return Face::Worried;
    case Look::Done: return Face::Proud;
    default: return Face::Happy;
  }
}

const char *lookLabel(Look look) {
  switch (look) {
    case Look::Idle: return "Ready";
    case Look::Scanning: return "Scanning";
    case Look::Fixing: return "Fixing";
    case Look::Attention: return "Look here";
    case Look::Done: return "All done";
    case Look::Error: return "Problem";
    case Look::Waiting: return "Waiting";
  }
  return "";
}

}  // namespace brain
