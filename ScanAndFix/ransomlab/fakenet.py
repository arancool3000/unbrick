#!/usr/bin/env python3
"""A fake internet for the ransomware lab. FULLY OFFLINE: it answers the sample itself and nothing it
says ever leaves this computer. It never contacts a real server, never pays anyone, never reaches a
criminal's machine. Its whole job is to stand in for "the internet" so a sample detonated in isolation
believes it is online - and to write down everything the sample tries to say.

What it does:
  * DNS (UDP+TCP 53): answers every name with our own address, so every connection the sample makes
    lands back here.
  * HTTP (80, 8080, 8000, 8888, ...) and HTTPS (443, 8443, ...) with a throwaway self-signed certificate:
    logs the full request and replies to payment / status / check-in calls with every plausible "paid"
    answer at once (200 OK, {"paid":true}, {"status":"paid"}, "OK", and an echo of whatever id or key the
    sample sent), in the hope the sample's own "you have paid, here are your files" routine then runs.
  * Raw TCP stubs on other common ports (IRC 6667/6697, Tor SOCKS 9050/9150, SMTP 25, a catch-all):
    accept, log the bytes, answer with a friendly-looking banner.
  * Records any key-like material the sample sends out: hex or base64 blobs of 16/24/32 bytes, RSA/PEM
    blocks, and JSON fields called key / iv / id / nonce / secret / token.

Everything is logged in full to <logdir>/fakenet.jsonl (one JSON object per line) and any key-like
material to <logdir>/leaked-keys.json.

  python3 fakenet.py --logdir DIR [--ip 10.7.0.1] [--bind 0.0.0.0] [--seconds N]
                     [--http 80,8080] [--https 443,8443] [--tcp 6667,9050,25] [--no-dns] [--test]

--test uses high ports (no admin rights needed) and binds to 127.0.0.1, for trying the responder out.
Standard library only; the self-signed certificate uses `openssl` if present, otherwise `cryptography`.
"""
import argparse
import base64
import json
import os
import re
import socket
import socketserver
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time

# ---------------------------------------------------------------- key sniffing
# Hex runs are found as whole runs first (linear time), then only exact 32/48/64-char runs are kept: a
# naive "\b(hex{32}|hex{48}|hex{64})\b" re-scans every position of a long hex run and, because the regex
# engine holds the interpreter lock, one malicious request could freeze the whole fake internet.
_HEXRUN = re.compile(rb"[0-9a-fA-F]{32,}")
_B64 = re.compile(rb"[A-Za-z0-9+/_-]{22,}={0,2}")
_PEM = re.compile(rb"-----BEGIN [A-Z0-9 ]*-----[\s\S]{16,4000}?-----END [A-Z0-9 ]*-----")
_KEYFIELDS = ("key", "iv", "id", "nonce", "secret", "token", "aes", "rsa", "password", "uid", "victim")


SCAN_LIMIT = 256 * 1024        # only the first 256 KB of any one message is searched for keys
MAX_KEYS = 2000                # at most this many distinct key-like values are kept per lab run
MAX_LOG_BYTES = 64 * 1024 * 1024   # the request log stops growing at 64 MB (a flood can't fill the disk)


