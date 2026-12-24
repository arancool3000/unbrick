#!/usr/bin/env python3
"""Prepare the stick for "no internet after reinstall": fetch official Windows 10/11 Wi-Fi and Ethernet drivers for
the most common chips and index them, so netdrivers.py (and the Windows boot menu) can install them with no internet.

Runs on any OS.   python3 netdrivers-fetch.py [--to <dir>] [--vendor intel,realtek,...] [--limit N] [--dry-run]

Source: the Microsoft Update Catalog (catalog.update.microsoft.com), Microsoft's official driver store. Each package
there is the vendor's own signed driver, published through Windows Update; the download is a .cab whose name carries
its SHA-1, which we check. Vendor sites (Intel, Realtek...) block scripted downloads, so their full packages are
listed in MISSING.txt with the page to get them from by hand.
Extracting .cab: bsdtar (Mac, most Linux), cabextract, 7z, or Windows' own expand.exe. Without any of them the .cab
is kept and netdrivers.py / the boot menu unpack it on Windows with expand.exe.
Writes <to>/<vendor>/<package>/... and <to>/index.json:
  {"made": ..., "ids": {"PCI\\VEN_8086&DEV_A0F0": [{"inf": "intel/.../netwtw10.inf", "name": "...", "ver": "..."}]}}
"""
import hashlib, html, json, os, re, shutil, subprocess, sys, time, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
UA = {"User-Agent": "Mozilla/5.0 Unbrick"}
CAT = "https://www.catalog.update.microsoft.com"

# The common chips. One package usually covers a whole family, so later IDs are often already covered.
CHIPS = {
    "intel": [("8086", "A0F0", "Wi-Fi 6 AX201"), ("8086", "2723", "Wi-Fi 6 AX200"), ("8086", "2725", "Wi-Fi 6E AX210"),
              ("8086", "51F0", "Wi-Fi 6E AX211"), ("8086", "272B", "Wi-Fi 7 BE200"), ("8086", "9DF0", "Wireless-AC 9560"),
              ("8086", "24FD", "Wireless-AC 8265"), ("8086", "095A", "Wireless-AC 7265"), ("8086", "3165", "Wireless-AC 3165"),
              ("8086", "15B8", "Ethernet I219-V"), ("8086", "15F3", "Ethernet I225-V"), ("8086", "125C", "Ethernet I226-V"),
              ("8086", "1539", "Ethernet I211"), ("8086", "1533", "Ethernet I210"), ("8086", "1503", "Ethernet 82579V")],
    "realtek": [("10EC", "8168", "PCIe GbE (RTL8111/8168)"), ("10EC", "8125", "PCIe 2.5GbE (RTL8125)"), ("10EC", "8136", "PCIe FE (RTL810x)"),
                ("10EC", "8126", "PCIe 5GbE (RTL8126)"), ("0BDA", "8153", "USB GbE (RTL8153)"), ("0BDA", "8156", "USB 2.5GbE (RTL8156)"),
                ("10EC", "C822", "Wi-Fi RTL8822CE"), ("10EC", "B852", "Wi-Fi RTL8852BE"), ("10EC", "8852", "Wi-Fi RTL8852AE"),
                ("10EC", "C821", "Wi-Fi RTL8821CE"), ("10EC", "B822", "Wi-Fi RTL8822BE"), ("10EC", "D723", "Wi-Fi RTL8723DE"),
                ("10EC", "B723", "Wi-Fi RTL8723BE")],
    "qualcomm": [("17CB", "1103", "Wi-Fi 6 QCNFA765 / Killer 1675"), ("168C", "003E", "Wi-Fi QCA6174 / Killer 1535"),
                 ("168C", "0042", "Wi-Fi QCA9377"), ("168C", "0036", "Wi-Fi QCA9565"), ("1969", "E0B1", "Killer E2500 Ethernet"),
                 ("1969", "E0A1", "Killer E2400 Ethernet")],
    "mediatek": [("14C3", "7961", "Wi-Fi 6 MT7921"), ("14C3", "0608", "Wi-Fi 6 RZ608"), ("14C3", "0616", "Wi-Fi 6E RZ616 / MT7922")],
    "broadcom": [("14E4", "43A0", "Wi-Fi BCM4360"), ("14E4", "43B1", "Wi-Fi BCM4352"), ("14E4", "43BA", "Wi-Fi BCM43602")],
}
VENDOR_PAGES = [
    ("Intel Wi-Fi (full package)", "https://www.intel.com/content/www/us/en/download/19351/"),
    ("Intel Ethernet (full package)", "https://www.intel.com/content/www/us/en/download/838943/"),
    ("Realtek PCIe Ethernet", "https://www.realtek.com/Download/List?cate_id=584"),
    ("Realtek USB Ethernet", "https://www.realtek.com/Download/List?cate_id=585"),
    ("Realtek Wi-Fi", "your laptop maker's support page (Realtek publishes Wi-Fi drivers only through PC makers)"),
    ("Killer / Qualcomm", "https://www.intel.com/content/www/us/en/download/19779/"),
    ("MediaTek Wi-Fi", "your laptop maker's support page (MediaTek has no public Windows download)"),
    ("Broadcom Wi-Fi", "your laptop maker's support page (Broadcom has no public Windows download)"),
]

