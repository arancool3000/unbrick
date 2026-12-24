"""Quick health check of camera, drone and dash cam videos (MP4/MOV/AVI/TS) by their structure, and a copy that
keeps going past read errors. Reads only the box headers, so a 4 GB video is checked in a few milliseconds."""
import os, struct

VIDEO = (".mp4", ".mov", ".m4v", ".avi", ".ts", ".mts", ".lrv", ".lrf", ".360", ".insv")
PHOTO = (".jpg", ".jpeg", ".dng", ".raw", ".gpr", ".heic", ".png", ".arw", ".cr2", ".cr3", ".nef", ".orf", ".rw2")
MP4ISH = (".mp4", ".mov", ".m4v", ".lrv", ".lrf", ".360", ".insv")


def check_video(path):
    """('ok'|'empty'|'no_index'|'truncated'|'zeros'|'not_video'|'unreadable', plain words)."""
    try:
        size = os.path.getsize(path)
        if size == 0: return "empty", "the file is empty (the recording never started)"
        with open(path, "rb") as f:
            ext = os.path.splitext(path)[1].lower()
            if ext in MP4ISH: return _mp4(f, size)
            if ext == ".avi": return _avi(f, size)
            if ext in (".ts", ".mts"): return _ts(f, size)
    except OSError:
        return "unreadable", "the card gave a read error on this file"
    return "ok", ""


def _mp4(f, size):
    pos, seen = 0, []
    while pos < size and len(seen) < 10000:
        f.seek(pos)
        h = f.read(16)
        if len(h) < 8: break
        n, typ = struct.unpack(">I4s", h[:8])
        hdr = 8
        if n == 1:
            if len(h) < 16: return "truncated", "the file stops in the middle of a block"
            n = struct.unpack(">Q", h[8:16])[0]; hdr = 16
        elif n == 0:
            n = size - pos
        if typ == b"\0\0\0\0" and not seen: return "zeros", "the file is all zeros (its contents were never written)"
        if not all(32 <= c < 127 for c in typ):
            if b"moov" in seen and b"mdat" in seen: break   # junk after a complete video: still plays
            return ("zeros" if typ == b"\0\0\0\0" else "truncated"), "the file is damaged after the start"
        if n < hdr: return "truncated", "the file's structure is broken"
        seen.append(typ)
        if pos + n > size:
            if typ == b"mdat" and b"moov" not in seen:
                return "no_index", "the recording was cut off (power or card removed): the video's index is missing"
            return "truncated", "the file is shorter than it says (copy or recording cut off)"
        pos += n
    if b"ftyp" not in seen and b"moov" not in seen and b"mdat" not in seen:
        return "not_video", "the file doesn't look like a video"
    if b"moov" not in seen:
        return "no_index", "the recording was cut off (power or card removed): the video's index is missing"
    if b"mdat" not in seen and size > 1024 * 1024:
        return "truncated", "the video data block is missing"
    return "ok", ""


def _avi(f, size):
    h = f.read(12)
    if h[:4] != b"RIFF" or h[8:12] != b"AVI ": return "not_video", "the file doesn't look like an AVI video"
    n = struct.unpack("<I", h[4:8])[0]
    if n + 8 > size + 1: return "truncated", "the recording was cut off (the file is shorter than it says)"
    f.seek(0); head = f.read(65536)
    f.seek(max(0, size - 4 * 1024 * 1024)); tail = f.read()
    if b"idx1" not in tail and b"indx" not in head: return "no_index", "the recording was cut off: the video's index is missing"
    return "ok", ""


def _ts(f, size):
    b = f.read(192 * 8)
    # camcorders (AVCHD .MTS) put 4 extra bytes before every packet: 192 bytes instead of 188
    n = next((n for n, at in ((188, 0), (192, 4)) if len(b) >= n * 2 and all(b[i] == 0x47 for i in range(at, len(b), n))), 0)
    if not n: return "not_video", "the file doesn't look like a video stream"
    if size % n: return "truncated", "the last part of the recording was cut off (usually only the final second)"
    return "ok", ""


def companion(path):
    """A low-resolution copy the camera made alongside a video (GoPro .LRV, DJI .LRF), if there is one."""
    d, b = os.path.split(path)
    stem, ext = os.path.splitext(b)
    cands = []
    if len(stem) >= 4 and stem[:2].upper() in ("GX", "GH", "GP"):
        cands += ["GL" + stem[2:] + ".LRV", "GL" + stem[2:] + ".lrv"]
    cands += [stem + ".LRV", stem + ".LRF", stem + ".lrv", stem + ".lrf"]
    for c in cands:
        p = os.path.join(d, c)
        if os.path.isfile(p) and c != b: return p
    return None


def copy_tolerant(src, dst, chunk=1024 * 1024):
    """Copy a file, filling unreadable parts with zeros instead of stopping. Returns bytes that could not be read."""
    bad = 0
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    size = os.path.getsize(src)
    with open(src, "rb", buffering=0) as fi, open(dst, "wb") as fo:
        pos = 0
        while pos < size:
            n = min(chunk, size - pos)
            try:
                fi.seek(pos); b = fi.read(n)
            except OSError:
                b = b""
                for o in range(pos, pos + n, 4096):          # read around the damaged spot sector by sector
                    m = min(4096, pos + n - o)
                    try:
                        fi.seek(o); b += fi.read(m)
                    except OSError:
                        b += b"\0" * m; bad += m
            if not b: b = b"\0" * n; bad += n
            fo.write(b); pos += len(b)
        fo.flush(); os.fsync(fo.fileno())
    try:
        st = os.stat(src); os.utime(dst, (st.st_atime, st.st_mtime))
    except OSError:
        pass
    return bad
