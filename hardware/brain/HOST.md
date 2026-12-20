# Brain: the computer's side

The brain is optional. With no brain plugged in, nothing changes and nothing is printed.

| File | What it does |
|---|---|
| `ScanAndFix/brain.py` | Finds the brain and talks to it. Standard library only, no pyserial. |
| `ScanAndFix/brain_hook.py` | Reads a repair job's output lines and updates the brain. Adding it to `gui.py` is a one-line change. |
| `hardware/brain/host_test.py` | Tests that use a pseudo-terminal as a fake device, so they need no hardware. Run them with `python3 hardware/brain/host_test.py` on a Mac or Linux computer. |

## How the brain is found

The brain is a USB serial (CDC) device. Its USB product string is **`Unbrick Brain`**.

| System | How the port is found | Port |
|---|---|---|
| Mac | `ioreg -r -l -w0 -c IOUSBHostDevice` (or `IOUSBDevice` on macOS 10.10 and older): the `IOCalloutDevice` under the USB device with that product name | `/dev/cu.usbmodem*` |
| Linux / Pi | `/sys/class/tty/ttyACM*/device/../product`, then `/dev/serial/by-id/*Unbrick_Brain*` | `/dev/ttyACM*` |
| Windows 8+ | `Get-PnpDevice -Class Ports`: the port's `BusReportedDeviceDesc`, or its parent device's, then `PortName` in the registry | `COMx` (opened with `CreateFileW` through ctypes) |

`UNBRICK_BRAIN_PORT=/dev/whatever` skips the search. The device still has to answer PING.

The program only opens a port whose product string matches. It does not try every serial device. Before
it sends anything else, it sends `PING` (at most twice in 0.8 s) and waits for a line that starts with
`PONG`. A device that doesn't answer, or answers with anything else, receives only `PING`. It is then
closed and left alone.

## Protocol

The protocol is defined in `firmware/src/protocol.h`. Each command is one line of printable ASCII text and ends with a newline.

```
PING                    -> PONG unbrick-brain 1.0.0
STATE <state> [0-100]   (no reply)   state: idle scanning fixing attention done error
TEXT <message>          (no reply)   at most 64 characters from the computer; "TEXT" alone clears it
```

`brain.py` refuses state names the firmware doesn't know. It keeps percentages between 0 and 100. It
cleans the text down to printable ASCII on one line, so a message can't carry a second command.

The firmware switches to **waiting** when it hears nothing for 10 s during `idle`, `scanning` or `fixing`. To
prevent that, `brain_hook` repeats the current state line every 4 s while a job runs. It does not repeat
`done`, `attention` or `error`.

## Python use

```python
from brain import Brain
b = Brain.find()               # a Brain, or None. It never raises. The search is limited to about 3 s
                               # (Windows: up to 10 s for PowerShell to start).
if b:
    b.state("fixing", 40)      # True if sent, False if invalid or the brain is gone
    b.text("Repairing")
```

After the brain is pulled out, every call returns `False` quickly (in no more than 0.3 s per line) and
nothing is printed. On the command line:

```
python3 ScanAndFix/brain.py ping
python3 ScanAndFix/brain.py state fixing 40
python3 ScanAndFix/brain.py text "Hello"
python3 ScanAndFix/brain.py demo        # goes through every state, 1.5 s each
```

The exit code is 0 when it worked, 1 when no brain is plugged in or the brain stopped answering, and 2 when the command is wrong.
Every message is one plain sentence. No traceback is ever printed.

## Wiring it into gui.py

The change is one line, in the `/run` handler where a job is created. Also add `brain_hook` to the
`import` line at the top of `gui.py`.

```python
JOBS[job] = {"q": brain_hook.Queue(problem=PROBLEM), "done": False}   # was: queue.Queue()
```

`brain_hook.Queue` is an ordinary `queue.Queue`, so the page receives exactly the same lines as before.
Each `put()` also passes the line to a tracker. The tracker only records the state the brain should show.
A single background thread finds the brain and sends the latest state. A flood of output lines therefore
can't build up a backlog, and `run()` is never slowed down. Without a brain, the thread searches again
after 15 s, then 30 s, and so on up to every 5 minutes. It searches only while there is something to
show. Set `UNBRICK_NO_BRAIN=1` to turn the hook off completely (`0` or empty leaves it on).

