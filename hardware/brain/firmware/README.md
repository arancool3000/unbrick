# Unbrick Brain firmware

The **brain** is an optional extra inside the Unbrick stick: an ESP32-S3 Super Mini that shows
what Unbrick is doing with its RGB light, and on a small screen if one is fitted, where Stash
(the Unbrick mascot) reacts to each state. The stick works the same without it.

## What it is allowed to be

- To the computer it is **only a USB serial port** (CDC) named **"Unbrick Brain"**. It is never a
  keyboard, a mouse or a storage drive, so it cannot type commands or hide files.
- It only listens for three short commands (below) and answers only `PING`. Everything else is ignored.
- **Its firmware cannot be changed over that serial port.** The usual tricks that reboot an ESP32
  into its updater (opening the port at 1200 baud, toggling DTR/RTS) are switched off, and the
  chip's built-in USB debug port is not connected while the firmware runs. The normal way to update
  it is to **hold BOOT while plugging it in** (see Flashing).
- **One gap at power-up (no firmware can close it).** For a fraction of a second after the board
  gets power, before the firmware starts, the chip's own "USB JTAG/serial debug unit" is on the USB
  pins. Software on the computer that watches for it and acts at once could reset the chip into its
  updater (the same DTR/RTS signal esptool uses) or halt it over JTAG, and flash anything, including
  a keyboard. On a stock board this is a real risk only on a computer that is already compromised by
  someone who knows about the brain. [Hardening](#hardening-optional-secure-boot-and-flash-encryption)
  (secure boot) closes it: the chip then refuses to run any image you did not sign, and USB JTAG is
  switched off for good.
- The brain's USB serial number is a fixed `0`. The chip's built-in debug unit (in that power-up
  moment, and in BOOT mode) reports the chip's MAC address as its serial number; that is fixed in
  the silicon.
- It prints nothing else: no logs, no debug lines, no error messages.

## Hardware

**Board:** ESP32-S3 Super Mini (ESP32-S3FH4R2: 4 MB flash, 2 MB PSRAM unused), USB-C.

| Part | Pin | Notes |
|---|---|---|
| USB D- / D+ | GPIO19 / GPIO20 | native USB, wired to the USB-C socket |
| RGB LED (WS2812) | GPIO48 | onboard; brightness is capped at about 20 % because full power is blinding |
| BOOT button | GPIO0 | held at plug-in: firmware update mode. Pressed while running: self-test on/off |
| RST button | EN | restarts the board |

**0.96" SSD1306 OLED, 128x64, I2C** (build `screen`, detected automatically at power-up):

| OLED | Super Mini |
|---|---|
| VCC | 3V3 |
| GND | GND |
| SDA | GPIO8 |
| SCL | GPIO9 |

Address 0x3C (or 0x3D). Most OLED modules already have pull-up resistors. If nothing answers on
I2C at power-up, the brain quietly runs as a light only.

**1.47" ST7789 IPS, 172x320, SPI** (build `screen-st7789`):

| ST7789 | Super Mini |
|---|---|
| VCC | 3V3 |
| GND | GND |
| SCL / SCK | GPIO12 |
| SDA / MOSI | GPIO11 |
| CS | GPIO10 |
| DC | GPIO13 |
| RST | GPIO7 |
| BL (backlight) | GPIO6 |

An SPI screen cannot be asked whether it is there, so this one is a build option rather than
auto-detected. All pins are on the side headers; none are strapping pins (0, 3, 45, 46) or the
USB pins.

## Building

PlatformIO, Arduino framework (arduino-esp32 2.0.17 through `espressif32@6.13.0`), TinyUSB.
No binaries are kept in the repository; build them yourself:

```bash
cd hardware/brain/firmware
python3 -m venv .venv && .venv/bin/pip install platformio   # once
.venv/bin/pio run -e light            # LED only
.venv/bin/pio run -e screen           # LED + SSD1306 OLED (auto-detected)
.venv/bin/pio run -e screen-st7789    # LED + ST7789 colour screen
.venv/bin/pio test -e native          # protocol and light-pattern tests, on this computer
python3 tools/check_usb.py            # each built firmware: USB serial port only, nothing else
```

`check_usb.py` reads the symbols linked into each `firmware.elf` and fails if a keyboard/mouse,
storage, updater (DFU), vendor/WebUSB or MIDI USB class is in it. Run it after any change: the
`#error` in `main.cpp` only catches the build flags, not a USB class added in code.

The first build downloads the ESP32 toolchain and framework (about 2 GB, kept in ~/.platformio). The finished image is
`.pio/build/<env>/firmware.bin`.

The `screen` build is the one to use if you might add an OLED later: with no OLED it behaves
exactly like `light`.

## Flashing (and the only way to update it)

1. Unplug the board.
2. **Hold BOOT**, plug it in, let go of BOOT. It is now in the chip's update mode (it shows up as
   "USB JTAG/serial debug unit", not as "Unbrick Brain").