def get(url, data=None, t=120):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode() if data else None, headers=UA)
    with urllib.request.urlopen(req, timeout=t) as r: return r.read()

def ver_key(v): return tuple(int(x) for x in re.findall(r"\d+", v or "")[:4])

def search(ven, dev):
    """Rows from the catalog for one hardware ID: (update id, title, products, version, size)."""
    hw = f"USB\\VID_{ven}&PID_{dev}" if ven in ("0BDA",) else f"PCI\\VEN_{ven}&DEV_{dev}"
    s = get(f"{CAT}/Search.aspx?q={urllib.parse.quote(hw)}").decode("utf-8", "replace")
    rows = []
    for m in re.finditer(r'<tr id="([0-9a-f-]{36})_R\d+".*?</tr>', s, re.S):
        cells = [html.unescape(re.sub(r"<[^>]+>", " ", c)).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", m.group(0), re.S)]
        cells = [re.sub(r"\s+", " ", c) for c in cells]
        if len(cells) < 7: continue
        rows.append({"id": m.group(1), "title": cells[1], "products": cells[2], "ver": cells[5], "size": cells[6]})
    return hw, rows

def pick(rows):
    ok = [r for r in rows if re.search(r"Windows 1[01]", r["products"]) and not re.search(r"arm64|Windows 11 Client,? version 2[45]H2 and later", r["title"] + r["products"], re.I)]
    ok = ok or [r for r in rows if re.search(r"Windows 1[01]", r["products"]) and not re.search(r"arm64", r["title"], re.I)]
    return max(ok, key=lambda r: ver_key(r["ver"])) if ok else None

def size_mb(s):
    m = re.match(r"([\d.]+)\s*(KB|MB|GB)", s or "")
    return float(m.group(1)) * {"KB": 1 / 1024, "MB": 1, "GB": 1024}[m.group(2)] if m else 0

def cab_url(uid):
    body = get(f"{CAT}/DownloadDialog.aspx", {"updateIDs": json.dumps([{"size": 0, "languages": "", "uidInfo": uid, "updateID": uid}])}).decode("utf-8", "replace")
    urls = re.findall(r"https://[^'\"]+\.cab", body)
    return urls[0] if urls else None

def extract(cab, dest):
    os.makedirs(dest, exist_ok=True)
    for cmd in (["bsdtar", "-xf", cab, "-C", dest], ["cabextract", "-q", "-d", dest, cab], ["7z", "x", "-y", f"-o{dest}", cab],
                ["7zz", "x", "-y", f"-o{dest}", cab], ["expand", "-F:*", cab, dest]):
        if not shutil.which(cmd[0]): continue
        try:
            if subprocess.run(cmd, capture_output=True, timeout=600).returncode == 0: return True
        except Exception: pass
    return False

def read_inf(p):
    raw = open(p, "rb").read()
    return raw.decode("utf-16", "replace") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("latin-1", "replace")

def inf_ids(p):
    """Hardware IDs from the [Manufacturer] -> [Models] sections, with the device name and driver version."""
    txt = read_inf(p); secs, cur = {}, None
    for line in txt.splitlines():
        line = line.split(";", 1)[0].strip()
        if not line: continue
        m = re.match(r"\[(.+)\]$", line)
        if m: cur = m.group(1).strip().lower(); secs.setdefault(cur, []); continue
        if cur is not None: secs[cur].append(line)
    strings = {}
    for line in [l for k, v in secs.items() if k == "strings" or k.startswith("strings.") and k in ("strings.0409", "strings.0009") for l in v]:
        m = re.match(r"([\w.]+)\s*=\s*\"?(.*?)\"?$", line)
        if m: strings[m.group(1).lower()] = m.group(2)
    ver = next((re.sub(r"^.*?,\s*", "", l.split("=", 1)[1]).strip() for l in secs.get("version", []) if l.lower().startswith("driverver")), "")
    models = []
    for line in secs.get("manufacturer", []):
        parts = [x.strip() for x in line.split("=", 1)[-1].split(",")]
        base = parts[0].lower(); decs = [x.lower() for x in parts[1:]]
        models += [base] + [f"{base}.{d}" for d in decs if "amd64" in d or not d.startswith("nt")]
    out = {}
    for sec in models:
        for line in secs.get(sec, []):
            if "=" not in line: continue
            name, rest = line.split("=", 1)
            name = name.strip(); name = strings.get(name.strip("%").lower(), name) if name.startswith("%") else name.strip('"')
            for h in re.findall(r"((?:PCI\\VEN_[0-9A-F]{4}&DEV_[0-9A-F]{4}|USB\\VID_[0-9A-F]{4}&PID_[0-9A-F]{4})[0-9A-Z_&]*)", rest, re.I):
                out.setdefault(h.upper(), name)
    return out, ver

def base_id(h):
    m = re.match(r"(PCI\\VEN_[0-9A-F]{4}&DEV_[0-9A-F]{4}|USB\\VID_[0-9A-F]{4}&PID_[0-9A-F]{4})", h.upper())
    return m.group(1) if m else h.upper()

PARSED = {}   # each .inf is read once per run, however often the index is rebuilt
def infs_in(to): return sorted(os.path.relpath(os.path.join(r, f), to).replace(os.sep, "/") + f"|{os.path.getsize(os.path.join(r, f))}" for r, _, fs in os.walk(to) for f in fs if f.lower().endswith(".inf") and not f.startswith("._"))

def build_index(to):
    idx = {}
    for root, _, files in os.walk(to):
        for f in files:
            if not f.lower().endswith(".inf") or f.startswith("._"): continue   # "._" files are a Mac's own notes
            p = os.path.join(root, f)
            try: ids, ver = PARSED[p] = PARSED.get(p) or inf_ids(p)
            except OSError: continue
            rel = os.path.relpath(p, to).replace(os.sep, "/")
            for h, name in ids.items():
                lst = idx.setdefault(base_id(h), [])
                e = next((x for x in lst if x["inf"] == rel), None)
                if e: e["full"] = sorted(set(e["full"] + [h])); continue
                lst.append({"inf": rel, "name": name, "ver": ver, "vendor": rel.split("/")[0], "full": [h]})
    cabs = sorted(os.path.relpath(os.path.join(r, f), to).replace(os.sep, "/") for r, _, fs in os.walk(to) for f in fs if f.lower().endswith(".cab"))
    tmp = os.path.join(to, "index.json.tmp")   # a full stick must not leave a cut-off index
    with open(tmp, "w") as f:
        json.dump({"made": time.strftime("%Y-%m-%d"), "source": "Microsoft Update Catalog", "ids": idx, "infs": infs_in(to), "unextracted_cabs": cabs}, f, indent=1)
    os.replace(tmp, os.path.join(to, "index.json"))
    return idx

def main(a):
    to = a[a.index("--to") + 1] if "--to" in a else os.path.join(os.path.dirname(HERE), "Tools", "netdrivers")
    vendors = a[a.index("--vendor") + 1].split(",") if "--vendor" in a else list(CHIPS)
    limit = int(a[a.index("--limit") + 1]) if "--limit" in a else 999
    dry = "--dry-run" in a
    os.makedirs(to, exist_ok=True)
    idx = build_index(to); got = have = bad = 0; total = 0.0; missing = []; seen = set()
    for v in vendors:
        for ven, dev, name in CHIPS.get(v, [])[:limit]:
            hw = f"USB\\VID_{ven}&PID_{dev}" if ven == "0BDA" else f"PCI\\VEN_{ven}&DEV_{dev}"
            if hw in idx: print(f"  have  {v} {name}"); have += 1; continue
            try:
                hw, rows = search(ven, dev); r = pick(rows)
                if not r: print(f"  none  {v} {name}: not in the Microsoft catalog"); missing.append(f"{name} ({hw})"); continue
                if r["id"] in seen: print(f"  same  {v} {name}: same package as above"); continue
                seen.add(r["id"]); total += size_mb(r["size"])
                if dry: print(f"  would {v} {name}: {r['title']} {r['ver']} ({r['size']})"); continue
                url = cab_url(r["id"])
                if not url: raise RuntimeError("catalog gave no download link")
                if not re.match(r"https://([a-z0-9.-]+\.)?(windowsupdate|microsoft)\.com/", url): raise RuntimeError(f"unexpected host {url}")
                data = get(url, t=900)
                if data[:4] != b"MSCF": raise RuntimeError("not a real .cab file")
                sha = re.search(r"_([0-9a-f]{40})\.cab$", url)
                if sha and hashlib.sha1(data).hexdigest() != sha.group(1): raise RuntimeError("checksum mismatch")
                d = os.path.join(to, v, re.sub(r"[^A-Za-z0-9.]+", "-", f"{r['title']}-{r['ver']}")[:80] + "-" + r["id"][:8])
                os.makedirs(d, exist_ok=True); cab = os.path.join(d, "package.cab"); open(cab, "wb").write(data)
                if extract(cab, d): os.remove(cab); how = "unpacked"
                else: how = "kept as .cab (unpacked on Windows with expand.exe)"
                with open(os.path.join(to, "fetched.txt"), "a") as f:
                    f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}  {v}  {r['title']} {r['ver']}  {url}  sha256={hashlib.sha256(data).hexdigest()}\n")
                idx = build_index(to); got += 1
                print(f"  got   {v} {name}: {r['title']} {r['ver']} ({len(data) // 1048576} MB, {how})")
            except Exception as e:
                print(f"  FAIL  {v} {name}: {e}"); bad += 1; missing.append(f"{name} ({hw}): {e}")
    with open(os.path.join(to, "MISSING.txt"), "w") as f:
        f.write("Not fetched automatically. Get these by hand on a computer with internet and unpack them into this folder,\n"
                "then run netdrivers-fetch.py again to re-index (or just copy the .inf folders; netdrivers.py also scans .inf files).\n\n")
        for n, p in VENDOR_PAGES: f.write(f"  {n}: {p}\n")
        if missing: f.write("\nChips with no catalog package this time:\n" + "".join(f"  {m}\n" for m in missing))
    idx = build_index(to)
    mb = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(to) for f in fs) / 1048576
    print(f"\n{got} fetched, {have} already here, {bad} failed; index has {len(idx)} hardware IDs; "
          + (f"would download about {total:.0f} MB" if dry else f"pack is {mb:.0f} MB") + f", in {to}")
    return 1 if bad and not got and not have else 0

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
