# The Unbrick "brain": a status light and small screen for the stick

The brain is **optional**. Unbrick works fully without it. It adds one thing: a light (and later a tiny screen) that
shows what the repair is doing, so you can walk away and glance back: working, finished, or "come and look".

It is built from a cheap ESP32-S3 microcontroller. The computer being repaired tells it what to show over a plain USB
serial line. It never types, never stores anything, and cannot see or touch the stick's files.

There are three levels. Start with level 1. It costs about £5 and needs no soldering.

| Level | What it is | Soldering | Rough cost |
|---|---|---|---|
| 1. Just a light | A bare ESP32-S3 Super Mini in a second USB port next to the stick | None | £3 to £9 |
| 2. Stick with a light and screen | Hub chip + flash stick + ESP32-S3 + 0.96" OLED in one case, USB-A plug | A little (about 20 joints) | £20 to £35 |
| 3. USB-C version | Level 2 with a USB-C plug (and later a one-board design) | A little more | £22 to £40 |

Prices are typical UK hobby prices, December 2026, including VAT where the seller shows it. They move around; see
"What we could not verify" at the end.

---

## Why the ESP32-S3 must not be the storage itself

The ESP32-S3 has USB built in, so it is tempting to make it *be* the stick. Don't. Its USB runs at **full speed only
(12 Mbit/s), which works out at about 1 MB/s** for files in practice. Booting a rescue system means reading 1 to 2 GB:

| Path | Real speed | Time to read 1.5 GB |
|---|---|---|
| ESP32-S3 as storage (USB full speed) | about 1 MB/s | about 25 minutes |
| Flash stick behind a USB 2.0 hub (high speed, 480 Mbit/s) | 30 to 40 MB/s | under a minute |
| Flash stick plugged straight into a USB 3 port | 100 MB/s or more | 15 seconds |

So the storage is always a **real USB flash controller** (an ordinary stick or flash module), and the ESP32-S3 is a
separate little device beside it. Level 2 and 3 join the two with a hub chip so they share one plug. The price of that
convenience is that the stick runs at USB 2.0 speed inside the case. That is fine for repair work; if you want USB 3
speed, use level 1 (stick and light in separate ports).

---

## Level 1: "Just a light" (no soldering)

### Parts

| Part | Typical price | Where |
|---|---|---|
| ESP32-S3 Super Mini board (USB-C, onboard WS2812 RGB LED) | £3 to £5 from AliExpress-type sellers; £6 to £9.50 from UK marketplace sellers (often shipped from China) | AliExpress, eBay, OnBuy, Amazon |
| Alternative: Waveshare ESP32-S3-Zero (same idea, also has a WS2812 LED) | about £5 to £7 | The Pi Hut |
| USB-A to USB-C cable or adapter (for computers with only USB-A ports, like a 2013 MacBook) | £2 to £4 | anywhere |

The Super Mini's RGB LED is a WS2812 on **GPIO48** on most boards. Some clones differ; the pin is one setting in the
firmware source (`kPinRgb`), so a different pin means rebuilding it. Buy a board that says **ESP32-S3** (not ESP32-C3:
its USB is fixed in hardware and cannot carry the "Unbrick Brain" name the Unbrick program looks for) and preferably
the "FH4R2" chip (4 MB flash, 2 MB PSRAM).

### Wiring

None. Plug it in:

```
   computer
  +-------------------------------+
  |  USB port 1      USB port 2   |
  +-----||---------------||-------+
        ||               ||
   [ Unbrick stick ]  [ cable / adapter ]
   (storage, boots,        ||
    runs the tools)   [ ESP32-S3 Super Mini ]
                        onboard RGB LED (GPIO48)
```

The two are completely separate USB devices. The light only knows what the Unbrick program on the computer sends it.

### Power budget

| Item | Typical | Worst case |
|---|---|---|
| ESP32-S3, radio off, 80 to 160 MHz, USB running | 20 to 40 mA | 60 mA |
| WS2812 LED (firmware caps brightness at about 20%) | 2 to 8 mA | 36 to 60 mA (full white, never used; less at 3.3 V) |
| Board power LED and regulator losses | 2 to 5 mA | 10 mA |
| **Total** | **about 30 to 50 mA** | **about 105 to 130 mA** |