3. `.venv/bin/pio run -e screen -t upload` (or `light` / `screen-st7789`).
4. Unplug and plug back in (or press RST). It now shows up as "Unbrick Brain".

Without step 2 the upload cannot connect: the running firmware refuses to be rebooted into update mode.

## Self-test (no computer needed)

To check a freshly built board, power it from any USB charger or computer and **press BOOT once**
(a short press after it has started). It cycles through every state, about 35 seconds per round,
and repeats: idle, scanning (with a percent bar), fixing, attention, done, done-after-30-s (dimmed),
error, waiting. On a screen it says SELF-TEST and the bottom line names each state.
Press BOOT again to stop. Any command from the computer also stops it.

To start in self-test straight away (handy on a test jig), build with:

```bash
PLATFORMIO_BUILD_FLAGS=-DBRAIN_SELFTEST_AT_BOOT=1 .venv/bin/pio run -e screen -t upload
```

`tools/brain_bench.py` (Mac and Linux, Python 3.5 or newer, standard library only) checks a board
from the computer. It only opens ports whose USB product name is "Unbrick Brain" (ioreg on a Mac,
/sys on Linux), and reports problems as one plain line:

```bash
python3 tools/brain_bench.py --check            # "Found the Unbrick Brain (firmware 1.0.0)."
python3 tools/brain_bench.py --demo             # walks through every state over USB
python3 tools/brain_bench.py "STATE fixing 60" "TEXT Repairing system files"
python3 tools/brain_bench.py --port /dev/cu.usbmodem101 --check   # one port, still PING-checked
```

## Protocol

USB CDC serial; the baud rate does not matter (any except 1200, which some tools use as a reset
signal and which the brain ignores anyway). The computer must hold **DTR on** while the port is
open (Mac and Linux do this when a port is opened; on Windows set `dtr=on`), otherwise the brain
still obeys commands but cannot send `PONG`. `PONG` is also skipped, not queued, if the computer
has stopped reading replies, so a stuck program cannot freeze the light.

One command per line, ended by `\n` (or `\r\n`),
at most **120 bytes**, printable ASCII only. Anything else is ignored with no reply: unknown words,
wrong case, a bad state, a percent outside 0-100, extra words, control bytes, accents, or an
over-long line (dropped whole).

| Command | Effect |
|---|---|
| `STATE <idle\|scanning\|fixing\|attention\|done\|error> [percent]` | Show a state. Percent is 0-100 and optional; leaving it out hides the bar (scanning and fixing then show a sliding "busy" bar). |
| `TEXT <short message>` | One line on the screen, scrolled if long. `TEXT` alone clears it. Kept across state changes. |
| `PING` | Replies `PONG unbrick-brain <fwversion>`, e.g. `PONG unbrick-brain 1.0.0`. |

Resending the same `STATE` does not restart its timing, so the host can resend it as a keep-alive.
**The host should send something at least every few seconds** (`PING` is fine): after **10 s** of
silence the brain shows its gentle waiting pattern instead of idle, scanning or fixing.
Attention, done and error stay on show however long the host is quiet, because they need a
person to look, and a finished job should not turn back into "waiting".

## What it shows

| State | Light | Stash |
|---|---|---|
| idle | slow soft white breathing | happy |
| scanning | blue sweep (quick rise, slow fade) | focused |
| fixing | amber pulse | focused |
| attention | red blink | worried |
| done | steady green for 30 s, then dims | proud |
| error | red and amber alternating | worried |
| waiting (host quiet 10 s, or not yet heard from) | dim lavender glow | happy |

Stash blinks now and then. The faces are 24x24 pixels, drawn by `tools/make_faces.py`, which
writes `src/faces.h` (`python3 tools/make_faces.py --show` prints them in the terminal). Edit the
script, not the header.

## Files

