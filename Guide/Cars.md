# Cars: the Car doctor

Unbrick can check a car through its diagnostic (OBD-II) socket. It has been tested with a pretend adapter, not yet on a real
car, so check anything important with a garage. Never use it while driving. You need a cheap adapter that sits between
the car and this computer. Then run **Car doctor** in Unbrick (or `python3 ScanAndFix/cardoctor.py`).

It checks, in order, and stops where something is wrong:

1. an adapter is plugged in (USB, Bluetooth or Wi-Fi)
2. the adapter answers
3. the ignition is on and the car's engine computer answers
4. the battery voltage, and whether the alternator charges with the engine running
5. the check-engine light and every stored, pending and permanent fault code, in plain English, with
   "what to check first" and "can I keep driving"
6. live sensors: the engine warming up (a stuck thermostat), fuel trims (air leaks, leaking injectors),
   the oxygen sensor, the air-flow sensor, and the misfire counters if the car shares them
7. whether the car's own self-tests have finished. US emissions inspections check this. A UK MOT doesn't, but it does
   fail a car whose engine light is on

**Check** only reads. **Fix** reads too, but tries every adapter speed and protocol by hand (for awkward
older cars) and records a longer live-data sample. Neither changes anything on the car.
A report and a spreadsheet (CSV) of the live data are saved in the stick's `Reports` folder.

## Turning the check-engine light off

Only from a terminal, on purpose:

    python3 ScanAndFix/cardoctor.py --clear

It saves the codes and the "freeze frame" (a snapshot of the moment the fault happened) to the report first,
then asks you to type `CLEAR`. Know before you do it:

- **It doesn't fix anything.** If the cause is still there the light comes back.
- It **resets the car's own self-tests**, so a US emissions inspection will turn it away until it has been driven
  normally for a few days. Clear codes after a repair, not to hide a light.
- "Permanent" codes stay until the car has proved the fault is gone. That's by design.
- Most cars only accept it with the engine **off** and the ignition **on**.

## Which adapter to buy (about £10)

Almost every cheap adapter uses (or copies) the ELM327 chip.

| Works well | Avoid |
|---|---|
| USB ELM327 **v1.5** with a **PIC18F25K80** chip (often sold as "v1.5 PIC18F25K80", with an on/off switch on some) | Adapters saying **v2.1**: usually a poor clone missing commands; many can't talk to older cars |
| Bluetooth ELM327 v1.5 (classic Bluetooth, PIN 1234 or 0000) on Windows and Linux | Bluetooth **LE**-only adapters (iPhone-only types): Unbrick can't use them |
| Wi-Fi ELM327 (join its network "WiFi_OBDII", address 192.168.0.10 port 35000), best for a Mac | Anything that needs an app subscription to work |
| Branded ELM-compatible adapters (OBDLink SX/EX, Vgate vLinker FS USB) if you want reliable | "Free tuning" or "chip tuning" boxes: not diagnostic adapters |

- USB adapters on Windows may need the chip maker's driver: **CH340** (wch-ic.com) or **CP210x** (silabs.com).
  Macs and Linux usually have them built in.
- A **Mac** can't pair classic Bluetooth OBD adapters reliably: use USB or Wi-Fi on a Mac.
- Leaving an adapter plugged in for days can drain the battery. Unplug it after.

## Where's the socket?

A 16-pin, D-shaped socket **within reach of the driver's seat**, usually:

- under the dashboard, above the pedals, to the right or left of the steering column
- behind a small flap or the fuse box cover by the driver's knee
- in the centre console, near the handbrake or under the ashtray (some VW, Renault, Fiat)

Petrol cars from 2001 and diesels from 2004 in the UK/EU, and all cars from 1996 in the US, have it.
Electric cars have the socket but share little through it beyond the 12 V battery.

## What Unbrick can't do

- **No ECU flashing, remapping or "tuning".** Writing engine software can leave the car undriveable.
- **No keys, immobiliser or alarm work.** Lost keys are a dealer or auto-locksmith job, with proof of ownership.
- **No odometer (mileage) changes.** Ever.
- **No airbag, ABS or gearbox codes beyond the generic ones**, and no brand-specific resets (service light,
  battery registration, DPF forced regeneration, injector coding). Those need a brand-specific tool
  (VCDS for VW group, FORScan for Ford, a garage).
- It can't tell you a part is broken for certain; it tells you where to look first.
