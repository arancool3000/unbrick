// Pure OBD-II / ISO-TP logic for the Unbrick car dongle. No Arduino code in here, so it
// builds and is tested on the computer too (pio test -e native).
#pragma once
#include <stdint.h>
#include <stddef.h>

namespace obd {

// 11-bit IDs from ISO 15765-4
static const uint32_t FUNCTIONAL_REQ_ID = 0x7DF;  // "any engine computer, answer this"
static const uint32_t RESP_ID_FIRST = 0x7E8;      // replies come from 0x7E8..0x7EF
static const uint32_t RESP_ID_LAST = 0x7EF;
static const size_t MAX_MSG = 256;                // plenty for 3 bytes/DTC * ~80 codes

inline bool isResponseId(uint32_t id) { return id >= RESP_ID_FIRST && id <= RESP_ID_LAST; }
// the physical address to send flow-control to: reply ID minus 8 (0x7E8 -> 0x7E0)
inline uint32_t requestIdFor(uint32_t respId) { return respId - 8; }

// Builds a single-frame request (8 bytes, padded with 0x55 as is customary). Returns false if
// the payload does not fit in one frame (> 7 bytes).
bool buildSingleFrame(const uint8_t *payload, uint8_t len, uint8_t out[8]);

// Flow control "clear to send, send everything, no gap".
void buildFlowControl(uint8_t out[8]);

// Reassembles one ISO-TP message from one sender.
class IsoTpRx {
public:
    enum Result { IGNORED, IN_PROGRESS, SEND_FLOW_CONTROL, COMPLETE, ERROR };
    IsoTpRx() { reset(); }
    void reset();
    Result feed(const uint8_t *data, uint8_t dlc);
    const uint8_t *message() const { return buf_; }
    size_t length() const { return len_; }

private:
    uint8_t buf_[MAX_MSG];
    size_t len_;       // total expected
    size_t got_;       // received so far
    uint8_t nextSn_;
    bool active_;
};

struct Dtc {
    char code[6];  // "P0420"
};

// Two raw bytes -> "P0420" etc.
void decodeDtc(uint8_t a, uint8_t b, char out[6]);

// Parses a mode 03 / 07 / 0A response (0x43/0x47/0x4A, count, pairs...). Zero pairs are padding
// and skipped. Returns number of codes written (<= maxOut), or -1 if this is not such a response.
int parseDtcResponse(const uint8_t *msg, size_t len, uint8_t expectedMode, Dtc *out, int maxOut);

// Mode 01 PID 01: lamp on/off and stored-code count. Returns false if not that response.
bool parseMonitorStatus(const uint8_t *msg, size_t len, bool *milOn, uint8_t *count);

// Mode 01 live values. Return false if msg is not a reply for that PID.
bool parseCoolantC(const uint8_t *msg, size_t len, int *degC);      // PID 05
bool parseRpm(const uint8_t *msg, size_t len, unsigned *rpm);       // PID 0C
bool parseSpeedKmh(const uint8_t *msg, size_t len, unsigned *kmh);  // PID 0D
bool parseModuleVolts(const uint8_t *msg, size_t len, float *volts);// PID 42

// "Mode 7F" negative response?
bool isNegative(const uint8_t *msg, size_t len);

// Plain English text for a code, or nullptr if not in the built-in table.
const char *describe(const char *code);

}  // namespace obd
