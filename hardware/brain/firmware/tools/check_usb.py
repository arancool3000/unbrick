#!/usr/bin/env python3
"""Checks built brain firmware for anything but the one USB serial port (standard library only).

    python3 tools/check_usb.py              # every .pio/build/<env>/firmware.elf that exists
    python3 tools/check_usb.py light screen # just these builds

Run it after `pio run`. It lists the symbols linked into each firmware.elf (with the toolchain's nm,
which the first build downloads into ~/.platformio) and fails if a keyboard/mouse (HID), storage (MSC),
updater (DFU), vendor/WebUSB or MIDI USB class made it in, or if the USB serial port's own code or its
reboot switch is missing. The #error in main.cpp only catches the boot-time build flags; this
catches a class added in code. Exit 0 = all clean, 1 = a problem, 2 = nothing to check.
"""
import glob, os, subprocess, sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Linked symbols that would mean the brain can be more than a serial port.
FORBIDDEN = [
    ("USBHID", "a keyboard/mouse (HID) USB class"),
    ("USBHIDKeyboard", "a USB keyboard"),
    ("USBHIDMouse", "a USB mouse"),
    ("USBMSC", "a USB storage (MSC) class"),
    ("FirmwareMSC", "the firmware-update storage drive"),
    ("load_dfu_descriptor", "the USB updater (DFU)"),
    ("load_dfu_ota_descriptor", "the USB updater (DFU)"),
    ("ESPUSB::enableDFU", "the USB updater (DFU)"),
    ("USBVendor", "a vendor/WebUSB class"),
    ("USBMIDI", "a USB MIDI class"),
    ("ESPUSB::webUSB", "WebUSB"),
]
REQUIRED = [
    ("load_cdc_descriptor", "the USB serial port"),
    ("USBCDC::enableReboot", "the switch that turns off reboot-to-updater"),
    ("USBCDC::setTxTimeoutMs", "the short USB write wait"),
]


def find_nm():
    pats = [os.path.expanduser("~/.platformio/packages/toolchain-xtensa-esp32s3/bin/xtensa-esp32s3-elf-nm*")]
    for p in pats:
        for hit in sorted(glob.glob(p)):
            if os.access(hit, os.X_OK):
                return hit
    return None


def symbols(nm, elf):
    p = subprocess.Popen([nm, "-C", elf], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL)
    out = p.communicate(timeout=60)[0].decode("utf-8", "replace")
    names = []
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[1] in "TtWwDdBbRr":
            names.append(parts[2])
    return names


def check(nm, env, elf):
    names = symbols(nm, elf)
    problems = []
    for needle, what in FORBIDDEN:
        if any(n == needle or n.startswith(needle + "::") or n.startswith(needle + "(") for n in names):
            problems.append("contains " + what + " (" + needle + ")")
    for needle, what in REQUIRED:
        if not any(n.startswith(needle) for n in names):
            problems.append("is missing " + what + " (" + needle + ")")
    if problems:
        for p in problems:
            print("%s: %s" % (env, p))
        return False
    print("%s: only the USB serial port, reboot-to-updater off" % env)
    return True


def main(argv):
    nm = find_nm()
    if nm is None:
        print("The ESP32-S3 toolchain is not installed yet: run a firmware build first.")
        return 2
    envs = argv or sorted(os.path.basename(os.path.dirname(p))
                          for p in glob.glob(os.path.join(HERE, ".pio", "build", "*", "firmware.elf")))
    if not envs:
        print("No firmware has been built yet: run `pio run` first.")
        return 2
    ok = True
    for env in envs:
        elf = os.path.join(HERE, ".pio", "build", env, "firmware.elf")
        if not os.path.isfile(elf):
            print("%s: not built yet" % env)
            ok = False
            continue
        try:
            ok = check(nm, env, elf) and ok
        except Exception:
            print("%s: could not read the firmware file" % env)
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(1)
