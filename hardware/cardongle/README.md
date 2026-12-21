# Unbrick car dongle

A small box that plugs into your car's OBD-II socket, finds out why the engine warning lamp is on,
and tells you in plain English on a tiny screen. No laptop, no phone, no app, no account.

It is built from the same ESP32-S3 Super Mini and 0.96" OLED as the [Unbrick brain](../brain/),
plus a cheap CAN transceiver and an OBD-II plug.

## What it can and can't do

**Can:**
- Read **engine and emissions fault codes** (stored and pending) using standard OBD-II over CAN
  (ISO 15765-4, 11-bit IDs, 500 kbit/s). That covers most petrol and diesel cars sold in the UK/EU
  from about 2008 onwards (and US cars from 2008), for example a 2015-16 Mercedes GLE (W166).
- Show each code (P0420 etc.) with a short plain-English description from a built-in list of
  common generic codes. Codes not in the list still show the code plus a general category.
- Show whether the engine lamp (MIL) is on, live coolant temperature, engine rpm, speed and
  battery/charging voltage.
- Clear codes, **only** after a long press and a second confirming press (see below).

**Can't:**
- Read manufacturer-only modules: **airbag (SRS), ABS, gearbox, body, parking sensors** etc. Those
  use manufacturer protocols, not standard OBD-II. (A "U" or "P0700" code can hint that another
  module has a fault, but it can't tell you what.)
- Talk to older cars that use K-line / ISO 9141 / KWP2000 / J1850 instead of CAN, or cars that
  use 29-bit CAN IDs or 250 kbit/s (rare; some vans/trucks).
- Fix anything. A code tells you where to look, not which part to buy. "P0171 lean" can be a
  vacuum leak, a dirty air-flow sensor, or a weak fuel pump.

## Safety

- **Read-only by default.** The firmware only ever sends standard OBD-II requests (mode 01 status
  and live values, mode 03 stored codes, mode 07 pending codes) to the broadcast address 0x7DF,
  plus the ISO-TP "carry on" flow-control frame that multi-frame replies require. It never writes
  settings, never programs anything, never sends manufacturer commands.
- **Clearing codes (mode 04) is the one exception** and needs: long press (1.5 s) on the codes
  screen, an "are you sure" screen, then a second press within 8 seconds. Doing nothing cancels.
  Clearing also wipes the emissions readiness results, so the car may fail an MOT emissions test
  until it has been driven for a while. Do it with the engine off and ignition on.
- **Unplug it when parked for long.** The OBD socket's +12 V is live even with the car off, and
  the dongle draws roughly 50-100 mA; over a week or two that can flatten a battery.
- Don't plug or unplug while driving, and don't let wires dangle near the pedals.

## Parts (typical UK prices, 2026, from common hobby sellers such as The Pi Hut, Pimoroni, Amazon, eBay, AliExpress)

| Part | Notes | Approx. |
|---|---|---|
| ESP32-S3 Super Mini | Same board as the brain | £5-8 |
| SN65HVD230 CAN transceiver module | 3.3 V, often sold as "VP230 CAN board" | £2-4 |
| SSD1306 0.96" OLED, I2C, 128x64 | 4-pin (VCC GND SCL SDA) | £3-5 |
| OBD-II male plug with wire tails, or a 16-pin OBD-II "pigtail" cable | Make sure pins 4, 5, 6, 14, 16 are wired | £3-6 |
| 12 V to 5 V buck converter, wide input (e.g. MP1584 or LM2596 module, or a car USB-charger board) | Input rated to at least 28 V | £2-4 |
| 1 A fuse + inline holder (or a 500 mA polyfuse) | On the +12 V line | £1-2 |
| TVS diode SMBJ24A (or P6KE24A) | Across the 12 V input after the fuse, against spikes | <£1 |
| Tactile push button (6 mm or panel-mount) | One button | <£1 |
| Small plastic project box, ~70x40x25 mm | Or a 3D-printed case | £2-4 |
| Hook-up wire, heat-shrink | | £1-2 |

**Total about £20-35.**

## OBD-II socket pinout (looking at the car's socket)

```
   ___________________________________
   \  1   2   3   4   5   6   7   8  /
    \ 9  10  11  12  13  14  15  16 /
     \_____________________________/

   4  = chassis ground          6  = CAN-H (ISO 15765-4)
   5  = signal ground          14  = CAN-L (ISO 15765-4)
  16  = +12 V battery (always live, even with ignition off)
```

## Wiring

```
 OBD-II plug                                     ESP32-S3 Super Mini
 -----------                                     -------------------
 pin 16 (+12V) --[1 A fuse]--+--> BUCK IN+
                             |
                          [TVS SMBJ24A]           BUCK OUT+ (5 V) --> 5V pin
                             |
 pin 4 + pin 5 (GND) --------+--> BUCK IN-  ----  BUCK OUT- -------> GND

                       SN65HVD230 module
 pin 6  (CAN-H) -----> CANH        3V3 <-------- 3V3
 pin 14 (CAN-L) -----> CANL        GND <-------- GND
                                   CTX (TX) <--- GPIO5
                                   CRX (RX) ---> GPIO6

                       SSD1306 OLED
                                   VCC <-------- 3V3
                                   GND <-------- GND
                                   SDA <-------- GPIO8   (same as the brain)
                                   SCL <-------- GPIO9

                       Push button
                                   one leg <---- GPIO4
                                   other leg --> GND     (internal pull-up used)
```

Notes:
- **Set the buck converter to 5.0 V before connecting the ESP32** (adjustable modules often
  arrive set to 12 V+). Measure with a multimeter.
- Car electrics are rough: about 12.6 V parked, **13.8-14.4 V with the engine running**, and
  spikes far higher during cranking or load dumps. That is why there is a fuse first, a TVS diode
  across the input, and a buck converter rated well above 14.4 V. Never feed car +12 V to the
  ESP32 or the transceiver directly.
- Many SN65HVD230 modules have a 120 ohm terminating resistor (often marked R2 or "120"). The
  car's bus is already terminated; the extra resistor is usually tolerated on short OBD cables, but
  if you get errors, remove or cut it.
- Keep CAN-H/CAN-L as a twisted pair, short (under 30 cm).
- Don't power the ESP32 from USB and the car at the same time unless your buck board's output
  can tolerate it; for flashing, unplug from the car.

## Enclosure idea

A small ABS project box with the OBD-II plug glued or screwed into one end (or a short pigtail
cable out of a cable gland), the OLED behind a rectangular window cut in the lid, and the button
through a 6-7 mm hole next to it. Hot-glue the boards to the floor of the box. Keep the box light;
a heavy dongle hanging off the socket under the dashboard can be knocked by your knee.

## Using it

1. Plug it into the OBD socket (usually under the dashboard, driver's side, near the steering
   column). Turn the ignition on (engine can be off or running).
2. It shows "Waiting for car...", listens to the bus for a moment, then asks the engine computer
   for its status every 2 seconds until something answers.
3. The **codes screen** shows how many codes there are, whether the engine lamp is on, and each
   code with its description. Stored codes first, then pending (seen once, not yet confirmed).
4. **Short press:** next code; after the last code, on to the live data screen, then battery
   voltage, then back to codes.
5. **Long press on the codes screen:** "CLEAR ALL CODES?" Press again within 8 s for yes.

## Firmware

PlatformIO project in [`firmware/`](firmware/). It uses the ESP32's built-in CAN controller (TWAI
driver) directly; no extra CAN library.

```
cd firmware
pio run -e dongle                 # build
pio run -e dongle -t upload       # flash over USB (unplugged from the car)
pio test -e native                # host tests: ISO-TP reassembly, DTC decoding, PID maths
```

If you don't have PlatformIO: `python3 -m venv .venv && .venv/bin/pip install platformio`, then use
`.venv/bin/pio`.

- `src/obd.cpp`, `src/obd.h`: pure logic (ISO-TP single/first/consecutive frames, flow control,
  DTC decoding, PID formulas). No Arduino code, so it is unit-tested on the computer.
- `src/main.cpp`: CAN driver, screen, button.
- `data/dtc_codes.csv`: the plain-English code list (`code,description`). It is meant to be shared
  with other Unbrick tools (e.g. the laptop car doctor). After editing it run
  `python3 tools/gen_dtc_table.py` to regenerate `src/dtc_table.h`.

## Not yet tested on a real car

The protocol code is tested against realistic recorded-style CAN frames on the computer, and the
firmware compiles, but it has not yet been run on hardware or in a car. Things to check first time:
that the transceiver's TX/RX labels match your module, the buck converter's output voltage, and
that your car answers on 0x7E8 (most do).
