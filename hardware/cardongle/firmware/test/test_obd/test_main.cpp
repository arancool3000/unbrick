// Host tests: ISO-TP reassembly and DTC decoding with realistic frames (pio test -e native)
#include <unity.h>
#include <string.h>
#include "obd.h"

using namespace obd;
void setUp() {}
void tearDown() {}

static void test_decode_letters() {
    char c[6];
    decodeDtc(0x04, 0x20, c); TEST_ASSERT_EQUAL_STRING("P0420", c);
    decodeDtc(0x41, 0x23, c); TEST_ASSERT_EQUAL_STRING("C0123", c);
    decodeDtc(0x92, 0x34, c); TEST_ASSERT_EQUAL_STRING("B1234", c);
    decodeDtc(0xC1, 0x00, c); TEST_ASSERT_EQUAL_STRING("U0100", c);
    decodeDtc(0x24, 0x2F, c); TEST_ASSERT_EQUAL_STRING("P242F", c);
}

static void test_single_frame_mode03() {
    // 7E8: 06 43 02 01 71 03 00 55  -> two stored codes P0171, P0300
    const uint8_t f[8] = {0x06, 0x43, 0x02, 0x01, 0x71, 0x03, 0x00, 0x55};
    IsoTpRx rx;
    TEST_ASSERT_EQUAL(IsoTpRx::COMPLETE, rx.feed(f, 8));
    Dtc d[8];
    TEST_ASSERT_EQUAL(2, parseDtcResponse(rx.message(), rx.length(), 0x03, d, 8));
    TEST_ASSERT_EQUAL_STRING("P0171", d[0].code);
    TEST_ASSERT_EQUAL_STRING("P0300", d[1].code);
    TEST_ASSERT_EQUAL_STRING("Engine running too lean (bank 1)", describe("P0171"));
}

static void test_multi_frame_mode03() {
    // 5 codes = 1 + 1 + 10 = 12 bytes: FF + 1 CF
    const uint8_t ff[8]  = {0x10, 0x0C, 0x43, 0x05, 0x01, 0x71, 0x01, 0x72};
    const uint8_t cf1[8] = {0x21, 0x03, 0x00, 0x04, 0x20, 0xC1, 0x00, 0xAA};
    IsoTpRx rx;
    TEST_ASSERT_EQUAL(IsoTpRx::SEND_FLOW_CONTROL, rx.feed(ff, 8));
    TEST_ASSERT_EQUAL(IsoTpRx::COMPLETE, rx.feed(cf1, 8));
    TEST_ASSERT_EQUAL(12, rx.length());
    Dtc d[8];
    TEST_ASSERT_EQUAL(5, parseDtcResponse(rx.message(), rx.length(), 0x03, d, 8));
    TEST_ASSERT_EQUAL_STRING("P0420", d[3].code);
    TEST_ASSERT_EQUAL_STRING("U0100", d[4].code);
}

static void test_long_message_sequence_wrap() {
    // 120-byte message: FF (6) + 17 CFs (114) -> SN goes 1..15,0,1
    uint8_t msg[120];
    for (int i = 0; i < 120; i++) msg[i] = (uint8_t)i;
    IsoTpRx rx;
    uint8_t f[8] = {0x10, 120};
    memcpy(f + 2, msg, 6);
    TEST_ASSERT_EQUAL(IsoTpRx::SEND_FLOW_CONTROL, rx.feed(f, 8));
    int off = 6, sn = 1;
    IsoTpRx::Result r = IsoTpRx::IN_PROGRESS;
    while (off < 120) {
        f[0] = 0x20 | (sn & 0x0F);
        memset(f + 1, 0xAA, 7);
        memcpy(f + 1, msg + off, 120 - off < 7 ? 120 - off : 7);
        r = rx.feed(f, 8); off += 7; sn++;
    }
    TEST_ASSERT_EQUAL(IsoTpRx::COMPLETE, r);
    TEST_ASSERT_EQUAL_MEMORY(msg, rx.message(), 120);
}

static void test_bad_sequence_is_error() {
    const uint8_t ff[8] = {0x10, 0x0C, 0x43, 0x05, 0x01, 0x71, 0x01, 0x72};
    const uint8_t cf2[8] = {0x22, 0, 0, 0, 0, 0, 0, 0};
    IsoTpRx rx;
    rx.feed(ff, 8);
    TEST_ASSERT_EQUAL(IsoTpRx::ERROR, rx.feed(cf2, 8));
    TEST_ASSERT_EQUAL(IsoTpRx::IGNORED, rx.feed(cf2, 8));  // stray CF after reset
}

