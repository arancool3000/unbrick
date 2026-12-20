"""Optional: mirror a repair job's progress on the Unbrick Brain (status light / small screen).

Wiring it into gui.py is one line, where a job is created in the /run handler:

    JOBS[job] = {"q": brain_hook.Queue(problem=PROBLEM), "done": False}     # was: queue.Queue()

(plus `brain_hook` added to gui.py's import line). brain_hook.Queue is a normal queue.Queue: everything
put() on it still reaches the page unchanged; each line is also read here and turned into a state. Only
fixed, plain wording goes to the device, never the output lines themselves (they can hold file paths).

Never blocks the caller and never raises: finding and talking to the brain happen on one background
thread, and if no brain is plugged in nothing happens. Set UNBRICK_NO_BRAIN=1 to switch it off entirely.
"""
import os, queue, re, threading, time

# same words as gui.py's PROBLEM; gui.py passes its own so the two can't drift apart
PROBLEM = re.compile(r"FOUND:|changed file|missing file|could not unlock|repair incomplete|WARNING: the virus scan|"
                     r"unpacked but not yet configured|could not restart|still differ", re.I)
MARK = re.compile(r"^\[\[([a-z-]+)((?: -?\d{1,9})*)\]\]$")
ROUNDS = 3          # gui.py's run() does up to 3 repair passes
KEEPALIVE = 4.0     # the brain shows "waiting" after 10 s of silence in these states, so repeat them while busy
ACTIVE = ("idle", "scanning", "fixing")


def _n(k, one, many):
    return "%d %s" % (k, one if k == 1 else many)


class Tracker:
    """Turns the lines of one job into (state, percent, text). Pure logic, no I/O: easy to test."""

    def __init__(self, problem=None, send=None):
        self.problem = problem or PROBLEM
        self.send = send or _link().update
        self.started = self.finished = False
        self.stage = "scanning"; self.pass_n = 1; self.count = 0; self.last = None
        self.failed = False     # a tool couldn't start: the end of the job must not say "All good"

    def _pct(self, n, step):
        return max(0, min(95, (n - 1) * 30 + step))

    def feed(self, line):
        if line is None:                              # end of job
            if self.started and not self.finished:
                if self.failed: self.send("error", None, "Couldn't start that tool")
                elif self.count: self.send("attention", 100, _n(self.count, "problem found", "problems found"))
                else: self.send("done", 100, "Done")
            return
        if not isinstance(line, str): return
        if not self.started:
            self.started = True
            if not line.startswith("[[pass "): self.send("scanning", None, "Working")
        m = MARK.match(line.strip())
        if m:
            # scanned machines print their own text, so a marker-shaped line could be spoofed: keep numbers sane
            name, nums = m.group(1), [max(0, int(x)) for x in m.group(2).split()]
            n = max(1, min(ROUNDS, nums[0])) if nums else self.pass_n
            if name == "pass":
                self.pass_n, self.count, self.stage = n, 0, "fixing"
                self.send("fixing", self._pct(n, 5), "Checking and repairing" if n == 1 else "Repairing again (round %d of %d)" % (n, ROUNDS))
            elif name == "pass-result":
                found = nums[1] if len(nums) > 1 else self.count
                self.last = found
                self.send("fixing", self._pct(n, 15), "Nothing left to fix" if found == 0 else "Found %d, checking again" % found)
            elif name == "verify":
                self.count, self.stage = 0, "verifying"
                self.send("scanning", self._pct(self.pass_n, 20), "Checking again")
            elif name == "verify-result":
                still = nums[0] if nums else self.count
                self.last = still
                self.send("scanning", self._pct(self.pass_n, 28), "All fixed" if still == 0 else _n(still, "thing still needs work", "things still need work"))
            elif name == "prepare":
                self.stage = "preparing"
                self.send("scanning", 92, "Saving rescue info")
            elif name == "finished":
                self.finished = True
                left = self.last if self.last is not None else self.count
                if self.failed: self.send("error", None, "Couldn't start that tool")
                elif left: self.send("attention", 100, _n(left, "problem needs you", "problems need you"))
                else: self.send("done", 100, "All good")
            return
        if line.startswith("could not start:"):
            self.failed = True; self.send("error", None, "Couldn't start that tool"); return
        if self.problem.search(line):
            self.count += 1
            what = "Still %d to fix" % self.count if self.stage == "verifying" else "Found %d to fix" % self.count
            self.send("fixing" if self.stage == "fixing" else "scanning", None, what)


