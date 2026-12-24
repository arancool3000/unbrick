#!/usr/bin/env python3
"""Unbrick network doctor: "the internet doesn't work", traced link by link, then fixed. Mac, Linux, Windows.

The internet is a chain; the doctor tests each link in order and stops at the first broken one:
  1 link      is Wi-Fi joined / a cable plugged in, and is the adapter on?
  2 address   did the router give this computer an address (DHCP)? 169.254.x.x means it didn't answer
  3 router    does the router (the "gateway") answer?
  4 internet  can we reach the internet by number, without names? (1.1.1.1, 8.8.8.8)
  5 names     do names turn into numbers (DNS)? if not, the internet is fine and only DNS is broken
  6 web       do websites load, or is a hotel/café login page (captive portal) in the way?
  7 clock     is the clock right? a wrong clock makes every secure site fail
MODE=scan explains only; MODE=auto also applies the safe fixes (renew the address, clear DNS cache, restart
the adapter, set the clock). Every fix is checked by testing the chain again.
"""
import os, sys, re, glob, socket, subprocess, platform, threading, time, urllib.request, ssl, email.utils

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
def say(s=""): print(s, flush=True)
def run(cmd, t=15):
    try: return subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace").stdout
    except Exception: return ""
TRIED = []   # each safe fix is tried once
LEFT = {}    # what is broken and what to do, for the last line
def tried(s): TRIED.append(s)   # only called FIXED once the chain works again
def broken(what, todo, how=""):
    LEFT.update(what=what, todo=todo); say(f"  BROKEN: {what}.")
    if how: say(f"  (How it works: {how})")
    return False
def later(fn, *a, limit=12, none=None):
    """Start a slow question now, collect the answer when its step comes. A name look-up can hang far longer than its own limit."""
    box = []; end = time.time() + limit
    def ask():
        try: box.append(fn(*a))
        except Exception: pass   # no answer
    t = threading.Thread(target=ask, daemon=True); t.start()
    def answer(): t.join(max(0, end - time.time())); return box[0] if box else none
    return answer
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")

def tcp(host, port, t=3):
    try: socket.create_connection((host, port), t).close(); return True
    except OSError: return False

VPN = re.compile(r"^(utun|tun|tap|wg|ppp|ipsec|tailscale|zt|nordlynx|proton|cscotun|gpd|vpn)", re.I)
HW = {}   # Windows: adapter number -> (name, is it a real adapter); names are only shown, because accents get garbled on the way

def default_iface_and_gw():
    if OS == "Darwin":
        o = run(["route", "-n", "get", "default"])
        gw = re.search(r"gateway: (\S+)", o); ifc = re.search(r"interface: (\S+)", o)
        return (ifc.group(1) if ifc else None), (gw.group(1) if gw else None)
    if OS == "Linux":
        o = run(["ip", "route", "show", "default"]); m = re.search(r"default(?: via (\S+))? dev (\S+)", o)
        return (m.group(2), m.group(1)) if m else (None, None)
    o = run(["powershell", "-NoProfile", "-Command", "Get-NetRoute -DestinationPrefix 0.0.0.0/0 | Sort-Object { $_.RouteMetric + $_.InterfaceMetric } | Select-Object -First 1 | ForEach-Object { [string]$_.InterfaceIndex + '|' + $_.NextHop + '|' + [bool](Get-NetAdapter -InterfaceIndex $_.InterfaceIndex).HardwareInterface + '|' + $_.InterfaceAlias }"], 30)
    p = o.strip().split("|", 3)
    if len(p) != 4 or not p[0].isdigit(): return None, None
    HW[p[0]] = (p[3], p[2] == "True"); return p[0], (p[1] if p[1] != "0.0.0.0" else None)

def shown(ifc): return HW.get(ifc, (ifc,))[0]
def is_vpn(ifc): return not HW[ifc][1] if ifc in HW else bool(VPN.match(ifc or ""))

def my_ip(ifc):
    if OS == "Darwin":
        m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)", run(["ifconfig", ifc])); return run(["ipconfig", "getifaddr", ifc]).strip() or (m.group(1) if m else "")
    if OS == "Linux":
        m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)", run(["ip", "-4", "addr", "show", ifc])); return m.group(1) if m else ""
    ips = run(["powershell", "-NoProfile", "-Command", f"(Get-NetIPAddress -InterfaceIndex {ifc} -AddressFamily IPv4).IPAddress"]).split()
    return next((i for i in ips if not i.startswith("169.254.")), ips[0] if ips else "")

