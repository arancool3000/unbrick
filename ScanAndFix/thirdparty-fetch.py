#!/usr/bin/env python3
"""Fetch the free third-party Windows repair tools listed in thirdparty.json onto the stick ahead of time, so the
Windows boot menu (T) has them without internet.   python3 thirdparty-fetch.py [--to "<stick>/System files/Tools/3rdparty"]"""
import io, json, os, re, sys, urllib.request, zipfile, hashlib, time
HERE = os.path.dirname(os.path.abspath(__file__))
UA = {"User-Agent": "Mozilla/5.0 Unbrick"}
def get(url):
    ua = {"User-Agent": "Unbrick/1.0"} if "sourceforge.net/" in url else UA   # SourceForge gives anything calling itself a browser a web page, not the file
    with urllib.request.urlopen(urllib.request.Request(url, headers=ua), timeout=120) as r: return r.read(), r.geturl()
def check(t, data):
    """A tool with a pinned fingerprint must match it: a changed file or an error page is never saved."""
    if t.get("sha256") and hashlib.sha256(data).hexdigest() != t["sha256"]: raise ValueError("the download isn't the file Unbrick expects, so it wasn't saved")
    if data[:200].lstrip().lower().startswith((b"<!doc", b"<html", b"<head")): raise ValueError("the website sent a web page instead of the file, so it wasn't saved")
def main(a):
    to = a[a.index("--to") + 1] if "--to" in a else os.path.join(os.path.dirname(HERE), "Tools", "3rdparty")
    tools = json.load(open(os.path.join(HERE, "thirdparty.json"), encoding="utf-8"))["tools"]; ok = bad = man = 0
    for t in tools:
        d = os.path.join(to, t["id"]); exe = os.path.basename(t["run"].replace("\\", "/"))
        if os.path.isdir(d) and any(exe in fs for _, _, fs in os.walk(d)): print(f"  have  {t['name']}"); ok += 1; continue
        if t.get("manual") or t.get("page"):
            print(f"  page  {t['name']}: download it yourself from {t.get('page')}"); man += 1; continue
        try:
            url = t.get("url")
            if t.get("github"):
                rel = json.loads(get(f"https://api.github.com/repos/{t['github']}/releases/latest")[0])
                url = next(x["browser_download_url"] for x in rel["assets"] if re.search(t["asset"], x["name"]))
            data, final = get(url); check(t, data); os.makedirs(d, exist_ok=True)
            name = t.get("save") or os.path.basename(urllib.parse.urlparse(final).path) or exe
            if name.endswith(".zip") or data[:2] == b"PK" and not name.endswith(".exe"):
                zipfile.ZipFile(io.BytesIO(data)).extractall(d)
            else:
                with open(os.path.join(d, name + ".part"), "wb") as f: f.write(data)   # half a file must never count as "have"
                os.replace(os.path.join(d, name + ".part"), os.path.join(d, name))
            with open(os.path.join(to, "fetched.txt"), "a") as f:
                f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}  {t['id']}  {final}  sha256={hashlib.sha256(data).hexdigest()}\n")
            print(f"  got   {t['name']}  ({len(data)//1024} KB)"); ok += 1
        except Exception as e:
            print(f"  FAIL  {t['name']}: {e}"); bad += 1
    print(f"\n{ok} ready, {bad} failed, {man} to download by hand, in {to}"); return 1 if bad else 0
import urllib.parse
if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