The brain is a USB 2.0 device, so by the USB rules it gets 500 mA on any port, USB 3 ports included (the 900 mA of a
USB 3 port is only for USB 3 devices). That is still lots of margin.

### Case (optional, 3D-printed)

A clip-on sleeve so the board is not loose:

- Inside 24 x 19 x 7 mm (measure your board; most Super Minis are about 23 x 18 mm), walls 1.2 mm, so outside about
  26.5 x 21.5 x 9.5 mm.
- An open end for the USB-C socket (9.5 x 3.8 mm slot).
- Print in white or translucent PLA/PETG, 0.2 mm layers. The LED glows through a 0.8 mm thin spot in the lid
  (a 5 mm circle where the lid is only 2 layers thick) so no hole is needed.
- Two small bumps on the inside walls hold the board by friction. No screws.

### Assembly

1. Flash the brain firmware onto the board (see the firmware folder's instructions; it is a separate part of the
   project). Do this on your own computer, not on a computer you are repairing.
2. Plug it into a spare USB port. The LED should do its "hello" pattern.
3. Run Unbrick. The light changes as the repair runs.
4. Optional: push it into the printed sleeve.

### Level 1 limit you should know about

Out of the box, an ESP32-S3 can be reflashed over USB by any program on the computer it is plugged into. That means a
computer you are repairing, if it is infected, could in theory rewrite the board into something nasty (for example a
fake keyboard) and the next computer you plug it into would get that. The brain firmware already ignores the usual
"reboot into the updater" requests, but for a moment at every power-on the chip's built-in USB debug port appears
before the firmware takes over, and a program that is watching for it can use that moment to start the updater. Level
1 is a prototype. Either lock the board (see "Security" below, which works on level 1 too) or only plug the light into
computers you trust.

---

## Level 2: a stick with a built-in light and screen

One case, one USB-A plug. Inside: a small USB 2.0 hub chip with two devices on it, a flash stick (the real Unbrick
storage) and the ESP32-S3 (the light and screen).

### Choosing the hub chip

All four are 4-port USB 2.0 high-speed hub controllers. For a hand-built level 2 you buy one already on a small board
(a "breakout"); the comparison matters most for a custom board later (level 3).

| Chip | Price, one chip (LCSC) | Availability | External parts | USB-C friendly? | Notes |
|---|---|---|---|---|---|
| **WCH CH334F** | about US$0.55 to 0.67 (about £0.45 to £0.55) | In stock at LCSC (C5187527, about 11,000 to 15,000 seen); also sold ready-made as the Adafruit CH334F breakouts | Fewest: **no crystal needed** (internal clock, 12 MHz crystal optional), built-in 5V to 3.3V regulator, a few capacitors | Yes: tiny QFN-24 (4 x 4 mm), crystal-free, so it fits a USB-C stick | Our pick for level 2 (via the Adafruit breakout) and level 3 |
| **WCH CH335F** | not confirmed (thought to be close to the CH334F) | Listed at LCSC (C5137013) and JLCPCB assembly | Built-in regulator; crystal-free operation not confirmed for this variant | Yes: QFN-28 (4 x 4 mm) | **Multi-TT**: each port gets its own translator. That only helps when two or more full-speed devices share the hub; the high-speed flash stick never goes through a translator on any of these chips, so for this design multi-TT gains nothing. Check the datasheet before designing it in |
| **Terminus FE1.1s** | about US$0.34 to 0.77 (about £0.30 to £0.60) | In stock at LCSC (SSOP-28 C9359; QFN-24 versions also listed) | Needs a **12 MHz crystal** and its two capacitors, plus decoupling; built-in regulators | Possible, but the crystal adds size | Very common in cheap hubs. Single-TT. One forum report says it misbehaves when devices of different speeds share it (not verified by us); in our use only the ESP32 is full-speed, which is the normal case for a single-TT hub |
| **Genesys GL850G** | about US$0.46 to 0.55 (about £0.35 to £0.45) | In stock at LCSC (GL850G-HHY22, C136617, tens of thousands seen) | Needs a **12 MHz crystal**, a reference resistor and several capacitors; built-in 5V to 3.3V regulator | Larger SSOP-28 package; fits, but not as small | Long track record, well documented. Single-TT |

