#include "obd.h"
#include "dtc_table.h"
#include <string.h>

namespace obd {

bool buildSingleFrame(const uint8_t *payload, uint8_t len, uint8_t out[8]) {
    if (len == 0 || len > 7) return false;
    memset(out, 0x55, 8);
    out[0] = len;
    memcpy(out + 1, payload, len);
    return true;
}

void buildFlowControl(uint8_t out[8]) {
    memset(out, 0x55, 8);
    out[0] = 0x30;  // FC, continue to send
    out[1] = 0x00;  // block size 0: send the rest without waiting
    out[2] = 0x00;  // no minimum gap
}

void IsoTpRx::reset() { len_ = got_ = 0; nextSn_ = 1; active_ = false; }

IsoTpRx::Result IsoTpRx::feed(const uint8_t *d, uint8_t dlc) {
    if (dlc < 1) return IGNORED;
    uint8_t type = d[0] >> 4;
    switch (type) {
    case 0: {  // single frame
        uint8_t n = d[0] & 0x0F;
        if (n == 0 || n > 7 || n + 1 > dlc) { reset(); return ERROR; }
        memcpy(buf_, d + 1, n);
        len_ = got_ = n; active_ = false;
        return COMPLETE;
    }
    case 1: {  // first frame
        if (dlc < 8) { reset(); return ERROR; }
        size_t n = ((size_t)(d[0] & 0x0F) << 8) | d[1];
        if (n < 8 || n > MAX_MSG) { reset(); return ERROR; }
        len_ = n; memcpy(buf_, d + 2, 6); got_ = 6; nextSn_ = 1; active_ = true;
        return SEND_FLOW_CONTROL;
    }
    case 2: {  // consecutive frame
        if (!active_) return IGNORED;
        if ((d[0] & 0x0F) != nextSn_) { reset(); return ERROR; }
        nextSn_ = (nextSn_ + 1) & 0x0F;
        size_t take = len_ - got_;
        if (take > 7) take = 7;
        if ((size_t)(dlc - 1) < take) { reset(); return ERROR; }
        memcpy(buf_ + got_, d + 1, take);
        got_ += take;
        if (got_ >= len_) { active_ = false; return COMPLETE; }
        return IN_PROGRESS;
    }
    default:  // flow control from someone else, or junk
        return IGNORED;
    }
}

void decodeDtc(uint8_t a, uint8_t b, char out[6]) {
    static const char L[] = {'P', 'C', 'B', 'U'};
    static const char H[] = "0123456789ABCDEF";
    out[0] = L[a >> 6];
    out[1] = H[(a >> 4) & 0x03];
    out[2] = H[a & 0x0F];
    out[3] = H[b >> 4];
    out[4] = H[b & 0x0F];
    out[5] = 0;
}

int parseDtcResponse(const uint8_t *m, size_t len, uint8_t mode, Dtc *out, int maxOut) {
    if (len < 2 || m[0] != (uint8_t)(mode + 0x40)) return -1;
    // ISO 15765-4: after the mode byte comes the number of codes, then 2 bytes per code.
    size_t i = 2;
    int n = 0;
    while (i + 1 < len && n < maxOut) {
        if (m[i] || m[i + 1]) decodeDtc(m[i], m[i + 1], out[n++].code);
        i += 2;
    }
    return n;
}

static bool pidReply(const uint8_t *m, size_t len, uint8_t pid, size_t need) {
    return len >= 2 + need && m[0] == 0x41 && m[1] == pid;
}

bool parseMonitorStatus(const uint8_t *m, size_t len, bool *mil, uint8_t *count) {
    if (!pidReply(m, len, 0x01, 4)) return false;
    *mil = m[2] & 0x80;
    *count = m[2] & 0x7F;
    return true;
}
bool parseCoolantC(const uint8_t *m, size_t len, int *c) {
    if (!pidReply(m, len, 0x05, 1)) return false;
    *c = (int)m[2] - 40; return true;
}
bool parseRpm(const uint8_t *m, size_t len, unsigned *rpm) {
    if (!pidReply(m, len, 0x0C, 2)) return false;
    *rpm = (((unsigned)m[2] << 8) | m[3]) / 4; return true;
}
bool parseSpeedKmh(const uint8_t *m, size_t len, unsigned *k) {
    if (!pidReply(m, len, 0x0D, 1)) return false;
    *k = m[2]; return true;
}
bool parseModuleVolts(const uint8_t *m, size_t len, float *v) {
    if (!pidReply(m, len, 0x42, 2)) return false;
    *v = (((unsigned)m[2] << 8) | m[3]) / 1000.0f; return true;
}

bool isNegative(const uint8_t *m, size_t len) { return len >= 1 && m[0] == 0x7F; }

const char *describe(const char *code) {
    unsigned lo = 0, hi = DTC_TABLE_LEN;
    while (lo < hi) {  // table is sorted by the generator
        unsigned mid = (lo + hi) / 2;
        int c = strcmp(code, DTC_TABLE[mid].code);
        if (c == 0) return DTC_TABLE[mid].text;
        if (c < 0) hi = mid; else lo = mid + 1;
    }
    return nullptr;
}

}  // namespace obd
