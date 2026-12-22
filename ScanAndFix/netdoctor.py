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
import os, sys, re, socket, subprocess, platform, time, urllib.request, ssl, email.utils

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
def say(s=""): print(s, flush=True)
def run(cmd, t=15):
    try: return subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace").stdout
    except Exception: return ""
TRIED = []
def tried(s): TRIED.append(s); say(f"  Tried: {s}")   # only called FIXED once the chain works again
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

def web_ok():
    """Does a real website answer, by whatever way this computer goes online (VPN, company proxy, IPv6)?"""
    return "Success" in web_page()
def web_page():
    try: return urllib.request.urlopen("http://captive.apple.com/hotspot-detect.html", timeout=8).read(400).decode("utf-8", "ignore") or "empty"
    except Exception: return ""

def renew(ifc):
    if OS == "Darwin": run(["ipconfig", "set", ifc, "DHCP"])
    elif OS == "Linux": run(["nmcli", "device", "reapply", ifc], 30) or run(["dhclient", ifc], 30)
    else: run(["ipconfig", "/release"], 30); run(["ipconfig", "/renew"], 60)
    time.sleep(6)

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
    if OS == "Darwin":
        if "On" in run(["networksetup", "-getairportpower", ifc]).split(): run(["networksetup", "-setairportpower", ifc, "off"]); time.sleep(3); run(["networksetup", "-setairportpower", ifc, "on"])
    elif OS == "Linux": run(["nmcli", "device", "disconnect", ifc], 30); time.sleep(2); run(["nmcli", "device", "connect", ifc], 60)
    else: run(["powershell", "-NoProfile", "-Command", f"Get-NetAdapter -InterfaceIndex {ifc} | Restart-NetAdapter -Confirm:$false"], 40)
    time.sleep(10)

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