static void test_no_codes_and_pending() {
    const uint8_t none[8] = {0x02, 0x43, 0x00, 0x55, 0x55, 0x55, 0x55, 0x55};
    IsoTpRx rx; rx.feed(none, 8);
    Dtc d[4];
    TEST_ASSERT_EQUAL(0, parseDtcResponse(rx.message(), rx.length(), 0x03, d, 4));
    const uint8_t pend[8] = {0x04, 0x47, 0x01, 0x04, 0x42, 0x55, 0x55, 0x55};
    rx.feed(pend, 8);
    TEST_ASSERT_EQUAL(1, parseDtcResponse(rx.message(), rx.length(), 0x07, d, 4));
    TEST_ASSERT_EQUAL_STRING("P0442", d[0].code);
    TEST_ASSERT_EQUAL(-1, parseDtcResponse(rx.message(), rx.length(), 0x03, d, 4));
}

static void test_live_pids() {
    IsoTpRx rx; bool mil; uint8_t n; int c; unsigned u; float v;
    const uint8_t s[8] = {0x06, 0x41, 0x01, 0x83, 0x07, 0xE5, 0x00, 0x55};
    rx.feed(s, 8); TEST_ASSERT_TRUE(parseMonitorStatus(rx.message(), rx.length(), &mil, &n));
    TEST_ASSERT_TRUE(mil); TEST_ASSERT_EQUAL(3, n);
    const uint8_t t[8] = {0x03, 0x41, 0x05, 0x7B, 0x55, 0x55, 0x55, 0x55};
    rx.feed(t, 8); TEST_ASSERT_TRUE(parseCoolantC(rx.message(), rx.length(), &c)); TEST_ASSERT_EQUAL(83, c);
    const uint8_t r[8] = {0x04, 0x41, 0x0C, 0x0B, 0xB8, 0x55, 0x55, 0x55};
    rx.feed(r, 8); TEST_ASSERT_TRUE(parseRpm(rx.message(), rx.length(), &u)); TEST_ASSERT_EQUAL(750, u);
    const uint8_t k[8] = {0x03, 0x41, 0x0D, 0x32, 0x55, 0x55, 0x55, 0x55};
    rx.feed(k, 8); TEST_ASSERT_TRUE(parseSpeedKmh(rx.message(), rx.length(), &u)); TEST_ASSERT_EQUAL(50, u);
    const uint8_t b[8] = {0x04, 0x41, 0x42, 0x37, 0x6E, 0x55, 0x55, 0x55};
    rx.feed(b, 8); TEST_ASSERT_TRUE(parseModuleVolts(rx.message(), rx.length(), &v));
    TEST_ASSERT_FLOAT_WITHIN(0.001, 14.190, v);
    const uint8_t neg[8] = {0x03, 0x7F, 0x01, 0x12, 0x55, 0x55, 0x55, 0x55};
    rx.feed(neg, 8); TEST_ASSERT_TRUE(isNegative(rx.message(), rx.length()));
}

static void test_request_frames() {
    uint8_t f[8]; const uint8_t q[] = {0x01, 0x0C};
    TEST_ASSERT_TRUE(buildSingleFrame(q, 2, f));
    const uint8_t want[8] = {0x02, 0x01, 0x0C, 0x55, 0x55, 0x55, 0x55, 0x55};
    TEST_ASSERT_EQUAL_MEMORY(want, f, 8);
    buildFlowControl(f);
    TEST_ASSERT_EQUAL_HEX8(0x30, f[0]);
    TEST_ASSERT_EQUAL_HEX32(0x7E0, requestIdFor(0x7E8));
    TEST_ASSERT_NULL(describe("P9999"));
    TEST_ASSERT_NOT_NULL(describe("U0001"));
}

int main() {
    UNITY_BEGIN();
    RUN_TEST(test_decode_letters);
    RUN_TEST(test_single_frame_mode03);
    RUN_TEST(test_multi_frame_mode03);
    RUN_TEST(test_long_message_sequence_wrap);
    RUN_TEST(test_bad_sequence_is_error);
    RUN_TEST(test_no_codes_and_pending);
    RUN_TEST(test_live_pids);
    RUN_TEST(test_request_frames);
    return UNITY_END();
}