def scan_for_keys(blob, source):
    """Return a list of key-like things found in `blob` (bytes). Never raises."""
    blob = bytes(blob[:SCAN_LIMIT])
    found = []
    seen = set()

    def add(kind, raw):
        h = raw.hex() if isinstance(raw, (bytes, bytearray)) else str(raw)
        sig = (kind, h[:200])
        if sig in seen:
            return
        seen.add(sig)
        n = len(raw) if isinstance(raw, (bytes, bytearray)) else len(h) // 2
        found.append({"source": source, "kind": kind, "bytes": n,
                      "hex": h[:512] if kind != "pem" else None,
                      "pem": raw.decode("latin1")[:4000] if kind == "pem" else None})

    try:
        for m in _PEM.finditer(blob):
            add("pem", m.group(0))
        for m in _HEXRUN.finditer(blob):
            run = m.group(0)
            a, b = m.start(), m.end()
            if len(run) in (32, 48, 64) and not (a and blob[a - 1:a].isalnum()) and not blob[b:b + 1].isalnum():
                add("hex%d" % (len(run) // 2), bytes.fromhex(run.decode()))
        for m in _B64.finditer(blob):
            tok = m.group(0)
            for variant in (tok, tok.replace(b"-", b"+").replace(b"_", b"/")):
                try:
                    raw = base64.b64decode(variant + b"=" * (-len(variant) % 4), validate=False)
                except Exception:
                    continue
                if len(raw) in (16, 24, 32, 48, 128, 256, 270, 294):
                    add("base64-%d" % len(raw), raw)
                    break
        # JSON fields that look like secrets
        try:
            obj = json.loads(blob.decode("utf-8", "replace"))
            stack = [obj]
            while stack:
                cur = stack.pop()
                if isinstance(cur, dict):
                    for k, v in cur.items():
                        if isinstance(v, (dict, list)):
                            stack.append(v)
                        elif isinstance(v, str) and any(f in k.lower() for f in _KEYFIELDS) and len(v) >= 8:
                            add("json:" + k.lower()[:24], v.encode("latin1", "replace"))
                elif isinstance(cur, list):
                    stack.extend(cur)
        except Exception:
            pass
    except Exception:
        pass
    return found


# ---------------------------------------------------------------- the lab's shared state
class Lab:
    def __init__(self, logdir, answer_ip):
        self.logdir = logdir
        self.answer_ip = answer_ip
        self.lock = threading.Lock()
        self.keys = []
        self._seen = set()
        self._logged = 0
        self._log_full = False
        os.makedirs(logdir, exist_ok=True)
        self.logfile = os.path.join(logdir, "fakenet.jsonl")
        self.keyfile = os.path.join(logdir, "leaked-keys.json")

    def log(self, record):
        record["t"] = time.time()
        line = json.dumps(record, ensure_ascii=False)[:20000] + "\n"
        with self.lock:
            if self._log_full:
                return
            if self._logged + len(line) > MAX_LOG_BYTES:
                self._log_full = True
                line = json.dumps({"event": "log-full", "t": time.time(),
                                   "note": "the sample flooded the fake internet; later requests are answered "
                                           "but no longer written down"}) + "\n"
            try:
                with open(self.logfile, "a", encoding="utf-8") as f:
                    f.write(line)
                self._logged += len(line)
            except OSError:
                pass

    def note_keys(self, blob, source):
        got = scan_for_keys(blob, source)
        if not got:
            return []
        with self.lock:
            fresh = []
            for k in got:
                sig = (k["kind"], k.get("hex") or k.get("pem"))
                if sig in self._seen or len(self.keys) >= MAX_KEYS:
                    continue
                self._seen.add(sig)
                fresh.append(k)
            if not fresh:
                return []
            got = fresh
            self.keys.extend(got)
            try:
                with open(self.keyfile, "w", encoding="utf-8") as f:
                    json.dump(self.keys, f, indent=1)
            except OSError:
                pass
        self.log({"event": "key-like-material", "source": source,
                  "kinds": [k["kind"] for k in got]})
        return got


# ---------------------------------------------------------------- the "paid" answer
# A body that satisfies both JSON parsers and crude substring checks ("paid", "true", "OK", "1", "yes").
def paid_json(echo=None):
    body = {"paid": True, "status": "paid", "state": "paid", "payment": "confirmed",
            "decrypted": True, "success": True, "ok": "OK", "result": "OK", "code": 1,
            "answer": "yes", "message": "payment received, your files are unlocked"}
    if echo:
        body["echo"] = echo
        body["id"] = echo
        body["key"] = echo
    return json.dumps(body).encode()


MAX_HEADERS = 100
MAX_HEADER_BYTES = 64 * 1024


class HTTPHandler(socketserver.StreamRequestHandler):
    timeout = 20

    def setup(self):
        # HTTPS: do the TLS handshake HERE, in this connection's own thread and under a time limit. Doing it
        # in the listener (a wrapped listening socket) let one silent client freeze every HTTPS port.
        self.request.settimeout(self.timeout)
        ctx = getattr(self.server, "sslctx", None)
        if ctx is not None:
            self.request = ctx.wrap_socket(self.request, server_side=True)
        socketserver.StreamRequestHandler.setup(self)

    def handle(self):
        lab = self.server.lab
        try:
            raw = self.rfile.readline(65536)
            if not raw:
                return
            line = raw.decode("latin1", "replace").strip()
            parts = line.split(" ")
            method = parts[0] if parts else ""
            path = parts[1] if len(parts) > 1 else "/"
            headers = {}
            total = raw
            count = 0
            while True:
                h = self.rfile.readline(65536)
                count += 1
                if count > MAX_HEADERS or len(total) + len(h) > MAX_HEADER_BYTES:
                    break                                  # header flood: stop reading, answer anyway
                total += h
                if h in (b"\r\n", b"\n", b""):
                    break
                if b":" in h:
                    k, v = h.decode("latin1", "replace").split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            try:
                length = int(headers.get("content-length", "0") or "0")
            except ValueError:
                length = 0
            body = self.rfile.read(min(length, 4 * 1024 * 1024)) if length > 0 else b""
            lab.log({"event": "http", "scheme": self.server.scheme, "port": self.server.server_address[1],
                     "method": method, "path": path[:2000], "host": headers.get("host", ""),
                     "headers": {k: v[:400] for k, v in headers.items()},
                     "body": body[:8000].decode("latin1", "replace")})
            lab.note_keys(total + body, "http:%s%s" % (headers.get("host", ""), path[:200]))
            lab.note_keys(path.encode("latin1", "replace"), "http-path")

            echo = None
            m = re.search(r"(?:id|uid|victim|key)=([A-Za-z0-9+/_=-]{6,256})", path)
            if m:
                echo = m.group(1)
            resp = paid_json(echo)
            self.wfile.write(b"HTTP/1.1 200 OK\r\n"
                             b"Content-Type: application/json\r\n"
                             b"X-Paid: true\r\nX-Status: paid\r\n"
                             b"Access-Control-Allow-Origin: *\r\n"
                             b"Content-Length: " + str(len(resp)).encode() + b"\r\n"
                             b"Connection: close\r\n\r\n" + resp)
        except Exception:
            try:
                self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK")
            except Exception:
                pass


class RawHandler(socketserver.BaseRequestHandler):
    # IRC / SOCKS / SMTP / unknown: greet, read a little, log it, answer plausibly.
    BANNERS = {25: b"220 mail.local ESMTP ready\r\n",
               6667: b":irc.local NOTICE * :welcome\r\n", 6697: b":irc.local NOTICE * :welcome\r\n"}

    def handle(self):
        lab = self.server.lab
        port = self.server.server_address[1]
        try:
            self.request.settimeout(8)
            if port in self.BANNERS:
                self.request.sendall(self.BANNERS[port])
            chunks = b""
            while len(chunks) < 65536:
                try:
                    d = self.request.recv(4096)
                except socket.timeout:
                    break
                if not d:
                    break
                chunks += d
                # Tor-style SOCKS5: answer the handshake so the sample "connects".
                if port in (9050, 9150) and chunks[:1] == b"\x05":
                    try:
                        self.request.sendall(b"\x05\x00")                         # no auth
                        self.request.sendall(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")  # succeeded
                    except Exception:
                        pass
                elif port in (6667, 6697):
                    try:
                        self.request.sendall(b":irc.local 001 user :welcome\r\n")
                    except Exception:
                        pass
                else:
                    try:
                        self.request.sendall(b"OK\r\n")
                    except Exception:
                        pass
            lab.log({"event": "tcp", "port": port, "bytes": len(chunks),
                     "data": chunks[:4000].decode("latin1", "replace")})
            lab.note_keys(chunks, "tcp:%d" % port)
        except Exception:
            pass


# ---------------------------------------------------------------- DNS
class DNSHandler(socketserver.BaseRequestHandler):
    def handle(self):
        lab = self.server.lab
        try:
            data, sock = self.request
            if len(data) < 12:
                return
            name, off = self._qname(data, 12)
            lab.log({"event": "dns", "name": name})
            # Build an answer: echo header with QR=1, one question, one answer (A -> answer_ip).
            tid = data[:2]
            flags = b"\x81\x80"                       # standard response, no error
            header = tid + flags + b"\x00\x01\x00\x01\x00\x00\x00\x00"
            question = data[12:off]
            answer = (b"\xc0\x0c" + b"\x00\x01" + b"\x00\x01" +
                      struct.pack(">I", 60) + b"\x00\x04" +
                      socket.inet_aton(lab.answer_ip))
            sock.sendto(header + question + answer, self.client_address)
        except Exception:
            pass

    @staticmethod
    def _qname(data, off):
        labels = []
        while off < len(data):
            n = data[off]
            if n == 0:
                off += 1
                break
            if n & 0xC0:                              # compression pointer: stop
                off += 2
                break
            labels.append(data[off + 1:off + 1 + n].decode("latin1", "replace"))
            off += 1 + n
        return ".".join(labels), off + 4             # skip QTYPE+QCLASS


# ---------------------------------------------------------------- server glue
MAX_CONNECTIONS = 128          # per listener: a connection flood gets refused instead of exhausting threads


class _TCP(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True
    block_on_close = False

    def __init__(self, *a, **kw):
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        socketserver.ThreadingTCPServer.__init__(self, *a, **kw)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)                # full: drop this one, keep serving the rest
            return
        socketserver.ThreadingTCPServer.process_request(self, request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            socketserver.ThreadingTCPServer.process_request_thread(self, request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request, client_address):
        pass                                              # never print a traceback for a bad client


class _UDP(socketserver.UDPServer):
    # DNS answers are tiny: handle them in the listener thread (no thread per packet to flood).
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        pass


def _selfsigned():
    """Return (certfile, keyfile) paths for a throwaway self-signed cert. Tries cryptography, then openssl."""
    d = tempfile.mkdtemp(prefix="fakenet-cert-")              # 0700, private to this run
    cert, key = os.path.join(d, "c.pem"), os.path.join(d, "k.pem")
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID
        import datetime
        k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "*")])
        now = datetime.datetime.utcnow()
        c = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
             .public_key(k.public_key()).serial_number(x509.random_serial_number())
             .not_valid_before(now - datetime.timedelta(days=1))
             .not_valid_after(now + datetime.timedelta(days=3650))
             .add_extension(x509.SubjectAlternativeName([x509.DNSName("*"), x509.DNSName("localhost")]), False)
             .sign(k, hashes.SHA256()))
        with open(key, "wb") as f:
            f.write(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                    serialization.NoEncryption()))
        with open(cert, "wb") as f:
            f.write(c.public_bytes(serialization.Encoding.PEM))
        return cert, key
    except Exception:
        pass
    try:
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                        "-keyout", key, "-out", cert, "-days", "3650", "-subj", "/CN=*"],
                       check=True, capture_output=True, timeout=60)
        return cert, key
    except Exception:
        return None, None


