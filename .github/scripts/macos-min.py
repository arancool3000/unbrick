#!/usr/bin/env python3
"""Which macOS does a Mac program need?  Reads the oldest macOS each program file says it runs on.
Standard library only, so it works on a Mac or on the Linux computer that builds the stick.

  macos-min.py [--arch x86_64] [--max 10.15] [--need-rpath @executable_path/../lib] PATH...

PATH can be a file, a folder or an .app; every Mac program file inside is checked. With --max, it lists every
file that needs a newer macOS than that and exits 1, so a build for old Macs stops instead of shipping something
that won't open. With --need-rpath, every program (not library) must look for its libraries there too.
"""
import os, struct, sys

CPU = {"x86_64": 0x01000007, "arm64": 0x0100000C}
LC_RPATH, LC_VERSION_MIN_MACOSX, LC_BUILD_VERSION = 0x8000001C, 0x24, 0x32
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

def inspect(path, arch):
    """(min macOS, is_program, rpaths) for one file, or None if it isn't a Mac program with that arch."""
    with open(path, "rb") as f:
        off = slice_at(f, arch)
        if off is None: return None
        f.seek(off); h = f.read(32)
        magic, _, _, ftype, ncmds, _, _, _ = struct.unpack("<IiiIIIII", h)
        if magic != 0xFEEDFACF: return None
        minos, rpaths, pos = None, [], off + 32
        for _ in range(ncmds):
            f.seek(pos); cmd, size = struct.unpack("<II", f.read(8))
            if size < 8: break
            body = f.read(size - 8)
            if cmd == LC_BUILD_VERSION and struct.unpack("<I", body[:4])[0] == PLATFORM_MACOS:
                minos = ver(struct.unpack("<I", body[4:8])[0])
            elif cmd == LC_VERSION_MIN_MACOSX:
                minos = ver(struct.unpack("<I", body[:4])[0])
            elif cmd == LC_RPATH:
                o = struct.unpack("<I", body[:4])[0] - 8
                rpaths.append(body[o:].split(b"\0", 1)[0].decode("utf-8", "replace"))
            pos += size
        return minos, ftype == MH_EXECUTE, rpaths

def files(paths):
    for p in paths:
        if os.path.isdir(p):
            for d, _, fs in os.walk(p):
                for n in fs:
                    q = os.path.join(d, n)
                    if os.path.isfile(q) and not os.path.islink(q): yield q
        elif os.path.isfile(p): yield p

def main(argv):
    arch, cap, need, paths, i = "x86_64", None, None, [], 0
    while i < len(argv):
        a = argv[i]
        if a == "--arch": arch = argv[i + 1]; i += 2
        elif a == "--max": cap = tuple(int(x) for x in (argv[i + 1].split(".") + ["0", "0"])[:3]); i += 2
        elif a == "--need-rpath": need = argv[i + 1]; i += 2
        else: paths.append(a); i += 1
    if arch not in CPU or not paths:
        print("usage: macos-min.py [--arch x86_64|arm64] [--max 10.15] [--need-rpath DIR] PATH..."); return 2
    seen, bad, highest = 0, [], (0, 0, 0)
    for p in files(paths):
        try: r = inspect(p, arch)
        except (OSError, struct.error): continue
        if r is None: continue
        seen += 1; minos, prog, rp = r
        if minos and minos > highest: highest = minos
        if cap and minos and minos > cap: bad.append(f"{p}: needs macOS {show(minos)}")
        if need and prog and need not in rp: bad.append(f"{p}: won't find its libraries ({need} missing)")
    if not seen:
        print(f"No {arch} Mac programs found in {' '.join(paths)}"); return 1
    print(f"{seen} {arch} Mac program files; the newest macOS any of them needs: {show(highest) if highest > (0, 0, 0) else 'not stated'}")
    for b in bad: print("  " + b)
    return 1 if bad else 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