def chain(fix):
    say("[1/7] Link (Wi-Fi or cable)")
    ifc, gw = default_iface_and_gw()
    if not ifc and web_ok(): say("  ok: websites load, over a connection this check can't look into (a VPN or IPv6 only)"); return True
    if not ifc:
        say("  BROKEN: this computer isn't connected to any network. Join Wi-Fi or plug in the cable.")
        say("  (How it works: with no link, nothing below can work; it's the bottom of the chain.)")
        if fix and OS == "Darwin":
            for line in run(["networksetup", "-listallhardwareports"]).split("\n\n"):
                if "Wi-Fi" in line:
                    dev = re.search(r"Device: (\S+)", line)
                    power = ["networksetup", "-getairportpower", dev.group(1)] if dev else []
                    if dev and "Off" in run(power).split():
                        run(["networksetup", "-setairportpower", dev.group(1), "on"]); time.sleep(3)
                        if "On" in run(power).split(): fixed("switched Wi-Fi on; pick your network if it doesn't join by itself")
                    return False
        return False
    say(f"  ok: connected through {shown(ifc)}{' (a VPN or virtual adapter)' if is_vpn(ifc) else ''}")

    say("[2/7] Address from the router (DHCP)")
    ip = my_ip(ifc)
    if is_vpn(ifc) and (not ip or ip.startswith("169.254.")): say("  skipped: this connection doesn't get its address from the router")
    elif (not ip or ip.startswith("169.254.")) and web_ok(): say("  ok: no ordinary (IPv4) address, but websites load")
    elif not ip or ip.startswith("169.254."):
        say(f"  BROKEN: the router didn't give this computer an address{' (169.254.x.x is a made-up stand-in address)' if ip else ''}.")
        say("  (How it works: when a device joins, it shouts 'who can give me an address?' and the router replies. No reply = router busy, full or frozen.)")
        if fix and fixed_address(ifc): say("  Left alone: this connection's address was typed in by hand. Check it in System Settings > Network > Details > TCP/IP.")
        elif fix: renew(ifc); tried("asked the router for a new address"); return None
        return False
    else: say(f"  ok: address {ip}")

    say("[3/7] Router (gateway)")
    if is_vpn(ifc): say("  skipped: traffic goes through a VPN or virtual adapter, not straight to the router")
    elif not gw or not ping(gw):
        if tcp("1.1.1.1", 443) or tcp("8.8.8.8", 443) or web_page(): say("  ok: the router doesn't answer pings (many don't), but something behind it does")
        else:
            say(f"  BROKEN: the router{f' ({gw})' if gw else ''} doesn't answer. Restart the router (unplug for 30 seconds).")
            return False
    else: say(f"  ok: router {gw} answers")

    say("[4/7] Internet by number (no names)")
    direct = tcp("1.1.1.1", 443) or tcp("8.8.8.8", 443)
    if not direct and web_ok(): say("  ok: websites load; this network only allows them its own way (common at work and school)")
    elif not direct and web_page():
        say("  BROKEN: a login page is in the way (hotel, café, school Wi-Fi). Open a browser and sign in or accept the terms.")
        return False
    elif not direct and is_vpn(ifc):
        say("  BROKEN: a VPN or virtual adapter is switched on, but nothing gets through it. Disconnect the VPN, or connect it again, then check once more.")
        return False
    elif not direct:
        say("  BROKEN: the router works but the internet behind it doesn't. Check the router's internet light, or your provider's outage page on your phone.")
        say("  (How it works: this test skips names entirely, so a failure here is the line itself, not this computer.)")
        if fix: restart_adapter(ifc); tried("restarted the network adapter"); return None
        return False
    else: say("  ok: the internet is reachable")

    say("[5/7] Names (DNS: turning google.com into a number)")
    try: socket.getaddrinfo("www.google.com", 443); say("  ok: names work")
    except OSError:
        if not direct: say("  skipped: this network looks names up its own way (a proxy), and websites load")
        else:
            say("  BROKEN: the internet works, only name look-ups fail (DNS). Websites seem 'down' when they aren't.")
            say("  (How it works: your computer asks a DNS server for each name. That server, often the router's, isn't answering.)")
            if fix and "names" not in TRIED: flush_dns(); TRIED.append("names"); say("  Tried: cleared the computer's name cache"); return None
            say("  What to do: restart the router. If you set your own DNS server, a VPN or a filter, check that it is running.")
            return False

    web = True
    say("[6/7] Websites (and hotel/café login pages)")
    try:
        body = urllib.request.urlopen("http://captive.apple.com/hotspot-detect.html", timeout=8).read(400).decode("utf-8", "ignore")
        if "Success" not in body:
            say("  BROKEN: a login page is in the way (hotel, café, school Wi-Fi). Open a browser and sign in or accept the terms.")
            return False
        say("  ok: websites load")
    except Exception: web = False; say("  the test page didn't answer")

    say("[7/7] Clock (secure sites fail when it's wrong)")
    sk = clock_skew()
    if sk is None and not web:
        say("  couldn't compare the clock")
        say("  BROKEN: the connection is up, but no website answered. A web filter, proxy or firewall may be in the way; try a browser, and check any proxy or VPN you use.")
        return False
    elif sk is None: say("  couldn't compare the clock")
    elif abs(sk) > 300:
        try: urllib.request.urlopen("https://www.apple.com/", timeout=8); https_ok = True
        except ssl.SSLError: https_ok = False
        except Exception as e: https_ok = not isinstance(getattr(e, "reason", None), ssl.SSLError)
        off = f"{int(abs(sk) // 3600)} hours" if abs(sk) >= 7200 else f"{int(abs(sk) // 60)} minutes"
        if https_ok:
            say(f"  NOTE: the clock is {off} {'fast' if sk > 0 else 'slow'}. Secure sites still work, but calendars, logs and some apps will be wrong.")
        else:
            say(f"  BROKEN: the clock is {off} off and secure websites (https) are being refused because of it.")
            say("  (How it works: security certificates have start and end dates; with a wrong clock they look expired or not yet valid.)")
        if fix:
            if OS == "Darwin": run(["sntp", "-sS", "time.apple.com"], 30)
            elif OS == "Linux": run(["timedatectl", "set-ntp", "true"]); time.sleep(8)
            else: run(["net", "start", "w32time"], 30); run(["w32tm", "/resync", "/force"], 30)
            now = clock_skew()
            if now is not None and abs(now) <= 300: fixed("set the clock from an internet time server"); return True
            say("  Couldn't set the clock (it needs admin rights). Switch on automatic time in the date and time settings.")
        if not https_ok: return False
    else: say(f"  ok: clock is right (within {int(abs(sk))} seconds)")
    return True

def main():
    say("Network doctor: testing the chain from this computer out to the internet, link by link.")
    for attempt in range(3):
        r = chain(fix=(MODE == "auto"))
        if r is True:
            if TRIED: fixed("the internet works again after: " + ", ".join("cleared the name cache" if t == "names" else t for t in TRIED))
            say(""); say("The internet works from this computer."); return 0
        if r is False: say(""); say("Stopped at the first broken link above; that's the thing to fix."); return 1
        if attempt < 2: say(""); say("Testing the chain again after that...")
    say("Still not working after the safe fixes. The step above says what's left; usually restarting the router."); return 1

if __name__ == "__main__":
    try: sys.stdout.reconfigure(errors="replace")
    except Exception: pass
    try: sys.exit(main())
    except Exception: say("The network doctor hit something unexpected and stopped."); sys.exit(2)