| File | What |
|---|---|
| `platformio.ini` | build options for each variant, pinned versions |
| `src/main.cpp` | USB setup, reading commands, BOOT button, self-test |
| `src/protocol.*` | the line protocol (pure C++, tested on the computer) |
| `src/patterns.*` | light patterns, waiting rule, faces per state (pure C++, tested) |
| `src/display.h` | screen pins and interface; light builds get empty stand-ins |
| `src/display_ssd1306.cpp`, `src/display_st7789.cpp` | the two screens |
| `src/faces.h` | Stash pixel art, generated |
| `test/test_native/` | unit tests (`pio test -e native`) |
| `tools/make_faces.py`, `tools/brain_bench.py` | face generator, bench checker |
| `tools/check_usb.py` | checks built firmware has the USB serial port and nothing else |

## Hardening (optional): secure boot and flash encryption

The protections above stop the *running* firmware from being replaced over USB. Someone with the
board in hand can still hold BOOT and flash anything onto it, including firmware that pretends to
be a keyboard. If the brain ships inside sticks you give to other people, lock it to firmware you
signed with the ESP32-S3's **Secure Boot V2** (RSA-3072), and optionally **flash encryption**
(XTS-AES). Once enabled, the chip refuses to run any image not signed by your key.

**These settings burn eFuses. They cannot be undone.** Lose the signing key and the board can never
be updated again. Try it on a spare board first.

The ready-made Arduino bootloader in PlatformIO has these features off, so a hardened build uses
Arduino as an ESP-IDF component (`framework = arduino, espidf`) with an `sdkconfig.defaults`
like this:

```
CONFIG_SECURE_BOOT=y
CONFIG_SECURE_BOOT_V2_ENABLED=y
CONFIG_SECURE_BOOT_V2_RSA_ENABLED=y
CONFIG_SECURE_BOOT_SIGNING_KEY="brain_signing_key.pem"
CONFIG_SECURE_SIGNED_APPS_NO_SECURE_BOOT=n
# keep BOOT-button updates, but only for signed images and without reading the chip back:
CONFIG_SECURE_UART_ROM_DL_MODE=y
# optional: encrypt the flash as well
CONFIG_SECURE_FLASH_ENC_ENABLED=y
CONFIG_SECURE_FLASH_ENCRYPTION_MODE_RELEASE=y
```

Steps, in outline (follow Espressif's "Secure Boot V2" and "Flash Encryption" guides for ESP32-S3
for the exact commands of your ESP-IDF version):

1. Make a signing key **on a computer that stays offline**, and back it up:
   `espsecure.py generate_signing_key --version 2 --scheme rsa3072 brain_signing_key.pem`.
   **Never commit it** (`*.pem` is ignored in this folder).
2. Build the hardened variant with the settings above. ESP-IDF signs the bootloader and app.
3. Flash once in BOOT mode. On first start the bootloader burns the key digest and turns secure
   boot (and flash encryption) on.
4. Later updates: build and sign with the same key, hold BOOT, flash. Unsigned images will not run.

With secure boot (or flash encryption) on, the bootloader also turns USB JTAG off permanently
unless `CONFIG_SECURE_BOOT_ALLOW_JTAG` is set (leave it unset). Together these close the power-up
gap described at the top: the computer can still reset the chip into its updater in that moment,
but anything it flashes will not run. The debug unit's MAC serial number stays visible; hiding it
means burning `DIS_USB_SERIAL_JTAG`, which changes how BOOT-mode flashing works, so try that only on
a spare board with Espressif's documentation to hand.

The brain keeps no secrets (no keys, no personal data), so flash encryption mainly stops people
reading the firmware out; **secure boot is the part that matters**, because it is what stops a
reflashed brain from becoming a keyboard. `CONFIG_SECURE_DISABLE_ROM_DL_MODE=y` would block
updates completely and is not recommended.

## Limits

- Built and unit-tested on a computer; it has not yet been run on a physical board in this
  repository's history, so check a new board with the self-test.
- The ST7789 build assumes the screen is fitted (SPI cannot be probed).
- Super Mini clones vary. If the light does not come on, check the board's pinout: a few put the
  RGB LED on a different pin (change `kPinRgb` in `src/main.cpp`).
- The hardened (secure boot) build is documented, not provided as a ready build target. Without it,
  see the power-up gap at the top of this page.
- The USB core holds about 256 received bytes. A computer that sends more than that faster than the
  brain reads (it reads every 10 ms) loses bytes, and a line that lost its middle may be ignored or
  read as a different valid command. Send a few short lines at a time.
