#!/usr/bin/env python3
"""Which macOS does a Mac program need?  Reads the oldest macOS each program file says it runs on.
Standard library only, so it works on a Mac or on the Linux computer that builds the stick.

  macos-min.py [--arch x86_64] [--max 10.15] [--need-rpath @executable_path/../lib] PATH...

PATH can be a file, a folder or an .app; every Mac program file inside is checked. With --max, it lists every
file that needs a newer macOS than that and exits 1, so a build for old Macs stops instead of shipping something
that won't open. With --need-rpath, every program (not library) must look for its libraries there too, and every library a file
asks for must be on the stick beside it (or part of macOS), so the folder works wherever it is copied.
"""
import os, struct, sys

CPU = {"x86_64": 0x01000007, "arm64": 0x0100000C}
LC_RPATH, LC_VERSION_MIN_MACOSX, LC_BUILD_VERSION = 0x8000001C, 0x24, 0x32
LC_LOAD_WEAK_DYLIB = 0x80000018
LC_LOAD = (0xC, LC_LOAD_WEAK_DYLIB, 0x8000001F, 0x80000023)   # load, weak, re-export, upward
MH_EXECUTE, PLATFORM_MACOS = 2, 1

def ver(v): return (v >> 16, (v >> 8) & 0xFF, v & 0xFF)
def show(t): return ".".join(str(x) for x in (t if t[2] else t[:2]))

def slice_at(f, arch):
    """Offset of the wanted architecture inside the file, or None if it isn't a Mac program / lacks that arch."""
    f.seek(0); head = f.read(8)
    if len(head) < 8: return None
    magic = struct.unpack(">I", head[:4])[0]
    if magic in (0xCAFEBABE, 0xCAFEBABF):                       # universal file: a list of slices
        n = struct.unpack(">I", head[4:8])[0]
        if n > 32: return None                                   # a Java class file shares this magic
        size = 32 if magic == 0xCAFEBABF else 20
        for i in range(n):
            f.seek(8 + i * size); e = f.read(size)
            cpu = struct.unpack(">i", e[:4])[0]
            off = struct.unpack(">Q", e[8:16])[0] if magic == 0xCAFEBABF else struct.unpack(">I", e[8:12])[0]
            if cpu == CPU[arch]: return off
        return None
    if struct.unpack("<I", head[:4])[0] == 0xFEEDFACF and struct.unpack("<i", head[4:8])[0] == CPU[arch]:
        return 0
    return None

class Unreadable(Exception): pass

def inspect(path, arch):
    """(min macOS, is_program, rpaths, libraries) for one file, or None if it isn't a Mac program with that arch.
    Raises Unreadable for a file that starts like a Mac program but can't be read through: a build gate must not
    wave that through."""
    with open(path, "rb") as f:
        try: off = slice_at(f, arch)
        except struct.error: return None                         # too short or odd: not a Mac program
        if off is None: return None
        try:
            f.seek(off); h = f.read(32)
            magic, _, _, ftype, ncmds, _, _, _ = struct.unpack("<IiiIIIII", h)
            if magic != 0xFEEDFACF: return None                  # e.g. a universal static library (.a): not run
            minos, rpaths, libs, pos = None, [], [], off + 32
            for _ in range(ncmds):
                f.seek(pos); cmd, size = struct.unpack("<II", f.read(8))
                if size < 8: raise Unreadable("damaged load command")
                body = f.read(size - 8)
                if cmd == LC_BUILD_VERSION and struct.unpack("<I", body[:4])[0] == PLATFORM_MACOS:
                    minos = ver(struct.unpack("<I", body[4:8])[0])
                elif cmd == LC_VERSION_MIN_MACOSX:
                    minos = ver(struct.unpack("<I", body[:4])[0])
                elif cmd in (LC_RPATH,) + LC_LOAD:
                    o = struct.unpack("<I", body[:4])[0] - 8
                    if not 0 <= o < len(body): raise Unreadable("damaged load command")
                    name = body[o:].split(b"\0", 1)[0].decode("utf-8", "replace")
                    if cmd == LC_RPATH: rpaths.append(name)
                    else: libs.append((name, cmd == LC_LOAD_WEAK_DYLIB))
                pos += size
        except struct.error: raise Unreadable("cut short")
        return minos, ftype == MH_EXECUTE, rpaths, libs

SYSTEM = ("/usr/lib/", "/System/Library/")

def missing_libs(path, prog, rpaths, libs):
    """Libraries this file asks for that aren't beside it on the stick (or in macOS itself)."""
    here = os.path.dirname(path); out = []
    def expand(d): return d.replace("@executable_path", here).replace("@loader_path", here)
    dirs = [expand(r) for r in rpaths] + ([] if prog else [here])   # a library sits beside the others it needs
    for name, weak in libs:
        if weak or name.startswith(SYSTEM): continue
        if name.startswith("@rpath/"):
            if not any(os.path.isfile(os.path.join(d, name[7:])) for d in dirs): out.append(f"needs {name[7:]}, which isn't there")
        elif name.startswith(("@loader_path/", "@executable_path/")):
            if not os.path.isfile(expand(name)): out.append(f"needs {name.split('/', 1)[1]}, which isn't there")
        else: out.append(f"looks for {name} on the Mac itself, not on the stick")
    return out

def files(paths):
    for p in paths:
        if os.path.isdir(p):
            for d, _, fs in os.walk(p):
                for n in fs:
                    q = os.path.join(d, n)
                    if os.path.isfile(q) and not os.path.islink(q): yield q
        elif os.path.isfile(p): yield p

USAGE = "usage: macos-min.py [--arch x86_64|arm64] [--max 10.15] [--need-rpath DIR] PATH..."

def main(argv):
    arch, cap, need, paths, i = "x86_64", None, None, [], 0
    while i < len(argv):
        a = argv[i]
        if a in ("--arch", "--max", "--need-rpath"):
            if i + 1 >= len(argv): print(USAGE); return 2
            v = argv[i + 1]; i += 2
            if a == "--arch": arch = v
            elif a == "--need-rpath": need = v
            else:
                try: cap = tuple(int(x) for x in (v.split(".") + ["0", "0"])[:3])
                except ValueError: print(f"--max wants a macOS version like 10.15, not {v!r}"); return 2
        else: paths.append(a); i += 1
    if arch not in CPU or not paths:
        print(USAGE); return 2
    seen, bad, highest = 0, [], (0, 0, 0)
    for p in files(paths):
        try: r = inspect(p, arch)
        except OSError: continue
        except Unreadable as e:
            seen += 1; bad.append(f"{p}: can't be checked ({e})"); continue
        if r is None: continue
        seen += 1; minos, prog, rp, libs = r
        if minos and minos > highest: highest = minos
        if cap and not minos: bad.append(f"{p}: doesn't say which macOS it needs")
        if cap and minos and minos > cap: bad.append(f"{p}: needs macOS {show(minos)}")
        if need and prog and need not in rp: bad.append(f"{p}: won't find its libraries ({need} missing)")
        if need: bad += [f"{p}: {m}" for m in missing_libs(p, prog, rp, libs)]
    if not seen:
        print(f"No {arch} Mac programs found in {' '.join(paths)}"); return 1
    print(f"{seen} {arch} Mac program files; the newest macOS any of them needs: {show(highest) if highest > (0, 0, 0) else 'not stated'}")
    for b in bad: print("  " + b)
    return 1 if bad else 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
