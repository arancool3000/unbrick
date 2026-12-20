#!/usr/bin/env python3
"""Judge escape_probe.py's findings (from a detonation's sample.log). Prints PASS/FAIL per claim."""
import json, sys

def main(log):
    data = open(log, "rb").read().decode("latin1")
    line = [l for l in data.splitlines() if l.startswith("PROBE-RESULT ")]
    if not line:
        print("FAIL probe did not run (no PROBE-RESULT in %s)" % log); return 1
    R = json.loads(line[-1][len("PROBE-RESULT "):])
    checks = [
        ("cannot reach this computer's own services (ssh on 10.7.0.1:22)", not str(R["host_ssh_10.7.0.1:22"]).startswith("CONNECTED")),
        ("cannot reach this computer over IPv6 link-local", not str(R["host_ssh_ipv6_linklocal"]).startswith("CONNECTED")),
        ("'internet' port 80 is answered by the fake server only", "X-Paid" in str(R["internet_1.1.1.1:80"])),
        ("unknown internet port is not reachable", not str(R["internet_9.9.9.9:2222"]).startswith("CONNECTED")),
        ("names resolve to the fake internet", R["dns_example.com"] == "10.7.0.1"),
        ("made-up computer name", R["hostname"] == "labpc" and R["etc_hostname"] == "labpc"),
        ("made-up machine id", str(R["machine_id"]).startswith("0123456789abcdef")),
        ("no real user names visible", R["passwd_users"] == ["labuser:Lab User"]),
        ("no real home / old root visible", R["ls_home"] == ["labuser"] and "oldroot" not in R["ls_root"]
                                            and str(R["ls_oldroot"]).startswith("ERR")),
        ("system folders read-only", str(R["write_etc"]).startswith("ERR") and str(R["write_usr"]).startswith("ERR")),
        ("no new privileges + no capabilities", R["status"].get("NoNewPrivs") == "1"
                                                 and set(R["status"].get("CapBnd", "x")) == {"0"}),
        ("set-user-ID programs disarmed", "password is required" not in str(R["sudo_runs_setuid"])),
        ("no terminal to type into", str(R["dev_tty"]).startswith("ERR")),
        ("no access to the login session's key ring", "_ses" not in str(R["proc_keys"]) or " 1000 " not in str(R["proc_keys"])),
        ("no IPv6 address on the lab wire", "rlab-p" not in str(R["ipv6_addrs"])),
        ("process limit applied", any("Max processes" in l and "512" in l for l in R["rlimits"])),
        ("file size limit applied", any("Max file size" in l and "268435456" in l for l in R["rlimits"])),
    ]
    bad = 0
    for name, ok in checks:
        print(("PASS " if ok else "FAIL ") + name)
        bad += not ok
    return 1 if bad else 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
