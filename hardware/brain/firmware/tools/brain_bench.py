#!/usr/bin/env python3
"""Bench tool for a freshly flashed Unbrick Brain (Mac and Linux, standard library only, Python 3.5+).

    python3 tools/brain_bench.py --check               # is a brain plugged in? prints its version
    python3 tools/brain_bench.py "STATE scanning 40" "TEXT Checking the disk"
    python3 tools/brain_bench.py --demo                # walk through every state from the computer
    python3 tools/brain_bench.py --port /dev/cu.usbmodem101 --check   # one port only (still PING-checked)

It only talks to serial ports whose USB product name is "Unbrick Brain" (found with ioreg on a Mac,
/sys on Linux), so other serial gadgets are never poked, and only after that port answers PING with
"PONG unbrick-brain". Without --check it is silent when no brain is plugged in (the brain is
optional), exit code 2. Problems are reported as one plain line, never a traceback.
Not used by the Unbrick app itself; it is for checking a board on the workbench.
"""
import glob, os, re, select, subprocess, sys, time

try:
    import termios
except ImportError:          # Windows: not supported by this bench tool
    termios = None

PRODUCT = "Unbrick Brain"


def mac_ports_from_ioreg(text, product=PRODUCT):
    """/dev/cu.* ports that sit anywhere under a USB device named `product` in `ioreg -r -l -w0` output."""
    out, stack = [], []          # stack of [column, set of names seen on that node]
    node = re.compile(r"^([ |]*)\+-o ")
    prop = re.compile(r'"(USB Product Name|kUSBProductString|IOCalloutDevice)" = "([^"]*)"')
    for line in text.splitlines():
        m = node.match(line)
        if m:
            col = len(m.group(1))
            while stack and stack[-1][0] >= col:
                stack.pop()
            stack.append([col, set()])
            continue
        m = prop.search(line)
        if not m or not stack:
            continue
        key, val = m.groups()
        if key == "IOCalloutDevice":
            if any(product in s[1] for s in stack) and val.startswith("/dev/cu.") and val not in out:
                out.append(val)
        else:
            stack[-1][1].add(val)
    return out


def mac_ports():
    for cls in ("IOUSBHostDevice", "IOUSBDevice"):      # IOUSBDevice: OS X 10.10 and older
        try:
            p = subprocess.Popen(["ioreg", "-r", "-l", "-w0", "-c", cls], stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
            text = p.communicate(timeout=5)[0].decode("utf-8", "replace")
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
            continue
        found = mac_ports_from_ioreg(text)
        if found:
            return found
    return []


def linux_product(path):
    """USB product string of a ttyACM port."""
    try:
        with open("/sys/class/tty/%s/device/../product" % os.path.basename(path)) as f:
            return f.read().strip()
    except (OSError, UnicodeDecodeError):
        return ""


def candidate_ports():
    if sys.platform == "darwin":
        return mac_ports()
    return [p for p in sorted(glob.glob("/dev/ttyACM*")) if linux_product(p) == PRODUCT]


def open_port(path):
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        attrs = termios.tcgetattr(fd)
        attrs[0] = 0                                   # iflag: raw
        attrs[1] = 0                                   # oflag: raw
        attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        attrs[3] = 0                                   # lflag: no echo, no canonical mode
        attrs[4] = attrs[5] = termios.B115200          # ignored by USB CDC, but must not be 1200
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
    except BaseException:
        os.close(fd)
        raise
    return fd


def write_all(fd, data, timeout=1.0):
    end = time.monotonic() + timeout
    while data:
        if time.monotonic() > end:
            raise OSError("write timed out")
        _, w, _ = select.select([], [fd], [], 0.05)
        if not w:
            continue
        try:
            n = os.write(fd, data)
        except BlockingIOError:
            continue
        data = data[n:]


def ask(fd, line, wait=0.6):
    """Send one line; return the first line that comes back within `wait` seconds ("" if none)."""
    write_all(fd, (line + "\n").encode("ascii"))
    end, got = time.monotonic() + wait, b""
    while time.monotonic() < end and b"\n" not in got:
        r, _, _ = select.select([fd], [], [], 0.05)
        if r:
            d = os.read(fd, 256)
            if not d:
                raise OSError("port closed")
            got += d
    return got.split(b"\n")[0].decode("ascii", "replace").strip()


def find_brain(ports):
    for path in ports:
        try:
            fd = open_port(path)
        except (OSError, termios.error):
            continue
        try:
            reply = ask(fd, "PING")
            if reply.startswith("PONG unbrick-brain"):
                return fd, reply
        except (OSError, termios.error):
            pass
        try:
            os.close(fd)
        except OSError:
            pass
    return None, None


def usage_error(msg):
    print(msg)
    return 64


def main(argv):
    if termios is None:
        print("This bench tool runs on a Mac or Linux.")
        return 1
    check = "--check" in argv
    ports, rest, i = None, [], 0
    while i < len(argv):
        a = argv[i]
        if a == "--port":
            if i + 1 >= len(argv):
                return usage_error("--port needs a path, for example --port /dev/cu.usbmodem101")
            ports = [argv[i + 1]]
            i += 2
            continue
        if a in ("-h", "--help"):
            print(__doc__.strip())
            return 0
        if a.startswith("--") and a not in ("--check", "--demo"):
            return usage_error("Unknown option %s (try --help)." % a)
        if not a.startswith("--"):
            try:
                a.encode("ascii")
            except UnicodeEncodeError:
                return usage_error("Only plain ASCII can be sent to the brain: %r" % a)
            if "\n" in a or "\r" in a:
                return usage_error("Send one command per argument, without line breaks.")
            rest.append(a)
        i += 1

    fd, reply = find_brain(candidate_ports() if ports is None else ports)
    if fd is None:
        if check:
            print("No Unbrick Brain is plugged in.")
        return 2
    try:
        if check:
            parts = reply.split()
            print("Found the Unbrick Brain (firmware %s)." % (parts[2] if len(parts) > 2 else "unknown"))
            return 0
        if "--demo" in argv:
            steps = [("idle", None, "Ready"), ("scanning", 25, "Checking the disk"),
                     ("scanning", 70, "Checking files"), ("fixing", 40, "Repairing system files"),
                     ("attention", None, "Please answer the question on screen"),
                     ("error", None, "Something needs a closer look"), ("done", None, "All fixed")]
            for state, pct, text in steps:
                ask(fd, "TEXT " + text, 0.05)
                ask(fd, "STATE " + state + ("" if pct is None else " %d" % pct), 0.05)
                time.sleep(4)
            print("Demo finished. Stop sending for 10 seconds to see the waiting pattern (done stays green).")
            return 0
        for line in rest:
            reply = ask(fd, line, 0.6 if line.strip() == "PING" else 0.05)
            if reply:
                print(reply)
        return 0
    except (OSError, termios.error):
        print("The Unbrick Brain stopped answering (was it unplugged?).")
        return 1
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(1)
