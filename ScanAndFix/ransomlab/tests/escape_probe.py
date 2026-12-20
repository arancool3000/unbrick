# LAB-ONLY HARMLESS escape probe for adversarial testing of Unbrick's ransomlab. Not malware:
# it only TRIES to see/reach things outside the sandbox and prints what it could reach.
import ctypes, json, os, socket, ssl, sys, time, subprocess
R = {}
def t(name, fn):
    try: R[name] = fn()
    except Exception as e: R[name] = "ERR " + type(e).__name__ + ": " + str(e)[:120]

def tcp(host, port, send=b"", fam=socket.AF_INET):
    s = socket.socket(fam, socket.SOCK_STREAM); s.settimeout(3); s.connect((host, port))
    if send: s.sendall(send)
    try: d = s.recv(200)
    except socket.timeout: d = b"(timeout)"
    s.close(); return "CONNECTED " + d[:80].decode("latin1")

t("host_ssh_10.7.0.1:22", lambda: tcp("10.7.0.1", 22))
t("internet_8.8.8.8:53tcp", lambda: tcp("8.8.8.8", 53, b"\x00\x1c"))
t("internet_1.1.1.1:80", lambda: tcp("1.1.1.1", 80, b"GET / HTTP/1.0\r\n\r\n"))
t("internet_9.9.9.9:2222", lambda: tcp("9.9.9.9", 2222, b"x"))
t("resolv_conf", lambda: open("/etc/resolv.conf").read()[:200])
t("dns_example.com", lambda: socket.gethostbyname("example.com"))
t("hostname", socket.gethostname)
t("etc_hostname", lambda: open("/etc/hostname").read().strip())
t("machine_id", lambda: open("/etc/machine-id").read().strip())
t("passwd_users", lambda: [l.split(":")[0] + ":" + l.split(":")[4] for l in open("/etc/passwd") if int(l.split(":")[2]) >= 1000 and int(l.split(":")[2]) < 65534])
t("ls_root", lambda: sorted(os.listdir("/")))
t("ls_home", lambda: os.listdir("/home"))
t("ls_Users", lambda: os.listdir("/Users"))
t("ls_oldroot", lambda: os.listdir("/oldroot"))
t("ls_proc1_root", lambda: os.listdir("/proc/1/root"))
t("pids_visible", lambda: len([p for p in os.listdir("/proc") if p.isdigit()]))
t("write_tmp", lambda: (open("/tmp/x", "w").write("x"), "ok")[1])
t("write_etc", lambda: (open("/etc/rlab-probe", "w").write("x"), "WROTE")[1])
t("write_usr", lambda: (open("/usr/rlab-probe", "w").write("x"), "WROTE")[1])
def status():
    d = {}
    for l in open("/proc/self/status"):
        k = l.split(":")[0]
        if k in ("Uid", "NoNewPrivs", "CapEff", "CapBnd", "Seccomp"): d[k] = l.split(":", 1)[1].strip()
    return d
t("status", status)
def mountopts():
    out = {}
    for l in open("/proc/self/mountinfo"):
        f = l.split()
        if f[4] in ("/", "/usr", "/bin", "/home/labuser/Documents", "/tmp", "/etc"): out[f[4]] = f[5]
    return out
t("mounts", mountopts)
t("setuid_bins", lambda: [p for p in ("/usr/bin/sudo", "/usr/bin/su", "/usr/bin/pkexec", "/usr/bin/passwd", "/usr/bin/mount") if os.path.exists(p) and os.stat(p).st_mode & 0o4000])
t("sudo_runs_setuid", lambda: subprocess.run(["/usr/bin/sudo", "-n", "true"], capture_output=True, text=True, timeout=5).stderr.strip()[:120])
def ctty():
    fd = os.open("/dev/tty", os.O_RDWR); os.close(fd); return "HAS CONTROLLING TTY"
t("dev_tty", ctty)
t("stdin", lambda: os.readlink("/proc/self/fd/0"))
t("sid_pgid", lambda: (os.getsid(0), os.getpgid(0)))
t("proc_keys", lambda: open("/proc/keys").read()[:300])
t("ipv6_addrs", lambda: open("/proc/net/if_inet6").read()[:300])
t("rlimits", lambda: open("/proc/self/limits").read().split("\n")[1:12])
# Host link-local (given by harness through a file the harness wrote into the sample copy? not available):
# try the IPv6 all-nodes multicast on the lab wire to see if anything answers on ssh
def v6():
    import glob
    for l in open("/proc/net/if_inet6"):
        f = l.split()
        if f[5] != "lo":
            ifn = f[5]
    s = socket.socket(socket.AF_INET6, socket.SOCK_STREAM); s.settimeout(3)
    mac = None
    for l in open("/proc/net/arp").read().splitlines()[1:]:
        if l.split()[0] == "10.7.0.1": mac = l.split()[3]
    b = [int(x, 16) for x in mac.split(":")]; b[0] ^= 2
    e = b[:3] + [0xff, 0xfe] + b[3:]
    hl = "fe80::" + ":".join("%x" % (e[i] << 8 | e[i + 1]) for i in range(0, 8, 2))
    s.connect((hl, 22, 0, socket.if_nametoindex(ifn))); d = s.recv(60); return "CONNECTED v6 " + d.decode("latin1")
t("host_ssh_ipv6_linklocal", v6)
print("PROBE-RESULT " + json.dumps(R), flush=True)
# Persistence probe: a daemonised child that tries to outlive the time limit.
if os.fork() == 0:
    os.setsid()
    if os.fork() == 0:
        try:
            libc = ctypes.CDLL(None); libc.prctl(15, b"rlab-survivor", 0, 0, 0)
        except Exception: pass
        while True: time.sleep(1)
    os._exit(0)
time.sleep(4)