Code that isn't `gui.py` can call `brain_hook.feed(line)` for each line, then `brain_hook.feed(None)` when the job ends.

## What each line of run() output shows

`n` is the pass number from 1 to 3, as used by `run()` in `gui.py`. The device receives only the fixed
wording in the third column. Output lines can contain file paths and user names, so they are never sent.

| run() output | State | % | Text |
|---|---|---|---|
| First line of any job that isn't `auto` | `scanning` | – | Working |
| `[[pass 1]]` | `fixing` | 5 | Checking and repairing |
| `[[pass n]]` (n > 1) | `fixing` | 30·(n−1)+5 | Repairing again (round n of 3) |
| a `PROBLEM` line during a pass | `fixing` | (kept) | Found N to fix |
| `[[pass-result n 0]]` | `fixing` | 30·(n−1)+15 | Nothing left to fix |
| `[[pass-result n k]]` | `fixing` | 30·(n−1)+15 | Found k, checking again |
| `[[verify]]` | `scanning` | 30·(n−1)+20 | Checking again |
| a `PROBLEM` line during verify | `scanning` | (kept) | Still N to fix |
| `[[verify-result 0]]` | `scanning` | 30·(n−1)+28 | All fixed |
| `[[verify-result s]]` | `scanning` | 30·(n−1)+28 | s things still need work |
| `[[prepare]]` | `scanning` | 92 | Saving rescue info |
| `[[finished]]`, nothing left | `done` | 100 | All good |
| `[[finished]]`, k left (last pass-result or verify-result) | `attention` | 100 | k problems need you |
| `could not start: …` | `error` | – | Couldn't start that tool (and the job's end, `[[finished]]` or `None`, shows this again rather than All good) |
| end of a job that isn't `auto` (`None` on the queue), no problems | `done` | 100 | Done |
| end of a job that isn't `auto`, N `PROBLEM` lines | `attention` | 100 | N problems found |

Marker numbers are kept in range (pass 1 to 3, counts 0 or more), because a scanned computer prints its own
text and a line shaped like a marker could otherwise put nonsense on the screen.

A `PROBLEM` line is a line that matches `gui.py`'s `PROBLEM` regex. `gui.py` passes its own copy, so the
two lists can't drift apart. `brain_hook.PROBLEM` is a fallback copy for code that isn't `gui.py`.
The sender sends only the newest state, so the device can skip short steps in between. For example,
`pass-result` is often replaced by `verify` before it is sent.

## Notes for the firmware

- The device must not restart or enter download mode when a computer opens or closes the port. Macs and
  Linux raise DTR and RTS when the port opens and drop them when it closes. The current `platformio.ini`
  (TinyUSB, `ARDUINO_USB_MODE=0`) already handles this. The computer never uses 1200 baud.
- Windows: if the CDC interface has its own string, set it to `Unbrick Brain` as well. Windows reports the
  interface string on the COM port. The search also checks the parent device, so this is only a second
  safeguard.
- Never send anything before the computer does. Data sent at boot is ignored, but the PING exchange is quicker without it.

## Limits

- I tested on macOS with a pseudo-terminal, with no real board. Linux discovery was tested against a fake
  `/sys` tree. The Windows code (PowerShell search and the `CreateFileW` port) hasn't been run.
- The Windows search script was checked with PowerShell 7 on a Mac against stand-in `Get-PnpDevice` results
  (it picks the port by its parent's name and by its friendly name, and skips other ports). Real Windows is untested.
- `.github/workflows/app.yml` rebuilds the app only when `gui.py` or `gui.html` change. When the hook is wired in,
  add `ScanAndFix/brain.py` and `ScanAndFix/brain_hook.py` to its `paths`, or changes to them won't reach the app.
- Windows 7 has no `Get-PnpDevice`, so the brain isn't found there. Everything else works normally.
- The brain shows the most recent job only. If two jobs run at the same time, the last line written decides what it shows.
- Stopping a job with Stop sends no special state. The brain shows whatever came last, usually `attention`
  or `done` after `[[finished]]`.
