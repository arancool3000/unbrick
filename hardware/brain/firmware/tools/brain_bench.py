#!/usr/bin/env python3
"""Bench tool for a freshly flashed Unbrick Brain (Mac and Linux, standard library only).

    python3 tools/brain_bench.py --check               # is a brain plugged in? prints its version
    python3 tools/brain_bench.py "STATE scanning 40" "TEXT Checking the disk"
    python3 tools/brain_bench.py --demo                # walk through every state from the computer

It finds the brain by asking each USB serial port "PING" and waiting for "PONG unbrick-brain".
Without --check it is silent when no brain is plugged in (the brain is optional), exit code 2.
Not used by the Unbrick app itself; it is for checking a board on the workbench.
"""
import glob, os, select, sys, termios, time

def open_port(path):
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    attrs = termios.tcgetattr(fd)
    attrs[0] = 0                                   # iflag: raw
    attrs[1] = 0                                   # oflag: raw
    attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    attrs[3] = 0                                   # lflag: no echo, no canonical mode
    attrs[4] = attrs[5] = termios.B115200          # ignored by USB CDC, but must not be 1200
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    return fd

def ask(fd, line, wait=0.6):
    os.write(fd, (line + "\n").encode("ascii"))
    end, got = time.time() + wait, b""
    while time.time() < end and b"\n" not in got:
        r, _, _ = select.select([fd], [], [], 0.05)
        if r:
            try: got += os.read(fd, 256)
            except OSError: break
    return got.decode("ascii", "replace").strip()

def linux_product(path):
    """USB product string of a ttyACM port, so other serial gadgets are not poked."""
    try:
        with open("/sys/class/tty/%s/device/../product" % os.path.basename(path)) as f:
            return f.read().strip()
    except OSError:
        return ""

def find_brain():
    ports = sorted(glob.glob("/dev/cu.usbmodem*")) + \
            [p for p in sorted(glob.glob("/dev/ttyACM*")) if linux_product(p) == "Unbrick Brain"]
    for path in ports:
        try:
            fd = open_port(path)
        except OSError:
            continue
        try:
            reply = ask(fd, "PING")
            if reply.startswith("PONG unbrick-brain"):
                return fd, reply
        except OSError:
            pass
        os.close(fd)
    return None, None

def main(argv):
    check = "--check" in argv
    fd, reply = find_brain()
    if fd is None:
        if check: print("No Unbrick Brain is plugged in.")
        return 2
    if check:
        print("Found the Unbrick Brain (firmware " + reply.split()[-1] + ").")
        return 0
    if "--demo" in argv:
        steps = [("idle", None, "Ready"), ("scanning", 25, "Checking the disk"), ("scanning", 70, "Checking files"),
                 ("fixing", 40, "Repairing system files"), ("attention", None, "Please answer the question on screen"),
                 ("error", None, "Something needs a closer look"), ("done", None, "All fixed")]
        for state, pct, text in steps:
            ask(fd, "TEXT " + text, 0.05)
            ask(fd, "STATE " + state + ("" if pct is None else " %d" % pct), 0.05)
            time.sleep(4)
        print("Demo finished. Stop sending for 10 seconds to see the waiting pattern (done stays green).")
        return 0
    for line in argv:
        if line.startswith("--"): continue
        ask(fd, line, 0.6 if line == "PING" else 0.05)
    return 0

if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(1)
