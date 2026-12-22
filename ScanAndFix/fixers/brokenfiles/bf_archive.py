"""7z and RAR archives: get out every file that can still be read.

With 7-Zip (7zz / 7z / 7za, or 7zr.exe for .7z only) or unrar on the stick: extract everything readable into
"<name> (repaired)/", keeping damaged files' readable parts where the tool allows.
A 7z archive whose end was cut off has lost its file list. Without it no tool can name the files, but the
packed data is usually LZMA2 and can still be unpacked with Python alone: the result is saved as one data
file, and photos, PDFs, documents and archives found inside it are pulled out as separate files.
"""
import binascii, lzma, os, re, shutil, struct

from bf_common import Outcome, Plain, NeedsTool, Data, find_tool, run, human, write_atomic

SIG7Z = b"7z\xbc\xaf\x27\x1c"


def _7z_header(h, size):
    """(ok, problem) for the 7z start header and the file list it points to."""
    if h[:6] != SIG7Z or len(h) < 32:
        return False, "the start of the archive is damaged"
    crc = struct.unpack("<I", h[8:12])[0]
    if binascii.crc32(h[12:32]) & 0xFFFFFFFF != crc:
        return False, "the archive's start header is damaged"
    off, ln, ncrc = struct.unpack("<QQI", h[12:32])
    if 32 + off + ln > size:
        return False, "the archive was cut off: its file list (stored at the end) is missing"
    return True, ""


def _rar_end(h):
    tail = h[-64:] if len(h) > 64 else h
    # one piece of a set ends in the same block with other flags; with encrypted names the end can't be seen at all
    if re.search(rb"\x03\x05\x04[\x00\x01]|\x7b[\x00-\x0f]\x40", bytes(tail), re.S):
        return True
    return h[:7] == b"Rar!\x1a\x07\x00" and bool(h[10] & 0x80) or h[:8] == b"Rar!\x1a\x07\x01\x00" and h[13:14] == b"\x04"


def _one_of_a_set(path):
    return re.search(r"(?:\.part\d+\.rar|\.r\d\d|\.(?:7z|zip|rar)?\.?\d{3})$", path, re.I) is not None


def _locked(out, path):
    """The tool stopped because of a password (a file name with "password" in it doesn't count)."""
    t = out.replace(os.fsencode(path), b"").lower()
    return b"wrong password" in t or b"encrypted archive" in t or b"encrypted file" in t or b"enter password" in t


def _tool(kind):
    if kind == "rar":
        return find_tool(["7zz", "7z", "unrar"])
    return find_tool(["7zz", "7z", "7za", "7zr"])


def check(path):
    if _one_of_a_set(path):
        raise NeedsTool("it is one piece of an archive in several parts: open the first part with all of them in one folder")
    with Data(path) as d:
        h = d.mm
        if h[:6] == SIG7Z:
            ok, why = _7z_header(h, d.size)
            if not ok:
                return [why]
            kind = "7z"
        else:
            if not _rar_end(h):
                return ["the archive seems to be cut off (its end marker is missing)"]
            kind = "rar"
    tool = _tool(kind)
    if not tool:
        raise NeedsTool("its contents can't be checked without 7-Zip (add the official 7-Zip for this system to Tools/)")
    if tool:
        rc, out, err = run([tool, "t", "-y", "-p", path] if "unrar" not in os.path.basename(tool).lower()
                           else [tool, "t", "-y", "-p-", path], timeout=1800)
        if rc is None:
            raise NeedsTool("testing its contents took too long or 7-Zip couldn't run")
        if rc != 0:
            if _locked(out + err, path):
                return []
            if kind == "rar" and re.search(rb"can ?not open (?:the )?file as|unsupported method", out + err, re.I):
                raise NeedsTool("the 7-Zip on this computer can't read RAR files, so its contents weren't checked")
            return ["some files inside are damaged"]
    return []


def _count_listed(tool, path):
    """(files the archive lists or None, their size unpacked)"""
    rc, out, _ = run([tool, "l", "-slt", "-y", "-p", path], timeout=600)
    if rc is None:
        return None, 0
    n = 0; size = 0
    for block in re.split(rb"\r?\n\r?\n", out):
        if b"Path = " in block and b"Folder = -" in block:
            n += 1
        m = re.search(rb"^Size = (\d+)", block, re.M)
        if m and b"Folder = " in block:
            size += int(m.group(1))
    return n or None, size


def _check_room(folder, size):
    """An archive can claim (or be) far more than the disk holds: say so before filling it up."""
    where = folder
    while where and not os.path.isdir(where):
        where = os.path.dirname(where)
    free = shutil.disk_usage(where or ".").free
    if size > free - (200 << 20):
        raise Plain("unpacking it needs %s but only %s is free on this disk; free some space, or save the result on "
                    "another drive with --out" % (human(size), human(free)))


def _files_in(folder):
    n = 0; size = 0
    for root, _, files in os.walk(folder):
        for f in files:
            n += 1
            try:
                size += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return n, size


# ---------------------------------------------------------------- carving known files out of raw data