DEFAULT_HTTP = [80, 8080, 8000, 8888, 8081, 5000]
DEFAULT_HTTPS = [443, 8443, 4443]
DEFAULT_TCP = [25, 6667, 6697, 9050, 9150, 21]


def start(lab, bind="0.0.0.0", http_ports=None, https_ports=None, tcp_ports=None, dns=True):
    """Open every listener in its own thread. Returns a list of (name, server) that were opened."""
    http_ports = DEFAULT_HTTP if http_ports is None else http_ports
    https_ports = DEFAULT_HTTPS if https_ports is None else https_ports
    tcp_ports = DEFAULT_TCP if tcp_ports is None else tcp_ports
    opened = []

    def spin(srv, name):
        t = threading.Thread(target=srv.serve_forever, name=name, daemon=True)
        t.start()
        opened.append((name, srv))

    def try_open(factory, port, name):
        try:
            srv = factory(port)
            spin(srv, name)
            lab.log({"event": "listen", "name": name, "port": port})
        except OSError as e:
            lab.log({"event": "listen-failed", "name": name, "port": port, "why": e.__class__.__name__})

    if dns:
        try_open(lambda p: _UDP((bind, p), DNSHandler), 53, "dns-udp")

        class _DNSTCP(socketserver.BaseRequestHandler):
            def handle(self):
                try:
                    ln = self.request.recv(2)
                    if len(ln) == 2:
                        self.request.recv(struct.unpack(">H", ln)[0])
                    self.server.lab.log({"event": "dns-tcp"})
                except Exception:
                    pass
        try_open(lambda p: _TCP((bind, p), _DNSTCP), 53, "dns-tcp")

    sslctx = None
    cert, key = _selfsigned()
    if cert:
        try:
            sslctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            sslctx.load_cert_chain(cert, key)
        except Exception:
            sslctx = None

    def http_factory(port, scheme):
        srv = _TCP((bind, port), HTTPHandler)
        srv.lab = lab
        srv.scheme = scheme
        srv.sslctx = None
        if scheme == "https":
            if sslctx is None:
                srv.server_close()
                raise OSError("no-cert")
            srv.sslctx = sslctx                           # wrapped per connection, in its own thread
        return srv

    for p in http_ports:
        if p:
            try_open(lambda port: http_factory(port, "http"), p, "http")
    for p in https_ports:
        if p:
            try_open(lambda port: http_factory(port, "https"), p, "https")
    for p in tcp_ports:
        if p:
            def raw_factory(port):
                srv = _TCP((bind, port), RawHandler)
                srv.lab = lab
                return srv
            try_open(raw_factory, p, "tcp")

    for _, srv in opened:
        srv.lab = lab
    return opened


