"""Run gadgets.py as __main__ with one function patched to stop it at a chosen moment (adversarial tests).
usage: interrupt.py GADGETS_DIR WHERE ARGS...
  rawwrite-term  SIGTERM right after the first raw write to the card (Switch archive flag)
  repair-term    SIGTERM right after the file system repair ran, before it is sealed in the undo record
  rmtree         a folder move fails halfway (card pulled out)"""
import os, runpy, signal, sys
gd, where, args = sys.argv[1], sys.argv[2], sys.argv[3:]
sys.path.insert(0, gd)
import fatfs, cardcore, shutil
if where == "rawwrite-term":
    orig = fatfs.Raw.write
    def w(self, off, data):
        orig(self, off, data); os.kill(os.getpid(), signal.SIGTERM)
    fatfs.Raw.write = w
if where == "rmtree":
    def rm(path, *a, **k):
        names = sorted(os.listdir(path))
        for n in names[: max(1, len(names) // 2)]:
            p = os.path.join(path, n)
            if os.path.isfile(p): os.remove(p)
        raise OSError(5, "I/O error")
    shutil.rmtree = rm
if where == "repair-term":
    orig_run = cardcore.run
    def run(cmd, *a, **k):
        r = orig_run(cmd, *a, **k)
        if cmd and "fsck" in os.path.basename(str(cmd[0])) and ("-a" in cmd or "-y" in cmd): os.kill(os.getpid(), signal.SIGTERM)
        return r
    cardcore.run = run
sys.argv = [os.path.join(gd, "gadgets.py")] + args
runpy.run_path(os.path.join(gd, "gadgets.py"), run_name="__main__")