class _Link:
    """The one background thread that owns the brain. Keeps only the newest state: a flood of lines never queues up."""

    def __init__(self, finder=None):
        self.finder = finder
        self.cv = threading.Condition()
        self.want = None; self.sent = (None, None)
        self.brain = None; self.next_find = 0.0; self.backoff = 15.0; self.last_sent = 0.0
        self.thread = None
        self.off = os.environ.get("UNBRICK_NO_BRAIN", "").strip() not in ("", "0")

    def update(self, state, percent=None, text=None):
        if self.off: return
        with self.cv:
            cur = self.want or (None, None, None)
            self.want = (state, percent if percent is not None else cur[1] if state == cur[0] else None,
                         text if text is not None else cur[2])
            if not self.thread:
                self.thread = threading.Thread(target=self._loop, name="unbrick-brain", daemon=True); self.thread.start()
            self.cv.notify()

    def _find(self):
        if time.monotonic() < self.next_find: return None
        try:
            if self.finder: b = self.finder()
            else:
                from brain import Brain
                b = Brain.find()
        except Exception:
            b = None
        if b: self.backoff = 15.0; self.sent = (None, None)
        else:
            self.next_find = time.monotonic() + self.backoff
            self.backoff = min(self.backoff * 2, 300.0)
        return b

    def _pending(self):
        w = self.want
        return w is not None and ((w[0], w[1]) != self.sent[0] or w[2] is not None and w[2] != self.sent[1])

    def _keepalive_in(self):
        """Seconds until the current state should be repeated, or None if it needn't be."""
        if self.brain is None or not self.want or self.want[0] not in ACTIVE or self.sent[0] is None: return None
        return self.last_sent + KEEPALIVE - time.monotonic()

    def _loop(self):
        while True:
            with self.cv:
                while True:
                    if self._pending():
                        if self.brain is not None: break
                        wait = self.next_find - time.monotonic()
                        if wait <= 0: break
                        self.cv.wait(timeout=wait)
                        continue
                    k = self._keepalive_in()
                    if k is not None and k <= 0:
                        self.sent = (None, self.sent[1]); break     # repeat the state line, not the text
                    self.cv.wait(timeout=k)
                want = self.want
            try:
                if self.brain is None or not self.brain.alive:
                    self.brain = self._find()
                    if self.brain is None: continue
                st, txt = (want[0], want[1]), want[2]
                if st != self.sent[0] and not self.brain.state(*st):
                    self.brain = None; continue
                if txt is not None and txt != self.sent[1] and not self.brain.text(txt):
                    self.brain = None; continue
                self.sent = (st, txt if txt is not None else self.sent[1]); self.last_sent = time.monotonic()
            except Exception:
                self.brain = None


_LINK = None
_LINK_LOCK = threading.Lock()


def _link():
    global _LINK
    with _LINK_LOCK:
        if _LINK is None: _LINK = _Link()
        return _LINK


_TRACKER = None


def feed(line):
    """Feed one line of run() output to the brain; None means the job ended. Never blocks, never raises."""
    global _TRACKER
    try:
        if _TRACKER is None: _TRACKER = Tracker()
        _TRACKER.feed(line)
        if line is None or _TRACKER.finished: _TRACKER = None
    except Exception:
        _TRACKER = None


class Queue(queue.Queue):
    """A queue.Queue for one job that also mirrors the job's progress on the brain."""

    def __init__(self, maxsize=0, problem=None):
        super().__init__(maxsize)
        try: self._brain = Tracker(problem)
        except Exception: self._brain = None

    def put(self, item, block=True, timeout=None):
        super().put(item, block, timeout)
        try:
            if self._brain: self._brain.feed(item)
        except Exception:
            pass
