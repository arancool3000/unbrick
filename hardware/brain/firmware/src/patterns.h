// Unbrick Brain: what the RGB LED (and the screen's face) show for each state.
// Pure C++ (no Arduino), unit-tested on the computer with `pio test -e native`.
#pragma once
#include <stdint.h>

#include "protocol.h"

namespace brain {

// What is on show right now. Waiting is not a host state: it appears when the host goes quiet.
enum class Look : uint8_t { Idle, Scanning, Fixing, Attention, Done, Error, Waiting };

static const uint32_t kHostSilentMs = 10000;   // no line for this long -> Waiting
static const uint32_t kDoneBrightMs = 30000;   // done: steady green this long, then dim
static const uint8_t kDefaultMaxBrightness = 48;  // WS2812 at full power is blinding

struct RGB {
  uint8_t r, g, b;
};

// hostSeen: at least one valid line has arrived since power-up.
// Waiting replaces idle/scanning/fixing only; attention, done and error stay put because
// they need the person to look, and a finished or failed job should not turn into "waiting".
Look chooseLook(State s, bool hostSeen, uint32_t msSinceLastLine);

// Colour for a look, msInLook after it started. maxBrightness caps every channel.
RGB lightFor(Look look, uint32_t msInLook, uint8_t maxBrightness = kDefaultMaxBrightness);

// Face expression for the screen.
enum class Face : uint8_t { Happy, Focused, Worried, Proud };
Face faceFor(Look look);

// Short label for the screen ("Scanning", "Look here", ...).
const char *lookLabel(Look look);

}  // namespace brain