Ordering single chips from LCSC is cheap per chip but shipping to the UK dominates the cost; it makes sense when you
order a batch or have JLCPCB assemble boards.

**Verdict:** for a hand-built level 2, use the **Adafruit CH334F Mini 2-Port USB Hub Breakout** (US$4.50 at Adafruit,
about £4 to £6 from UK resellers such as Pimoroni or The Pi Hut; 24.0 x 20.1 x 5.0 mm, USB-C or 0.1" header upstream,
downstream ports as solder pads). For a custom board, use the CH334F, or the CH335F if its datasheet confirms
crystal-free operation.

### Parts (level 2, hand-built)

| Part | Typical price | Where |
|---|---|---|
| ESP32-S3 Super Mini | £3 to £9 | as level 1 |
| Adafruit CH334F Mini 2-Port USB Hub Breakout | £4 to £6 | Pimoroni, The Pi Hut, Adafruit |
| 0.96" OLED, 128 x 64, SSD1306, I2C (4-pin) | £4 to £9 (UK); about £2 from AliExpress-type sellers | The Pi Hut, Rapid, RobotShop UK |
| USB flash stick, ideally with a **physical write-protect switch** (for example Netac U335S), 16 to 32 GB | about £10 to £16 (UK stock varies) | eBay, Amazon |
| or: any small USB stick you already have (no write-protect switch) | £4 to £8 | anywhere |
| USB-A male plug breakout board (the stick's plug) | £1 to £2 | eBay, AliExpress, Amazon |
| USB-A female socket breakout board (for the flash stick to plug into) | £1 to £2 | eBay, AliExpress, Amazon |
| USB-C male plug breakout board (plugs into the Super Mini's socket) | £1 to £2 | eBay, AliExpress, Amazon |
| Thin silicone wire (26 to 28 AWG), heat-shrink, 4 x M2 screws | £3 | anywhere |
| 3D-printed case (about 25 g of PLA/PETG) | under £1 of filament | your printer |

Total: about £20 to £35 depending on the flash stick.

### Wiring

Every USB link is four wires: **5V (red), D- (white), D+ (green), GND (black)**. Keep the D- and D+ wires short (under
5 cm) and twisted together loosely. Never swap D+ and D-.

```
  computer USB-A port
          ||
  [ USB-A plug breakout ]
     5V   D-   D+   GND
     |    |    |    |
     |    |    |    |      (4 wires, short, D-/D+ twisted)
     |    |    |    |
  +--+----+----+----+--------------------------------------+
  |  UPSTREAM (0.1" header: 5V D- D+ GND)                  |
  |                                                        |
  |        Adafruit CH334F 2-port hub breakout             |
  |                                                        |
  |  DOWNSTREAM 1 pads          DOWNSTREAM 2 pads          |
  |  5V D- D+ GND               5V D- D+ GND               |
  +--+--+--+--+-----------------+--+--+--+-----------------+
     |  |  |  |                 |  |  |  |
  [ USB-A socket breakout ]   [ USB-C plug breakout ]
          ||                          ||
  [ flash stick ]             [ ESP32-S3 Super Mini ]
   (Unbrick storage,            |     |     |     |
    write-protect switch)      3V3   GND  GPIO8 GPIO9
                                |     |   (SDA) (SCL)
                                |     |     |     |
                              +-+-----+-----+-----+-+
                              | VCC  GND   SDA   SCL |
                              |  0.96" OLED (SSD1306) |
                              +-----------------------+
```

Notes:

- The OLED runs from the Super Mini's **3.3 V** pin, never 5 V on its signal pins. GPIO8 and GPIO9 are a suggestion;
  any two free pins work as long as the firmware is set to match.
- The flash stick and the ESP32 share only **5V and GND**. There is no wire between the ESP32 and the stick's data
  lines. This is the hardware reason the brain cannot read or change the storage (see "Security").
- Some breakouts have their own USB connectors; if yours does, you can use a 10 cm cable on one side instead of
  soldering. Cables make the case bigger.

### A power gotcha: bus-powered hubs and "not enough power"

A hub powered from the computer's port is "bus-powered". By the USB rules it may only promise 100 mA to each device
plugged into it. Many flash sticks ask for 200 to 500 mA when they connect, and some computers then refuse to switch
the stick on (Windows shows "USB hub power exceeded"; Linux logs "insufficient available bus power"). Real power use is
well under the 500 mA limit (table below), so the fixes are:

1. Prefer a flash stick that asks for little power (Linux `lsusb -v` or macOS System Information > USB shows the
   "required" current). Many ask for 100 to 200 mA.
2. On a custom board (level 3), wire the hub chip's self-powered pin so it reports itself as self-powered. This is a
   common trick in single-case devices like this one. It bends the USB rules but is safe here because the total is
   well under 500 mA.
3. Set the ESP32 firmware to ask for 100 mA. **This one is required for level 2, not optional:** the Arduino USB code
   the brain firmware is built on asks for **500 mA** unless told otherwise, so behind a bus-powered hub the computer
   may refuse to switch on the brain itself. The fix is one line in the firmware, `USB.usbPower(100);` before
   `USB.begin();`. Level 1 (straight into the computer) does not need it.

We have not checked how the Adafruit breakout wires this pin. Test with your own stick before closing the case.

### Power budget (level 2)

| Item | Typical | Worst case |
|---|---|---|
| ESP32-S3, Wi-Fi and Bluetooth **off** in firmware, USB running | 20 to 40 mA | 60 mA |
| WS2812 RGB LED (brightness capped in firmware) | 2 to 8 mA | 36 to 60 mA |
| 0.96" OLED, a few lines of text | 6 to 12 mA | 25 to 30 mA (every pixel lit) |
| Hub chip (CH334F class) | 30 to 50 mA | 85 mA (figure listed for the CH335F) |
| Flash stick at USB 2.0 speed, reading | 60 to 150 mA | 200 to 250 mA |
| **Total** | **about 120 to 260 mA** | **about 470 to 490 mA** |

The worst case is every part at maximum at the same moment, which does not happen in practice (the firmware never
lights every pixel and the LED at full white together). It still fits, only just, under a USB 2.0 port's **500 mA**.
The hub is a USB 2.0 device, so 500 mA is also what it is promised on a USB 3 port, including the USB-A ports on 2013
MacBook Air and Pro models (900 mA is only for USB 3 devices). Do not add anything else that draws power. Heat is
about 0.6 to 1.3 W typical and under 2.5 W even in the impossible worst case: the case gets barely warm, so no vents
are needed.

### Case (3D-printed, level 2)

A two-part clamshell, printed flat in PLA or PETG, 0.2 mm layers, 1.6 mm walls (4 perimeters with a 0.4 mm nozzle).

```
  TOP VIEW (lid removed), sizes in mm, outside about 104 x 34 x 18

  +---------------------------------------------------------------------------+
  |      |  +------------+   +-------------+   +---------------------------+  |
  | USB-A|  | plug brk.  |   | CH334F hub  |   | USB-A socket + flash stick|  |
  | plug |  | 15 x 14    |   | 24 x 20     |   | 14 + about 45 long        |  |
  | (12  |  +------------+   +-------------+   |  [write-protect slider]   |  |
  | out) |                                     +---------------------------+  |
  +---------------------------------------------------------------------------+

  SIDE VIEW: two layers
   upper layer (lid side): OLED 27 x 27 module face-up under the window,
                           Super Mini beside it on 3 mm standoffs
   lower layer (base):     plug breakout, hub, socket + stick
```

- **Outside:** about 104 x 34 x 18 mm, plus the 12 mm USB-A plug sticking out. The flash stick sets the length:
  measure yours and change the length. Taking the stick out of its own shell and soldering four wires straight to its
  plug pads (instead of using the socket breakout) shortens the case to about 75 mm.
- **OLED window:** 24 x 13 mm opening over the display's active area (about 22 x 11 mm), with a 26 x 15 mm recess on
  the inside for a 1 mm piece of clear acrylic, glued in. Or print the lid in clear PETG with the window area 2 layers
  thick.
- **LED:** 3 mm hole above the Super Mini's RGB LED, or a 2-layer thin spot if the lid is translucent.
- **Write-protect slider:** 10 x 4 mm slot in the side wall lined up with the stick's switch, so you can flip it with
  a fingernail or a pen.
- **Holding the parts:** printed posts for the hub's mounting holes (M2 screws or melt the post tips), a cradle for
  the stick, and a 2 mm ledge for the OLED. Four M2 x 8 screws close the case, or use snap-fit tabs.
- **Strain relief:** a printed clamp over the USB-A plug breakout, because that end takes all the force when you pull
  the stick out.

### Assembly (level 2)

1. **Test each part alone first.** Plug the flash stick into a computer: does it work? Flash the brain firmware onto
   the Super Mini and plug it in: does the light come on? Plug the hub breakout in with a USB-C cable.
2. **OLED to Super Mini:** four wires (3V3, GND, GPIO8 to SDA, GPIO9 to SCL), about 4 cm long. Plug the Super Mini in
   on its own: the screen should show the "hello" text.
3. **Upstream plug:** solder the USB-A plug breakout to the hub's upstream header (5V, D-, D+, GND). Check with a
   multimeter that 5V and GND are not shorted (should read well above 100 ohms).
4. **Downstream 1:** solder the USB-A socket breakout to downstream port 1.
5. **Downstream 2:** solder the USB-C plug breakout to downstream port 2 and plug it into the Super Mini.
6. **Test before closing:** plug the whole thing into a computer. You should see a new USB drive (the stick) and a new
   serial port (the brain). Run Unbrick and watch the light and screen. Try it on two or three computers, including an
   old one, and check that it can boot (step 8).
7. **Close the case:** fit parts into the base, OLED under the window, screws in. Add the strain-relief clamp.
8. **Boot test:** on a PC, pick the stick from the boot menu (F12 or similar). On an Intel Mac, hold Option at power on.
   Booting from a stick behind a hub works on most computers, but a few old BIOSes are fussy; note any that fail.

---

## Level 3: USB-C version

Same as level 2, but the stick plugs into USB-C ports. There are two ways to build it.

### 3a. Hand-built (like level 2)

Swap the USB-A plug breakout for a **USB-C male plug breakout** that has a **5.1 kilohm resistor from CC to GND**
(many do; check the listing or measure). That resistor is what tells a USB-C port "a device is here, give me power";
without it many USB-C ports never switch on 5 V.

```
  computer USB-C port
          ||
  [ USB-C plug breakout, 5.1k from CC to GND ]
     VBUS  D-(A7)  D+(A6)  GND
      |      |       |      |
  [ CH334F hub breakout upstream header ]   ... rest exactly as level 2
```

Notes:

- A USB-C **plug** carries only one D+/D- pair, so there is nothing to join. (A USB-C **socket** has two pairs, A6/B6
  and A7/B7, which must be joined, and needs a 5.1 kilohm resistor on **each** CC pin.)
- No USB Power Delivery chip is needed. A USB-C port gives at least 500 mA to a USB 2.0 device without any negotiation,
  which covers the power budget above.
- Old computers with only USB-A ports (for example a 2013 MacBook) need a USB-C (socket) to USB-A (plug) adapter.
  Those adapters are outside the USB-C rules because they can let a USB-C device draw too much from a USB-A port; that
  risk does not apply here because this stick never draws more than about 490 mA, but use a well-made one.
- Parts change: USB-C plug breakout about £1 to £3. Everything else and the case are as level 2; the plug opening
  becomes 8.5 x 2.6 mm and the plug sticks out about 6.5 mm.

### 3b. One-board design (later)

A single small circuit board, assembled by a PCB service (for example JLCPCB, which stocks the CH334F and CH335F),
with:

- CH334F (or CH335F) hub, crystal-free, set to report self-powered;
- an ESP32-S3-MINI-1 module (the bare module, no Super Mini board) on downstream port 2, with its WS2812 LED and an
  OLED connector;
- the storage on downstream port 1, either a header for a slim flash module, or a **USB-to-SD card-reader chip with a
  full-size SD socket**, whose lock tab can act as a write-protect switch (how strictly a given reader chip enforces
  the lock tab is not verified; check its datasheet);
- a USB-C plug with the 5.1 kilohm CC resistor; optional USB-A plug on the other end with a slider so only one plug can
  be out at a time (two hosts must never be connected at once).

Estimated board size 50 x 18 mm, case about 62 x 22 x 10 mm. This design is not drawn yet; it is listed so the parts
chosen in level 2 lead somewhere. A USB 3 version (VL817 or GL3523 class hub) is possible but needs careful 5 Gbit/s
board layout and is out of scope.

---

## Security: why the brain does not weaken "the stick cannot be attacked"

Unbrick's promise is that the stick is not a way in, either into the computer being repaired or into the next
computer. The brain keeps that promise because of five rules. The hardware above follows all of them. The firmware
follows rules 1, 3 and 4 today; rule 2 (locking) is a separate step you do once per board, and the full version of it
is not possible yet with the way the firmware is built (see rule 2).

1. **No keyboard, mouse or network device. Ever.** The firmware only shows up as a USB serial port (the "CDC" class
   that Windows 10 and later, macOS and Linux have a built-in driver for). It never presents itself as a keyboard
   (HID), which is how "BadUSB" attacks type commands into a computer. This is a promise of the firmware, not of the
   chip: rewritten firmware could be a keyboard, which is why rule 2 matters. Unbrick's BadUSB guard (on its own
   branch) is an extra layer: on Linux it switches off a new keyboard from a maker of programmable boards, which
   includes the ESP32-S3's maker, or one that types faster than a person. On a Mac it only warns, and a tampered
   board can lie about its maker, so it is a backstop, not the main defence.
2. **Locked firmware.** On the ESP32-S3 you can permanently burn "eFuses" so that:
   - **Secure Boot v2** is on: the chip only runs firmware signed with your key. A program on an infected computer can
     no longer turn the brain into a keyboard, because its firmware would not be signed.
   - **Secure download mode** is on (or download mode is disabled): the USB flashing tool can no longer read the chip
     and is limited to a few safe commands. Signed updates still work. An infected computer could still erase the
     brain's firmware (the light stops working), but it could not make it run anything unsigned.
   - USB JTAG debugging is disabled.
   - **Flash encryption** (optional): the firmware cannot be read out even by someone with the chip in their hands. It
     is not needed for safety because the brain holds no secrets, so it is optional.
   eFuses cannot be undone. Keep your signing key safe and off the stick; if you lose it you can never update that
   board again. Until the eFuses are burned, treat the brain as a prototype (see level 1's limit).

   **Not possible yet with the current firmware build.** The brain firmware is built with PlatformIO's ready-made
   Arduino package, and that package cannot switch Secure Boot on. It needs the firmware moved to a full ESP-IDF build
   with Arduino as a component. Until then, a smaller lock works with the firmware as it is:
   - burn `DIS_USB_SERIAL_JTAG` (switches off the chip's built-in USB debug port, which the firmware does not use; it
     is the port an infected computer could catch at power-on to start the updater) and `DIS_USB_JTAG`;
   - the firmware already ignores the "1200 baud" and DTR/RTS reboot-into-updater requests over its own USB port.
   After that, the updater can only be started by holding the board's BOOT button while plugging it in, which a
   program on the computer cannot do. Updating then means holding BOOT yourself. This is our reading of Espressif's
   documents and has not been tried on a board: burn one spare board first and check it still lights up and can be
   updated with BOOT held.
3. **The storage is out of reach.** In levels 2 and 3 the flash stick and the ESP32 are two separate devices on two
   separate hub ports. USB devices cannot talk to each other; only the computer can talk to each of them. There is no
   wire from the ESP32 to the stick's data lines, only shared 5 V and ground. Even fully taken over, the ESP32 cannot
   read, change or plant files on the stick directly. The only way round is through the computer, for example by
   pretending to be a keyboard and typing commands, which is what rules 1 and 2 stop. In level 1 they are not even in
   the same plug.
4. **The light only shows what the computer tells it.** The brain has no sensors, makes no decisions and sends nothing
   back except "I'm here" and its firmware version. Wi-Fi and Bluetooth are **never switched on** by the firmware
   (and are left out of the build), so it cannot be reached over the air and cannot send anything anywhere. The worst a
   lying computer can do is make the light show the wrong colour; Unbrick's own report on screen stays the source of
   truth.
5. **Physical write-protect switch (option).** With a flash stick that has a write-protect slider, flipping it makes the
   storage read-only in the stick's own controller, so nothing on the computer (and nothing on the brain) can change
   Unbrick's tools. Trade-off: with it on, Unbrick cannot save reports, quarantine files or learned cases to the stick.
   Use it when you only want to look at a computer you suspect is badly infected. How strictly each brand enforces its
   switch is not something we could check.

What the brain does **not** protect against: someone with the stick in their hands and time (they could replace parts
or the whole stick). That is true of every USB stick.

---

## Test bench

A good mix of test computers: one modern PC with USB-C, one older PC with a legacy BIOS, and an old Intel Mac. A 2013
MacBook Air or Pro is ideal: it has USB 3 type A ports (500 mA for USB 2.0 devices like the brain and the level 2 hub),
boots from USB with Option held at power on, and has a built-in driver for USB serial ports, so the brain appears
without installing anything. The newest macOS these models run is macOS 11 Big Sur. Level 1 needs a USB-A to USB-C
cable there. Things to check on each:

- the stick and the brain both appear (macOS: System Information > USB shows the hub with both behind it);
- no "not enough power" warning;
- booting from the stick through the hub works (Ventoy's support on older Intel Macs is not verified; note results);
- the light follows the repair.

---

## What we could not verify (December 2026)

- **Live prices and stock.** Distributor pages did not show live prices to our tools; figures come from recent
  snapshots on LCSC, Adafruit, The Pi Hut, Rapid, RobotShop UK, PriceRunner and OnBuy, and from search listings.
  Dollar prices were converted at roughly £0.75 to £0.80 per US dollar, which we did not check against a live rate.
- **CH334F transaction-translator mode** (single or multi): Adafruit's product page says the chip supports multi-TT;
  not confirmed from the datasheet. It does not matter for this design (one full-speed device). Whether the
  **CH335F** also runs without a crystal is not confirmed.
- **The smaller lock in "Security" rule 2** (`DIS_USB_SERIAL_JTAG`): the eFuse names are checked against ESP-IDF's
  ESP32-S3 eFuse table, but the effect has not been tried on a board.
- **WS2812 worst-case current**: datasheets give about 60 mA at 5 V full white; at 3.3 V it is less. We used the
  range.
- **CH335F price**: not found.
- **FE1.1s and GL850G external parts**: from their published reference designs as we know them (12 MHz crystal and
  built-in regulators); passive values not re-checked. The FE1.1s mixed-speed problem comes from one forum post.
- **ESP32-S3 current**: from third-party measurements of modem-sleep (radio off), 10 to 32 mA depending on clock, not
  from Espressif's own table. Super Mini boards add a little for their power LED and regulator.
- **Super Mini LED pin**: GPIO48 on most boards per several pinout guides; clones vary.
- **Adafruit CH334F breakout**: whether it straps the hub as self- or bus-powered.
- **Netac U335S**: current UK stock (one UK listing at £15.39 was out of stock); how strictly its write-protect switch is
  enforced.
- **Booting through a hub**: works on most computers we know of, but not tested for this build yet.

## Sources

- ESP32-S3 Super Mini pinout and LED: deepbluembedded.com (ESP32-S3 Super Mini pinout), espboards.dev, ESPHome devices
  page for the TENSTAR ESP32-S3 SuperMini.
- ESP32-S3 USB full speed, Secure Boot v2, secure download mode, flash encryption: Espressif ESP32-S3 datasheet and
  ESP-IDF security guides (docs.espressif.com).
- ESP32-S3 current: docs.deneyapkart.org (ESP32-S3 power consumption).
- ESP32-S3 eFuse names: ESP-IDF `components/efuse/esp32s3/esp_efuse_table.csv`. Arduino USB default of 500 mA:
  arduino-esp32 `cores/esp32/USB.cpp`. Secure Boot with PlatformIO's Arduino package: PlatformIO community forum
  threads on Secure Boot for the ESP32-S3.
- CH334F / CH335F: LCSC C5187527 and C5137013, JLCPCB part pages, WCH CH334/CH335 datasheet, Linux kernel binding
  wch,ch334.yaml, Adafruit CH334F breakout guide and product page 5999.
- FE1.1s: LCSC C9359 / C6776948 / C5370767, Digi-Key forum overview, sudomod.com forum thread.
- GL850G: LCSC C136617 / C7501406, Genesys Logic product page, components101.com.
- 0.96" OLED: The Pi Hut, Rapid Online, RobotShop UK; current from DFRobot and Soldered module specs and a published
  bench measurement (preamp.org).
- Netac U335S: eBay and desertcart listings.
