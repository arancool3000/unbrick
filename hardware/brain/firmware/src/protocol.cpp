#include "protocol.h"

#include <string.h>

namespace brain {

static const char *const kNames[] = {"idle", "scanning", "fixing", "attention", "done", "error"};

const char *stateName(State s) { return kNames[static_cast<uint8_t>(s)]; }

static bool startsWord(const char *p, size_t n, const char *word) {
  size_t w = strlen(word);
  if (n < w || memcmp(p, word, w) != 0) return false;
  return n == w || p[w] == ' ';
}

static size_t skipSpaces(const char *p, size_t i, size_t n) {
  while (i < n && p[i] == ' ') i++;
  return i;
}

Command parseLine(const char *line, size_t len) {
  Command c;
  if (line == nullptr || len == 0 || len > kMaxLine) return c;
  for (size_t i = 0; i < len; i++) {
    unsigned char ch = static_cast<unsigned char>(line[i]);
    if (ch < 0x20 || ch > 0x7e) return c;  // printable ASCII only
  }
  while (len > 0 && line[len - 1] == ' ') len--;  // trailing spaces are harmless
  if (len == 0) return c;

  if (len == 4 && memcmp(line, "PING", 4) == 0) {
    c.type = CmdType::Ping;
    return c;
  }

  if (startsWord(line, len, "TEXT")) {
    size_t i = 4;
    if (i < len) i++;  // the single separating space; further spaces belong to the message
    size_t n = len - i;
    if (n > kMaxText) return c;
    memcpy(c.text, line + i, n);
    c.text[n] = '\0';
    c.type = CmdType::Text;
    return c;
  }

  if (startsWord(line, len, "STATE")) {
    size_t i = skipSpaces(line, 5, len);
    size_t start = i;
    while (i < len && line[i] != ' ') i++;
    size_t wlen = i - start;
    if (wlen == 0) return c;
    int found = -1;
    for (int k = 0; k < 6; k++) {
      if (strlen(kNames[k]) == wlen && memcmp(line + start, kNames[k], wlen) == 0) found = k;
    }
    if (found < 0) return c;
    i = skipSpaces(line, i, len);
    int pct = -1;
    if (i < len) {
      size_t ds = i;
      int v = 0;
      while (i < len && line[i] >= '0' && line[i] <= '9') {
        if (i - ds >= 3) return c;  // more than three digits
        v = v * 10 + (line[i] - '0');
        i++;
      }
      if (i == ds || i != len || v > 100) return c;  // not a number, extra words, or > 100
      pct = v;
    }
    c.type = CmdType::State;
    c.state = static_cast<State>(found);
    c.percent = static_cast<int8_t>(pct);
    return c;
  }
  return c;
}

bool LineReader::feed(uint8_t b) {
  if (ready_) {  // the previous line was handed out; start a fresh one
    ready_ = false;
    len_ = 0;
  }
  if (b == '\n' || b == '\r') {
    bool ok = !overflow_ && len_ > 0;
    overflow_ = false;
    if (!ok) {
      len_ = 0;
      return false;
    }
    buf_[len_] = '\0';
    ready_ = true;
    return true;
  }
  if (overflow_) return false;
  if (len_ >= kMaxLine) {  // too long: drop this whole line, up to its end
    overflow_ = true;
    len_ = 0;
    return false;
  }
  buf_[len_++] = static_cast<char>(b);
  return false;
}

}  // namespace brain