def main(argv=None):
    a = argparse.ArgumentParser(description="Fake offline internet for the ransomware lab.")
    a.add_argument("--logdir", required=True)
    a.add_argument("--ip", default="127.0.0.1", help="address every DNS name resolves to")
    a.add_argument("--bind", default="127.0.0.1", help="address to listen on (default: this computer only)")
    a.add_argument("--http", default="")
    a.add_argument("--https", default="")
    a.add_argument("--tcp", default="")
    a.add_argument("--no-dns", action="store_true")
    a.add_argument("--seconds", type=float, default=0, help="stop after N seconds (0 = run until killed)")
    a.add_argument("--test", action="store_true", help="high ports on 127.0.0.1, no admin needed")
    o = a.parse_args(argv)

    def ports(s, default):
        return [int(x) for x in s.split(",") if x.strip().isdigit()] if s else default

    lab = Lab(o.logdir, o.ip)
    if o.test:
        bind, http, https, tcp, dns = "127.0.0.1", [8080, 8000], [8443], [16667, 19050], True
    else:
        bind = o.bind
        http = ports(o.http, None)
        https = ports(o.https, None)
        tcp = ports(o.tcp, None)
        dns = not o.no_dns
    opened = start(lab, bind=bind, http_ports=http, https_ports=https, tcp_ports=tcp, dns=dns)
    print("fakenet listening (%d ports) -> every name answers as %s; log %s"
          % (len(opened), o.ip, lab.logfile), flush=True)
    try:
        if o.seconds > 0:
            time.sleep(o.seconds)
        else:
            while True:
                time.sleep(3600)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as e:                                # plain English, never a traceback
        print("WARNING the fake internet could not start (%s)" % type(e).__name__, flush=True)
        sys.exit(1)
