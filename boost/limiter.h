// Unbrick Boost's sound engine: louder without clipping. Plain C, no allocation, safe on the audio thread.
//   1. deep bass that small speakers can't play is cut (60 Hz), so it doesn't waste their movement
//   2. everything is made louder by `gain`
//   3. a look-ahead limiter sees each peak 5 ms early and turns the volume down smoothly just enough,
//      so the output never passes CEILING. Chopped-off peaks (clipping) are what makes a boost crackle.
#ifndef UNBRICK_LIMITER_H
#define UNBRICK_LIMITER_H
#include <math.h>
#include <string.h>
#define UB_CEILING 0.966f      // -0.3 dB
#define UB_MAX_LOOK 1024       // 5 ms at up to 192 kHz
#define UB_MAX_GAIN 1.953125f  // "125%" on the volume scale Unbrick uses on Linux: 1.25 cubed, +5.8 dB

typedef struct {
    float delay[UB_MAX_LOOK][2];   // the sound, held back 5 ms
    float need[UB_MAX_LOOK];       // sliding minimum of the volume each sample needs (monotonic queue)
    unsigned need_at[UB_MAX_LOOK];
    float smooth[UB_MAX_LOOK];     // moving average of that minimum: a gentle ramp instead of a step
    double sum;
    unsigned head, count, look, n;
    float over;                    // the furthest a peak ever got past the ceiling before the last safety line (tests: about 0)
    float held, release, gain;     // gain = the boost now; it glides so a slider never clicks
    double b0, b1, b2, a1, a2, z[2][2];
} ub_limiter;

static inline void ub_init(ub_limiter *u, double rate) {
    memset(u, 0, sizeof *u);
    u->look = (unsigned)(rate * 0.005); if (u->look < 8) u->look = 8; if (u->look > UB_MAX_LOOK) u->look = UB_MAX_LOOK;
    for (unsigned i = 0; i < u->look; i++) u->smooth[i] = 1;
    u->sum = u->look; u->held = 1; u->gain = 1;
    u->release = (float)(1 - exp(-1 / (rate * 0.15)));
    double w = 2 * M_PI * 60 / rate, c = cos(w), al = sin(w) / (2 * 0.70710678), a0 = 1 + al;
    u->b0 = u->b2 = (1 + c) / 2 / a0; u->b1 = -(1 + c) / a0; u->a1 = -2 * c / a0; u->a2 = (1 - al) / a0;
}

// One stereo sample in, one out (5 ms later). Both sides get the same volume, so the stereo picture stays put.
static inline void ub_step(ub_limiter *u, float target, float in[2], float out[2]) {
    if (!(target >= 1)) target = 1;
    if (target > UB_MAX_GAIN) target = UB_MAX_GAIN;
    u->gain += (target - u->gain) * 0.0005f;
    float x[2], peak = 0;
    for (int c = 0; c < 2; c++) {
        double v = isfinite(in[c]) ? in[c] : 0;
        if (v > 8) v = 8; if (v < -8) v = -8;
        double y = u->b0 * v + u->z[c][0];
        u->z[c][0] = u->b1 * v - u->a1 * y + u->z[c][1];
        u->z[c][1] = u->b2 * v - u->a2 * y;
        x[c] = (float)y * u->gain;
        if (fabsf(x[c]) > peak) peak = fabsf(x[c]);
    }
    float need = peak > UB_CEILING ? UB_CEILING / peak : 1;
    unsigned L = u->look, i = u->n % L;
    while (u->count && u->need[(u->head + u->count - 1) % L] >= need) u->count--;
    if (u->count && u->n - u->need_at[u->head] >= L) { u->head = (u->head + 1) % L; u->count--; }
    unsigned t = (u->head + u->count++) % L; u->need[t] = need; u->need_at[t] = u->n;
    float low = u->need[u->head];
    u->held = low < u->held ? low : u->held + (low - u->held) * u->release;   // down at once, back up slowly
    u->sum += u->held - u->smooth[i]; u->smooth[i] = u->held;
    float g = (float)(u->sum / L);
    unsigned oldest = (u->n + 1) % L;     // written L-1 samples ago
    u->delay[i][0] = x[0]; u->delay[i][1] = x[1];
    for (int c = 0; c < 2; c++) {
        float y = u->delay[oldest][c] * g;
        if (fabsf(y) - UB_CEILING > u->over) u->over = fabsf(y) - UB_CEILING;
        out[c] = y > UB_CEILING ? UB_CEILING : y < -UB_CEILING ? -UB_CEILING : y;   // rounding only; the test checks it's never needed
    }
    u->n++;
}
#endif
