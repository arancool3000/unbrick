// Host-side tests for the brain's protocol and light patterns: pio test -e native
#include <string.h>
#include <unity.h>

#include "patterns.h"
#include "protocol.h"

using namespace brain;

static Command P(const char *s) { return parseLine(s, strlen(s)); }

void setUp() {}
void tearDown() {}

static void test_state_ok() {
  Command c = P("STATE scanning 42");
  TEST_ASSERT_EQUAL(CmdType::State, c.type);
  TEST_ASSERT_EQUAL(State::Scanning, c.state);
  TEST_ASSERT_EQUAL(42, c.percent);
  c = P("STATE done");
  TEST_ASSERT_EQUAL(CmdType::State, c.type);
  TEST_ASSERT_EQUAL(State::Done, c.state);
  TEST_ASSERT_EQUAL(-1, c.percent);
  TEST_ASSERT_EQUAL(State::Idle, P("STATE idle 0").state);
  TEST_ASSERT_EQUAL(100, P("STATE fixing 100").percent);
  TEST_ASSERT_EQUAL(CmdType::State, P("STATE attention ").type);   // trailing space is fine
  TEST_ASSERT_EQUAL(State::Error, P("STATE error").state);
}

static void test_state_rejected() {
  const char *bad[] = {"STATE", "STATE ", "STATE busy", "STATE Scanning", "state idle", "STATE idle 101",
                       "STATE idle -1", "STATE idle 4x", "STATE idle 1000", "STATE idle 5 extra", "STATEidle",
                       "STATE scanning 42%", "STATES idle"};
  for (const char *b : bad) TEST_ASSERT_EQUAL_MESSAGE(CmdType::None, P(b).type, b);
}

static void test_text() {
  Command c = P("TEXT Checking the disk");
  TEST_ASSERT_EQUAL(CmdType::Text, c.type);
  TEST_ASSERT_EQUAL_STRING("Checking the disk", c.text);
  c = P("TEXT");
  TEST_ASSERT_EQUAL(CmdType::Text, c.type);
  TEST_ASSERT_EQUAL_STRING("", c.text);
  TEST_ASSERT_EQUAL(CmdType::None, P("TEXTS hi").type);
  TEST_ASSERT_EQUAL(CmdType::None, P("TEXT tab\there").type);   // control bytes: ignored
  TEST_ASSERT_EQUAL(CmdType::None, P("TEXT caf\xc3\xa9").type);  // non-ASCII: ignored
}

static void test_ping_and_junk() {
  TEST_ASSERT_EQUAL(CmdType::Ping, P("PING").type);
  TEST_ASSERT_EQUAL(CmdType::Ping, P("PING  ").type);
  TEST_ASSERT_EQUAL(CmdType::None, P("PING now").type);
  TEST_ASSERT_EQUAL(CmdType::None, P("ping").type);
  TEST_ASSERT_EQUAL(CmdType::None, P("").type);
  TEST_ASSERT_EQUAL(CmdType::None, P("REBOOT").type);
  TEST_ASSERT_EQUAL(CmdType::None, P("FLASH 0x0").type);
}

static int feedAll(LineReader &r, const char *s, char *last) {
  int lines = 0;
  for (const char *p = s; *p; p++) {
    if (r.feed(static_cast<uint8_t>(*p))) {
      lines++;
      strcpy(last, r.line());
    }
  }
  return lines;
}

static void test_line_reader() {
  LineReader r;
  char last[200] = "";
  TEST_ASSERT_EQUAL(2, feedAll(r, "PING\r\nSTATE idle\n\n\r", last));
  TEST_ASSERT_EQUAL_STRING("STATE idle", last);

  char longLine[200];
  memset(longLine, 'A', 121);
  longLine[121] = '\0';
  strcat(longLine, "\nPING\n");
  TEST_ASSERT_EQUAL(1, feedAll(r, longLine, last));   // the 121-byte line is dropped whole
  TEST_ASSERT_EQUAL_STRING("PING", last);

  char exact[200] = "TEXT ";
  memset(exact + 5, 'b', 115);
  exact[120] = '\0';
  strcat(exact, "\n");
  TEST_ASSERT_EQUAL(1, feedAll(r, exact, last));      // exactly 120 bytes is accepted
  TEST_ASSERT_EQUAL(120, (int)strlen(last));
  TEST_ASSERT_EQUAL(CmdType::Text, parseLine(last, strlen(last)).type);
}

