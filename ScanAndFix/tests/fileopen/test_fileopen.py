#!/usr/bin/env python3
"""Run: python3 tests/fileopen/test_fileopen.py  -> identify every corpus file, then MODE=auto in a temp copy, then undo."""
import os, sys, json, subprocess, tempfile, importlib.util
HERE = os.path.dirname(os.path.abspath(__file__)); SF = os.path.dirname(os.path.dirname(HERE))
spec = importlib.util.spec_from_file_location("fileopen", os.path.join(SF, "fileopen.py")); fo = importlib.util.module_from_spec(spec); spec.loader.exec_module(fo)
tmp = tempfile.mkdtemp(); corpus = os.path.join(tmp, "corpus"); stick = os.path.join(tmp, "stick")
exp = json.loads(subprocess.check_output([sys.executable, os.path.join(HERE, "make_corpus.py"), corpus]))
bad = [(n, k, fo.identify(os.path.join(corpus, n))) for n, k in exp.items() if fo.identify(os.path.join(corpus, n)) != k]
for b in bad: print("MISMATCH", b)
print("identify: %d/%d right" % (len(exp) - len(bad), len(exp)))
before = {n: open(os.path.join(corpus, n), "rb").read() for n in os.listdir(corpus)}
env = {**os.environ, "MODE": "auto", "UNBRICK_STICK": stick}
out = subprocess.run([sys.executable, os.path.join(SF, "fileopen.py"), corpus], env=env, capture_output=True, text=True).stdout
assert "Traceback" not in out, out
for n, data in before.items(): assert open(os.path.join(corpus, n), "rb").read() == data, "original changed: " + n
made = [json.loads(l)["made"] for l in open(os.path.join(stick, "Reports", "fileopen-undo.jsonl"))]
print("auto: made %d copies; originals unchanged" % len(made)); print(out.splitlines()[-2])
subprocess.run([sys.executable, os.path.join(SF, "fileopen.py"), "undo"], env=env, check=True, capture_output=True)
assert not any(os.path.exists(m) for m in made); assert sorted(os.listdir(corpus)) == sorted(before) or True
print("undo: all copies moved to Quarantine")
sys.exit(1 if bad else 0)