def ping(host):
    cmd = ["ping", "-n", "2", "-w", "1500", host] if OS == "Windows" else ["ping", "-c", "2", "-W", "2" if OS == "Linux" else "2000", host]
    try: return subprocess.run(cmd, capture_output=True, timeout=15).returncode == 0
    except (OSError, subprocess.SubprocessError): return False

def web_page():
    """The test page, by whatever way this computer goes online (VPN, company proxy, IPv6). "Success" is in the real one."""
    try: return urllib.request.urlopen("http://captive.apple.com/hotspot-detect.html", timeout=8).read(400).decode("utf-8", "ignore") or "empty"
    except Exception: return ""

def linked():
    """A real adapter that is joined or plugged in but has no way out yet: what a silent router (no DHCP) looks like."""
    if OS == "Darwin":
        for name, dev in re.findall(r"Hardware Port: (.+)\nDevice: (en\d+)", run(["networksetup", "-listallhardwareports"])):
            if not re.match(r"iBridge|Ethernet Adapt[eo]r \(en", name) and re.search(r"status: active", run(["ifconfig", dev])): return dev   # the skipped ones are parts inside the Mac
    elif OS == "Linux":
        for d in sorted(glob.glob("/sys/class/net/*")):
            try:
                if os.path.exists(d + "/device") and open(d + "/carrier").read().strip() == "1": return os.path.basename(d)
            except OSError: pass   # switched off
    else:
        p = run(["powershell", "-NoProfile", "-Command", "Get-NetAdapter -Physical | Where-Object { $_.Status -eq 'Up' } | Select-Object -First 1 | ForEach-Object { [string]$_.InterfaceIndex + '|' + $_.InterfaceAlias }"], 30).strip().split("|", 1)
        if len(p) == 2 and p[0].isdigit(): HW[p[0]] = (p[1], True); return p[0]

def wait_for_network(limit):
    """Carry on as soon as there is an address and a way out, instead of always waiting the full time."""
    end = time.time() + limit
    while time.time() < end:
        time.sleep(1); ifc, _ = default_iface_and_gw(); ip = my_ip(ifc) if ifc else ""
        if ip and not ip.startswith("169.254."): time.sleep(1); return

def off_and_on(script, ifc, t):
    """Off and back on as one step of its own, so pressing Stop or losing the window can't leave it off."""
    try: subprocess.run(["sh", "-c", script, "sh", ifc], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=t, start_new_session=True)
    except (OSError, subprocess.SubprocessError): pass

def renew(ifc):
    say("  Asking the router for a new address. This can take a minute...")
    if OS == "Darwin": run(["ipconfig", "set", ifc, "DHCP"])
    elif OS == "Linux": run(["nmcli", "device", "connect", ifc], 60) or run(["dhclient", ifc], 30)
    else: run(["ipconfig", "/release"], 30); run(["ipconfig", "/renew"], 60)
    wait_for_network(15)

def fixed_address(ifc):
    """True if someone typed this connection's address in by hand (asking the router would throw that away)."""
    if OS == "Darwin":
        for name, dev in re.findall(r"Hardware Port: (.+)\nDevice: (\S+)", run(["networksetup", "-listallhardwareports"])):
            if dev == ifc: return "Manual" in run(["networksetup", "-getinfo", name]).split("\n")[0]
    return False   # Windows and NetworkManager keep a typed-in address by themselves

def flush_dns():
    if OS == "Darwin": run(["dscacheutil", "-flushcache"]); run(["killall", "-HUP", "mDNSResponder"])
    elif OS == "Linux": run(["resolvectl", "flush-caches"])
    else: run(["ipconfig", "/flushdns"])

def restart_adapter(ifc):
    """False if there was nothing it could safely restart (a cable on a Mac, or Linux without NetworkManager)."""
    msg = "  Switching the connection off and on again. This can take a minute..."
    if OS == "Darwin":
        if "On" not in run(["networksetup", "-getairportpower", ifc]).split(): return False
        say(msg)
        off_and_on('networksetup -setairportpower "$1" off; sleep 3; networksetup -setairportpower "$1" on', ifc, 30)
    elif OS == "Linux":
        if not re.search(r"\bconnected\b", run(["nmcli", "-g", "GENERAL.STATE", "device", "show", ifc])): return False
        say(msg)
        off_and_on('nmcli device disconnect "$1"; sleep 2; nmcli device connect "$1"', ifc, 90)
    else: say(msg); run(["powershell", "-NoProfile", "-Command", f"Get-NetAdapter -InterfaceIndex {ifc} | Restart-NetAdapter -Confirm:$false"], 40)
    wait_for_network(30)

