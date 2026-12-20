// Unbrick Brain: the host line protocol.
// Pure C++ (no Arduino), so it is unit-tested on the computer with `pio test -e native`.
//
// One command per line (ended by \n, \r or \r\n), at most 120 bytes, printable ASCII only.
//   STATE <idle|scanning|fixing|attention|done|error> [percent 0-100]
//   TEXT <short message>      (TEXT alone clears the message)
//   PING                      -> replies "PONG unbrick-brain <fwversion>"
// Anything else (unknown command, bad state, percent out of range, extra words,
// control bytes, over-long line) is ignored without a reply.
#pragma once
#include <stddef.h>
#include <stdint.h>

namespace brain {

enum class State : uint8_t { Idle, Scanning, Fixing, Attention, Done, Error };
const char *stateName(State s);   // "idle", "scanning", ...

static const size_t kMaxLine = 120;   // bytes, not counting the line ending
static const size_t kMaxText = kMaxLine - 5;

enum class CmdType : uint8_t { None, State, Text, Ping };

struct Command {
  CmdType type = CmdType::None;
  State state = State::Idle;
  int8_t percent = -1;          // -1 = not given
  char text[kMaxText + 1] = {0};
};

// Parse one complete line (without its ending). Returns a Command with type None if ignored.
Command parseLine(const char *line, size_t len);

// Collects bytes into lines; drops over-long lines whole.
class LineReader {
 public:
  // Feed one byte. Returns true when a complete, acceptable-length line is ready in line()/length().
  bool feed(uint8_t b);
  const char *line() const { return buf_; }
  size_t length() const { return len_; }

 private:
  char buf_[kMaxLine + 1] = {0};
  size_t len_ = 0;
  bool overflow_ = false;
  bool ready_ = false;
};

}  // namespace brain
