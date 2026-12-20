# Adversarial tests for ransomlab's fakenet (lab-only; talks to 127.0.0.1 only).
import json, os, resource, socket, ssl, subprocess, sys, threading, time
FN = sys.argv[1]; LOG = sys.argv[2]
os.makedirs(LOG, exist_ok=True)
HP, SP, TP, DNSP = int(os.environ.get("HP", 8080)), int(os.environ.get("SP", 8443)), int(os.environ.get("TP", 16667)), int(os.environ.get("DNSP", 53))
if os.environ.get("HP"):
    p = subprocess.Popen([sys.executable, FN, "--logdir", LOG, "--bind", "127.0.0.1", "--http", str(HP), "--https", str(SP), "--tcp", str(TP), "--no-dns", "--seconds", "300"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
else:
    p = subprocess.Popen([sys.executable, FN, "--logdir", LOG, "--test", "--seconds", "300"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
time.sleep(3)
R = {}
def rss():
    try:
        return subprocess.run(["ps", "-o", "rss=", "-p", str(p.pid)], capture_output=True, text=True).stdout.strip() + " kB"
    except Exception: return "?"
def https_get(timeout=4):
    c = ssl.create_default_context(); c.check_hostname = False; c.verify_mode = ssl.CERT_NONE
    s = socket.create_connection(("127.0.0.1", SP), timeout=timeout)
    s = c.wrap_socket(s, server_hostname="x"); s.sendall(b"GET /status?id=abc123 HTTP/1.0\r\n\r\n")
    return s.recv(60)
try: R["https_ok_before"] = str(https_get())[:40]
except Exception as e: R["https_ok_before"] = "FAIL " + type(e).__name__
# 1. TLS stall: one silent client holds the accept loop
stall = socket.create_connection(("127.0.0.1", SP)); time.sleep(0.5)
try: R["https_while_one_silent_client"] = str(https_get())[:40]
except Exception as e: R["https_while_one_silent_client"] = "BLOCKED " + type(e).__name__
stall.close()
# 2. Garbage TLS
try:
    g = socket.create_connection(("127.0.0.1", SP), timeout=3); g.sendall(os.urandom(4000)); g.close()
except Exception: pass
time.sleep(0.5)
try: R["https_after_garbage"] = str(https_get())[:40]
except Exception as e: R["https_after_garbage"] = "FAIL " + type(e).__name__
# 3. Header bomb: 60 MB of headers on one request
R["rss_before_bomb"] = rss()
try:
    b = socket.create_connection(("127.0.0.1", HP), timeout=20); b.sendall(b"GET / HTTP/1.1\r\n")
    line = b"X-A: " + b"a" * 60000 + b"\r\n"
    tb = time.time()
    for _ in range(1000):
        b.sendall(line)
        if time.time() - tb > 20: R["header_bomb_stalled"] = True; break
    R["rss_after_60MB_headers"] = rss()
    b.close()
except Exception as e: R["header_bomb"] = "closed by server " + type(e).__name__
R["rss_after_60MB_headers"] = R.get("rss_after_60MB_headers") or rss()
t1 = time.time()
try:
    c = socket.create_connection(("127.0.0.1", HP), timeout=10); c.sendall(b"GET / HTTP/1.0\r\n\r\n"); c.recv(15)
    R["http_reply_secs_after_bomb"] = round(time.time() - t1, 2)
except Exception as e: R["http_reply_secs_after_bomb"] = "NO REPLY in 10s " + type(e).__name__
# 4. Bad content-length / weird request lines
for raw in (b"\r\n", b"GET\r\n\r\n", b"POST / HTTP/1.1\r\nContent-Length: -5\r\n\r\n", b"POST / HTTP/1.1\r\nContent-Length: zz\r\n\r\n",
            b"POST / HTTP/1.1\r\nContent-Length: 99999999999\r\n\r\nabc", b"\x00\xff" * 1000):
    try:
        s = socket.create_connection(("127.0.0.1", HP), timeout=2); s.sendall(raw); s.shutdown(socket.SHUT_WR); s.recv(100); s.close()
    except Exception: pass
# 5. DNS garbage
u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
for pkt in (b"", b"\x00" * 11, b"\x12\x34" + b"\x00" * 10 + b"\x3f" * 300, b"\x12\x34\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00\xc0\x0c\x00\x01\x00\x01", os.urandom(512)):
    try: u.sendto(pkt, ("127.0.0.1", DNSP))
    except Exception: pass
time.sleep(0.5)
q = b"\xab\xcd\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00\x07example\x03com\x00\x00\x01\x00\x01"
u.settimeout(2); u.sendto(q, ("127.0.0.1", DNSP))
try: d = u.recv(512); R["dns_after_garbage"] = socket.inet_ntoa(d[-4:])
except Exception as e: R["dns_after_garbage"] = "FAIL " + type(e).__name__
# 6. Key flood: 3000 requests each with a fresh key -> O(n^2) rewrite of leaked-keys.json
t0 = time.time(); n = 0
def flood(k):
    global n
    for i in range(k):
        if time.time() - t0 > 30: break
        try:
            s = socket.create_connection(("127.0.0.1", HP), timeout=5)
            s.sendall(b"GET /?key=" + os.urandom(16).hex().encode() + b" HTTP/1.0\r\n\r\n"); s.recv(10); s.close(); n += 1
        except Exception: pass
ths = [threading.Thread(target=flood, args=(300,)) for _ in range(10)]
[t.start() for t in ths]; [t.join() for t in ths]
R["key_flood_3000_secs"] = round(time.time() - t0, 1)
R["leaked_keys_json_bytes"] = os.path.getsize(os.path.join(LOG, "leaked-keys.json")) if os.path.exists(os.path.join(LOG, "leaked-keys.json")) else 0
# 7. Log flood: 10 s of big requests
t0 = time.time(); big = b"POST /x HTTP/1.0\r\nContent-Length: 8000\r\n\r\n" + b"Z" * 8000
def lf():
    while time.time() - t0 < 10:
        try:
            s = socket.create_connection(("127.0.0.1", HP), timeout=5); s.sendall(big); s.recv(10); s.close()
        except Exception: pass
ths = [threading.Thread(target=lf) for _ in range(8)]; [t.start() for t in ths]; [t.join() for t in ths]
R["log_bytes_after_10s_flood"] = os.path.getsize(os.path.join(LOG, "fakenet.jsonl"))
# 8. Connection hoard: 3000 idle connections -> threads
held = []
for i in range(600):
    try: held.append(socket.create_connection(("127.0.0.1", TP), timeout=2))
    except Exception as e: R["hoard_failed_at"] = i; break
R["threads_in_fakenet"] = subprocess.run("ps -M -p %d | wc -l" % p.pid if sys.platform == "darwin" else "ls /proc/%d/task | wc -l" % p.pid, shell=True, capture_output=True, text=True).stdout.strip()
R["http_after_header_bomb"] = None
try: R["http_after_header_bomb"] = "x"
except Exception: pass
def _get():
    c = socket.create_connection(("127.0.0.1", HP), timeout=3); c.sendall(b"GET / HTTP/1.0\r\n\r\n"); return c.recv(15).decode()
try: R["http_while_hoarded"] = _get()
except Exception as e: R["http_while_hoarded"] = "FAIL " + type(e).__name__
for s in held: s.close()
R["fakenet_alive"] = p.poll() is None
R["rss_end"] = rss()
p.kill()
print(json.dumps(R, indent=1))
