// cc -O2 -Wall -o t boost/test_limiter.c -lm && ./t      Exit 0 = every promise holds.
#include "limiter.h"
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
static int bad; static void want(int ok, const char *what, double got) { printf("  %s  %s (%.4f)\n", ok ? "ok  " : "FAIL", what, got); bad += !ok; }
static ub_limiter u;
static double rnd(void) { return rand() / (double)RAND_MAX * 2 - 1; }
// loudness of one tone inside a signal, and everything that isn't that tone (crackle)
static void tone(const float *y, int n, double w, double *amp, double *rest) {
    double s = 0, c = 0, e = 0; for (int i = 0; i < n; i++) { s += y[i] * sin(w * i); c += y[i] * cos(w * i); }
    s *= 2.0 / n; c *= 2.0 / n; for (int i = 0; i < n; i++) { double d = y[i] - s * sin(w * i) - c * cos(w * i); e += d * d; }
    *amp = sqrt(s * s + c * c); *rest = sqrt(e / n) / (*amp / sqrt(2));
}
int main(void) {
    double rates[] = {44100, 48000, 96000, 192000}; static float y[192000 * 3];
    for (int r = 0; r < 4; r++) {
        double fs = rates[r]; int n = (int)fs; printf("%.0f Hz\n", fs);
        double a, d; float in[2], out[2];
        // quiet sound: exactly the promised boost, and clean
        ub_init(&u, fs); double w = 2 * M_PI * 1000 / fs;
        for (int i = 0; i < 3 * n; i++) { in[0] = in[1] = (float)(0.1 * sin(w * i)); ub_step(&u, UB_MAX_GAIN, in, out); y[i] = out[0]; }
        tone(y + 2 * n, n, w, &a, &d); want(fabs(20 * log10(a / 0.1) - 5.81) < 0.05, "quiet sound is 5.8 dB louder", 20 * log10(a / 0.1)); want(d < 0.001, "and undistorted", d);
        // full-volume sound: held under the ceiling and still clean, where a plain boost would be chopped off
        ub_init(&u, fs); double cr = 0;
        for (int i = 0; i < 3 * n; i++) { in[0] = in[1] = (float)sin(w * i); ub_step(&u, UB_MAX_GAIN, in, out); y[i] = out[0]; }
        tone(y + 2 * n, n, w, &a, &d); want(d < 0.01, "full-volume tone stays clean", d);
        for (int i = 0; i < n; i++) { double v = 1.953 * sin(w * i); y[i] = (float)(v > 1 ? 1 : v < -1 ? -1 : v); } tone(y, n, w, &a, &cr); want(cr > 0.1, "(a plain boost distorts it this much)", cr);
        // the worst things that can arrive: bangs, noise, clicks, rubbish numbers. Before the last safety line, too.
        ub_init(&u, fs); float top = 0; srand(1);
        for (int i = 0; i < 3 * n; i++) {
            float loud = (i / (n / 7)) % 2 ? 1 : 0.02f; in[0] = (float)(rnd() * loud); in[1] = i % 997 == 0 ? -1 : (float)(rnd() * loud * 0.3);
            if (i % 50021 == 0) in[0] = NAN; if (i % 70001 == 0) in[1] = INFINITY;
            ub_step(&u, UB_MAX_GAIN, in, out); for (int c = 0; c < 2; c++) { if (!(fabsf(out[c]) <= UB_CEILING)) top = 9; if (fabsf(out[c]) > top) top = fabsf(out[c]); }
        }
        want(top <= UB_CEILING, "bangs, clicks and bad numbers never pass the ceiling", top); want(u.over < 1e-4, "and the smooth limiter does it all: nothing is chopped", u.over);
        // asked for too much
        ub_init(&u, fs); for (int i = 0; i < 3 * n; i++) { in[0] = in[1] = (float)(0.1 * sin(w * i)); ub_step(&u, 50, in, out); y[i] = out[0]; }
        tone(y + 2 * n, n, w, &a, &d); want(a < 0.2, "asked for 50x, it stops at 125%", a / 0.1);
        clock_t t0 = clock(); for (int i = 0; i < 3 * n; i++) { in[0] = in[1] = (float)sin(w * i); ub_step(&u, UB_MAX_GAIN, in, out); y[i] = out[0]; }
        double cpu = (clock() - t0) / (double)CLOCKS_PER_SEC / 3 * 100; want(cpu < 5, "processor use, % of one core", cpu);
    }
    puts(bad ? "FAILED" : "all good"); return bad != 0;
}