def carve(blob, folder):
    """Pull photos, PNGs, PDFs and zip-based documents out of a blob of unpacked data."""
    found = []; room = [2 * len(blob) + (16 << 20)]
    def save(ext, a, b):
        if len(found) >= 2000 or b - a > room[0]:
            return              # damaged or hostile data can "contain" the same bytes thousands of times
        room[0] -= b - a
        p = os.path.join(folder, "found %03d%s" % (len(found) + 1, ext))
        write_atomic(p, blob[a:b]); found.append(p)
    done = 0
    for m in re.finditer(rb"\xff\xd8\xff[\xe0-\xef\xdb]", blob):
        if len(found) >= 2000:
            break
        s = m.start(); sos = blob.find(b"\xff\xda", s, s + (1 << 20)); e = blob.find(b"\xff\xd9", sos, s + (64 << 20)) if sos > 0 else -1
        if e > s:
            save(".jpg", s, e + 2)
    for m in re.finditer(re.escape(b"\x89PNG\r\n\x1a\n"), blob):
        if m.start() < done:
            continue            # inside the picture found just before
        e = blob.find(b"IEND", m.start())
        if e < 0:
            break
        done = e
        if e > 0:
            save(".png", m.start(), e + 8)
    for m in re.finditer(rb"%PDF-\d\.\d", blob):
        nxt = blob.find(b"%PDF-", m.end())
        stop = len(blob) if nxt < 0 else nxt
        e = blob.rfind(b"%%EOF", m.start(), stop)
        if e > 0:
            save(".pdf", m.start(), e + 5)
    zip_end = -1
    for m in re.finditer(rb"PK\x03\x04", blob):
        if m.start() < zip_end:
            continue            # a part inside the zip found just before
        e = blob.find(b"PK\x05\x06", m.start())
        if e < 0:
            break
        if e > 0:
            clen = struct.unpack("<H", blob[e + 20:e + 22])[0] if e + 22 <= len(blob) else 0
            inner = blob[m.start():e][:8192]
            ext = ".docx" if b"word/" in inner else ".xlsx" if b"xl/" in inner else ".pptx" if b"ppt/" in inner else ".zip"
            save(ext, m.start(), e + 22 + clen)
            zip_end = e + 22
    return found


def _unpack_lzma_raw(h, start, cap=512 << 20):
    """Unpack raw LZMA2 (7-Zip's default) or LZMA data that starts at `start`, as far as it goes."""
    best = b""
    for filt in ([{"id": lzma.FILTER_LZMA2, "dict_size": 1 << 26}],
                 [{"id": lzma.FILTER_LZMA1, "dict_size": 1 << 24, "lc": 3, "lp": 0, "pb": 2}]):
        d = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=filt)
        out = []; got = 0
        try:
            for i in range(start, len(h), 1 << 20):
                x = d.decompress(h[i:i + (1 << 20)], 16 << 20)      # a small piece can unpack to gigabytes
                out.append(x); got += len(x)
                while not (d.eof or d.needs_input or got > cap):
                    x = d.decompress(b"", 16 << 20); out.append(x); got += len(x)
                if d.eof or got > cap:
                    break
        except lzma.LZMAError:
            pass
        data = b"".join(out)
        if len(data) > len(best):
            best = data
        if len(best) > 4096:
            break
    return best


def repair(path, name_for, note=None):
    path = os.path.abspath(path)          # a name starting with - or @ means something else to 7-Zip
    folder = name_for("")
    with Data(path) as d:
        h = d.mm; size = d.size
        kind = "7z" if h[:6] == SIG7Z else "rar"
        header_ok, why = _7z_header(h, size) if kind == "7z" else (True, "")
    tool = _tool(kind)
    if kind == "rar" and not tool:
        raise Plain("RAR archives need 7-Zip or unrar, which are not on this stick or computer "
                    "(add the official 7-Zip for your system to Tools/)")
    extracted = 0
    if tool and header_ok:
        base = os.path.basename(tool).lower()
        listed, size = _count_listed(tool, path) if not base.startswith("unrar") else (None, 0)
        _check_room(folder, size)
        os.makedirs(folder, exist_ok=True)
        if base.startswith("unrar"):
            cmd = [tool, "x", "-kb", "-y", "-p-", path, folder + os.sep]
        else:
            cmd = [tool, "x", "-y", "-bd", "-p", "-o" + folder, path]
        rc, out, err = run(cmd, timeout=3600)
        extracted, bytes_out = _files_in(folder)
        if extracted:
            frac = (extracted / float(listed)) if listed else None
            if rc == 0:
                return Outcome("repaired", "All %d file%s were extracted (%s)." % (
                    extracted, "" if extracted == 1 else "s", human(bytes_out)), 1.0, [folder],
                    ["the archive itself was left as it was; the files are in the folder"])
            msg = "Extracted %d file%s (%s)" % (extracted, "" if extracted == 1 else "s", human(bytes_out))
            if listed and listed > extracted:
                msg += " of the %d the archive lists" % listed
            return Outcome("partial", msg + "; files after the damage could not be read.", frac, [folder],
                           ["damaged files may be incomplete"])
        if _locked(out + err, path):
            raise Plain("the archive is password-protected; it can only be repaired with the password")
    if kind == "7z":
        # the file list is gone (or no tool): unpack the raw data and look for known files inside
        with Data(path) as d:
            blob = _unpack_lzma_raw(d.mm, 32)
        _check_room(folder, 3 * len(blob))
        if len(blob) < 64:
            if not tool:
                raise Plain("the archive's data couldn't be unpacked without 7-Zip (add the official 7-Zip to Tools/)")
            raise Plain("the archive's data couldn't be unpacked (it may use encryption or a rare compression method)")
        os.makedirs(folder, exist_ok=True)
        rawp = os.path.join(folder, "unpacked data (no file names).bin")
        write_atomic(rawp, blob)
        found = carve(blob, folder)
        msg = "The archive's file list was lost, so the files can't be named, but %s of its contents were unpacked" % human(len(blob))
        if found:
            msg += " and %d file%s (photos, PDFs, documents) were found inside" % (len(found), "" if len(found) == 1 else "s")
        notes = ["the unpacked data is all files of the archive joined together; text files can be opened with a text editor"]
        if not header_ok:
            notes.append("why: " + why)
        return Outcome("partial", msg + ".", None, [folder], notes)
    raise Plain("nothing could be extracted from this archive")