static void test_choose_look() {
  TEST_ASSERT_EQUAL(Look::Waiting, chooseLook(State::Idle, false, 0));
  TEST_ASSERT_EQUAL(Look::Scanning, chooseLook(State::Scanning, true, 9999));
  TEST_ASSERT_EQUAL(Look::Waiting, chooseLook(State::Scanning, true, 10000));
  TEST_ASSERT_EQUAL(Look::Waiting, chooseLook(State::Fixing, true, 60000));
  TEST_ASSERT_EQUAL(Look::Done, chooseLook(State::Done, true, 600000));
  TEST_ASSERT_EQUAL(Look::Attention, chooseLook(State::Attention, true, 600000));
  TEST_ASSERT_EQUAL(Look::Error, chooseLook(State::Error, true, 600000));
}

static int sum(RGB c) { return c.r + c.g + c.b; }

static void test_lights() {
  // never brighter than the cap
  for (int l = 0; l <= static_cast<int>(Look::Waiting); l++)
    for (uint32_t t = 0; t < 40000; t += 37) {
      RGB c = lightFor(static_cast<Look>(l), t, 48);
      TEST_ASSERT_TRUE(c.r <= 48 && c.g <= 48 && c.b <= 48);
    }
  // done: steady for 30 s, then dimmer, and green
  RGB a = lightFor(Look::Done, 1000), b = lightFor(Look::Done, 29000), d = lightFor(Look::Done, 40000);
  TEST_ASSERT_EQUAL(sum(a), sum(b));
  TEST_ASSERT_TRUE(sum(d) > 0 && sum(d) < sum(a));
  TEST_ASSERT_TRUE(a.g > a.r && a.g > a.b);
  // attention blinks red
  RGB on = lightFor(Look::Attention, 100), off = lightFor(Look::Attention, 400);
  TEST_ASSERT_TRUE(on.r > 0 && on.g == 0 && on.b == 0);
  TEST_ASSERT_EQUAL(0, sum(off));
  // error alternates red / amber
  RGB r1 = lightFor(Look::Error, 100), r2 = lightFor(Look::Error, 600);
  TEST_ASSERT_TRUE(r1.g == 0 && r2.g > 0 && r2.r > 0);
  // scanning is blue, fixing amber, idle white-ish, waiting gentle
  RGB s = lightFor(Look::Scanning, 300);
  TEST_ASSERT_TRUE(s.b > s.r && s.b > s.g);
  RGB f = lightFor(Look::Fixing, 500);
  TEST_ASSERT_TRUE(f.r > f.g && f.g > f.b);
  RGB i = lightFor(Look::Idle, 2500);
  TEST_ASSERT_TRUE(i.r > 0 && i.g > 0 && i.b > 0);
  for (uint32_t t = 0; t < 12000; t += 50) TEST_ASSERT_TRUE(sum(lightFor(Look::Waiting, t)) < sum(lightFor(Look::Done, 0)));
}

static void test_faces_and_labels() {
  TEST_ASSERT_EQUAL(Face::Focused, faceFor(Look::Scanning));
  TEST_ASSERT_EQUAL(Face::Worried, faceFor(Look::Error));
  TEST_ASSERT_EQUAL(Face::Proud, faceFor(Look::Done));
  TEST_ASSERT_EQUAL(Face::Happy, faceFor(Look::Idle));
  TEST_ASSERT_EQUAL_STRING("Look here", lookLabel(Look::Attention));
  TEST_ASSERT_EQUAL_STRING("scanning", stateName(State::Scanning));
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_state_ok);
  RUN_TEST(test_state_rejected);
  RUN_TEST(test_text);
  RUN_TEST(test_ping_and_junk);
  RUN_TEST(test_line_reader);
  RUN_TEST(test_choose_look);
  RUN_TEST(test_lights);
  RUN_TEST(test_faces_and_labels);
  return UNITY_END();
}
