#!/usr/bin/env python3
"""Test web server for tests-selffinish.sh: serves fake stick extras from a folder, the way the real download
sites do (byte ranges, redirects), plus ways of going wrong on purpose:

  /files/NAME    normal, with byte ranges (resume)          /redirect/NAME  302 to /files/NAME
  /cut/NAME      the first request stops half-way           /bad/NAME       always damaged (one byte changed)
  /flaky/NAME    damaged the first time, fine after that    /slow/NAME      trickles (to stop it part-way)
  /norange/NAME  ignores byte ranges                        /mark/TEXT      just logs TEXT (order checks)
  anything else  404

  python3 tests-selffinish-server.py FOLDER PORTFILE LOGFILE
Writes the chosen port to PORTFILE and one line per request to LOGFILE: "METHOD PATH RANGE".
Uses only the Python standard library. Listens on 127.0.0.1 only.
"""
import os, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT, PORTFILE, LOGFILE = sys.argv[1], sys.argv[2], sys.argv[3]
SEEN = set()
LOCK = threading.Lock()


def log(line):
    with LOCK:
        with open(LOGFILE, "a") as f: f.write(line + "\n")


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a): pass

    def send_plain(self, code, body=b""):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD": self.wfile.write(body)

    def do_HEAD(self): self.handle_any()
    def do_GET(self): self.handle_any()

    def handle_any(self):
        rng = self.headers.get("Range", "-")
        log(f"{self.command} {self.path} {rng}")
        parts = self.path.split("/", 2)
        if len(parts) == 2 and parts[1] and os.path.isfile(os.path.join(ROOT, os.path.basename(parts[1]))):
            parts = ["", "files", parts[1]]                  # /NAME at the top: a mirror, as ClamAV's updater asks for it
        if len(parts) < 3: return self.send_plain(200, b"ok")
        mode, name = parts[1], os.path.basename(parts[2])
        if mode == "mark": return self.send_plain(200, b"ok")
        if mode == "redirect":
            self.send_response(302); self.send_header("Location", "/files/" + name)
            self.send_header("Content-Length", "0"); self.send_header("Connection", "close"); self.end_headers(); return
        path = os.path.join(ROOT, name)
        if not os.path.isfile(path): return self.send_plain(404, b"not here")
        data = open(path, "rb").read()
        key = mode + "/" + name
        with LOCK:
            first = key not in SEEN
            if self.command == "GET": SEEN.add(key)
        if mode == "bad" or (mode == "flaky" and first):
            data = bytearray(data); data[len(data) // 2] ^= 0xFF; data = bytes(data)
        start, end, code = 0, len(data) - 1, 200
        if rng != "-" and mode != "norange" and rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            start = int(a) if a else 0
            end = min(int(b), len(data) - 1) if b else len(data) - 1
            if start >= len(data):
                self.send_response(416); self.send_header("Content-Range", f"bytes */{len(data)}")
                self.send_header("Content-Length", "0"); self.send_header("Connection", "close"); self.end_headers(); return
            code = 206
        body = data[start:end + 1]
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Accept-Ranges", "bytes")
        if code == 206: self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command == "HEAD": return
        try:
            if mode == "cut" and first:
                self.wfile.write(body[: len(body) // 2]); self.wfile.flush()
                self.connection.shutdown(2); return
            if mode == "slow":
                for i in range(0, len(body), 65536):
                    self.wfile.write(body[i:i + 65536]); self.wfile.flush(); time.sleep(0.15)
                return
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
srv.daemon_threads = True
with open(PORTFILE + ".tmp", "w") as f: f.write(str(srv.server_address[1]))
os.replace(PORTFILE + ".tmp", PORTFILE)
srv.serve_forever()