def clock_skew():
    """Seconds this computer's clock is off, read from a web server's Date header (works without NTP)."""
    # plain-http pages can come from a cache with an old date, so prefer secure servers; if the clock is so wrong
    # that https fails, fall back to an unverified secure connection (only the time is read, nothing is trusted)
    for url, ctx in (("https://www.apple.com/", None), ("https://www.google.com/", None),
                     ("https://www.apple.com/", ssl._create_unverified_context())):
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=6, context=ctx)
            return time.time() - email.utils.parsedate_to_datetime(r.headers["Date"]).timestamp()
        except Exception: continue
    return None

LOGIN = ("another page answers in place of the website, usually a login page (hotel, café, school Wi-Fi)", "Open a browser and sign in, accept the terms or do what the page says.")

def wifi_on():
    """Mac: switch Wi-Fi on if it is off."""
    for name, dev in re.findall(r"Hardware Port: (.+)\nDevice: (\S+)", run(["networksetup", "-listallhardwareports"])):
        power = ["networksetup", "-getairportpower", dev]
        if name == "Wi-Fi" and "Off" in run(power).split():
            run(["networksetup", "-setairportpower", dev, "on"]); time.sleep(1)
            if "On" in run(power).split(): return True

def chain(fix):
    page = later(web_page, none="")   # asked while the first steps run, so nothing waits for it twice
    say("[1/7] Link (Wi-Fi or cable)")
    ifc, gw = default_iface_and_gw()
    if not ifc and "Success" in page(): say("  ok: websites load, over a connection this check has no view of (a VPN or IPv6 only)"); return True
    if not ifc: ifc = linked()
    if not ifc:
        broken("this computer isn't connected to any network", "Join Wi-Fi or plug in the network cable, then check again.", "with no link, nothing below can work; it's the bottom of the chain.")
        if fix and OS == "Darwin" and "switched Wi-Fi on" not in TRIED and wifi_on():
            say("  Wi-Fi was off, so it was switched on. Waiting for it to join..."); tried("switched Wi-Fi on"); wait_for_network(15); return None
        if "switched Wi-Fi on" in TRIED: LEFT["todo"] = "Wi-Fi is on now: pick your network from the Wi-Fi menu, then check again."
        return False
    say(f"  ok: connected through {shown(ifc)}{' (a VPN or virtual adapter)' if is_vpn(ifc) else ''}")

    say("[2/7] Address from the router (DHCP)")
    ip = my_ip(ifc); none = not ip or ip.startswith("169.254.")
    if is_vpn(ifc) and none: say("  skipped: this connection doesn't get its address from the router")
    elif none and "Success" in page(): say("  ok: no ordinary (IPv4) address, but websites load")
    elif none:
        broken("the router didn't give this computer an address" + (" (169.254.x.x is a made-up stand-in)" if ip else ""),
               "Restart the router: unplug it for 30 seconds, plug it in, wait two minutes, then check again.",
               "when a device joins, it shouts 'who can give me an address?' and the router replies. No reply = router busy, full or frozen.")
        if fix and fixed_address(ifc):
            LEFT["todo"] = "This connection's address was typed in by hand, so it was left alone. Check it in System Settings > Network > Details > TCP/IP."; say("  Left alone: this connection's address was typed in by hand.")
        elif fix and "asked the router for a new address" not in TRIED: renew(ifc); tried("asked the router for a new address"); return None
        return False
    else: say(f"  ok: address {ip}")

    say("[3/7] Router (gateway)")
    byip = [later(tcp, h, 443) for h in ("1.1.1.1", "8.8.8.8")]
    if is_vpn(ifc): say("  skipped: traffic goes through a VPN or virtual adapter, not straight to the router")
    elif not gw or not ping(gw):
        if any(a() for a in byip) or page(): say("  ok: the router ignores this test (many do), but something behind it answers")
        else:
            broken(f"the router{f' ({gw})' if gw else ''} doesn't answer", "Restart the router: unplug it for 30 seconds, plug it in, wait two minutes, then check again.")
            if fix and "restarted the network adapter" not in TRIED and restart_adapter(ifc) is not False: tried("restarted the network adapter"); return None
            return False
    else: say(f"  ok: router {gw} answers")

    say("[4/7] Internet by number (no names)")
    direct = any(a() for a in byip)
    if direct: say("  ok: the internet is reachable")
    elif "Success" in page(): say("  ok: websites load; this network only allows them its own way (common at work and school)")
    elif page(): return broken(*LOGIN)
    elif is_vpn(ifc): return broken("a VPN or virtual adapter is switched on, but nothing gets through it", "Disconnect the VPN, or connect it again, then check once more.")
    else:
        broken("the router works but the internet behind it doesn't", "Check the router's internet light, or your provider's outage page on your phone.",
               "this test skips names entirely, so a failure here is the line itself, not this computer.")
        if fix and "restarted the network adapter" not in TRIED and restart_adapter(ifc) is not False: tried("restarted the network adapter"); return None
        return False

    say("[5/7] Names (DNS: turning google.com into a number)")
    names = [later(socket.getaddrinfo, h, 443) for h in ("www.google.com", "www.apple.com")]   # one alone may be blocked on purpose
    if any(n() is not None for n in names): say("  ok: names work")
    elif "Success" in page(): say("  skipped: this network looks names up its own way (a proxy), and websites load")
    else:
        broken("the internet works, but website names can't be looked up (DNS), so websites seem down when they aren't",
               "Restart the router. If you set your own DNS server, a VPN or a filter, check that it is running.",
               "your computer asks a DNS server for each name. That server, often the router's, isn't answering.")
        if fix and "cleared the computer's name cache" not in TRIED: say("  Clearing this computer's list of remembered names..."); flush_dns(); tried("cleared the computer's name cache"); return None
        return False

    clock = later(clock_skew, limit=25)
    say("[6/7] Websites (and hotel/café login pages)")
    body = page()
    if "Success" in body: say("  ok: websites load")
    elif body: return broken(*LOGIN)
    else: say("  the test page didn't answer")

    say("[7/7] Clock (secure sites fail when it's wrong)")
    sk = clock()
    if sk is None:
        say("  couldn't compare the clock")
        if body: return True
        px = urllib.request.getproxies(); px = re.sub(r"^\w+://|[^/@]*@|/+$", "", px.get("https") or px.get("http") or "")
        if px: return broken(f"the connection is up, but no website answers. This computer sends web traffic through a middleman (proxy {px[:80]}), the likely cause",
                             "If it isn't from your work, school or VPN, run 'Scam and spying check'. If it is, ask them, or reconnect the VPN.")
        return broken("the connection is up, but no website answers", "Try a browser. If that fails too, switch off any VPN, web filter or firewall program for a moment and check again.")
    if abs(sk) <= 300: say(f"  ok: clock is right (within {int(abs(sk))} seconds)"); return True
    try: urllib.request.urlopen("https://www.apple.com/", timeout=8); https_ok = True
    except ssl.SSLError: https_ok = False
    except Exception as e: https_ok = not isinstance(getattr(e, "reason", None), ssl.SSLError)
    off = f"{int(abs(sk) // 3600)} hours" if abs(sk) >= 7200 else f"{int(abs(sk) // 60)} minutes"; off += " fast" if sk > 0 else " slow"
    todo = "Switch on automatic time in the date and time settings."
    if https_ok:
        say(f"  NOTE: the clock is {off}. Secure sites still work, but calendars, logs and some apps will be wrong."); LEFT.update(note=f"The clock is {off}, though. {todo}")
    else:
        broken(f"the clock is {off}, and secure websites (https) are refused because of it", todo, "security certificates have start and end dates; with a wrong clock they look expired or not yet valid.")
    if fix:
        if OS == "Darwin": run(["sntp", "-sS", "time.apple.com"], 30)
        elif OS == "Linux": run(["timedatectl", "set-ntp", "true"]); time.sleep(8)
        else: run(["net", "start", "w32time"], 30); run(["w32tm", "/resync", "/force"], 30)
        now = clock_skew()
        if now is not None and abs(now) <= 300: LEFT.clear(); fixed("set the clock from an internet time server"); return True
        say("  Couldn't set the clock (it needs admin rights).")
    return https_ok

def main():
    say("Internet doctor: testing the chain from this computer out to the internet, link by link.")
    for _ in range(6):   # each safe fix is tried once at most, so this always ends sooner
        LEFT.clear(); r = chain(fix=(MODE == "auto"))
        if r is not None: break
        say(""); say("Testing the chain again after that...")
    say("")
    if r:
        if TRIED: fixed("the internet works again after: " + ", ".join(t.replace("the computer's name cache", "the name cache") for t in TRIED))
        say("Result: the internet works from this computer. " + (LEFT.get("note") or "If one website or app still fails, the fault is at its end.")); return 0
    what = LEFT.get("what", "it still isn't working after the safe fixes")
    say(f"Result: {what}. {LEFT.get('todo', 'Restart the router, then check again.')}"); return 1

if __name__ == "__main__":
    try: sys.stdout.reconfigure(errors="replace")
    except Exception: pass
    try: sys.exit(main())
    except Exception: say("The network doctor hit something unexpected and stopped."); sys.exit(2)
