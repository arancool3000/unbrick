#!/usr/bin/env python3
"""Tests for ScanAndFix/redact.py and ScanAndFix/ai-safe-report.sh.

    python3 -m unittest discover -s tests -p 'test_redact.py'      (from the repo root)

All names, addresses and keys below are invented for the tests.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SCAN = os.path.join(REPO, "ScanAndFix")
sys.path.insert(0, SCAN)

import redact as R  # noqa: E402


def clean(text, extra=None):
    """Redact without looking at the test machine, so results don't depend on who runs them."""
    return R.redact(text, extra_terms=extra, system=False, stick=None)


MAC_REPORT = """=== Scan & Fix: Jane\u2019s MacBook Pro, Sat Dec 20 14:05:01 GMT 2026 ===

[1/6] Disk health
  SMART Status:              Verified
  Device / Media Name:       APPLE SSD AP0512Q
  Volume Free Space:         41.2 GB (41205325824 Bytes) (8.2% of 499.9 GB) (8.2%)

[2/6] File system check (read-only)
Started file system verification on disk3s1 (Macintosh HD - Data)
  OK

[3/6] Apps that crashed recently
  Safari-2026-12-19-101544.ips
  PhotoBooth-2026-12-18-091200.ips

[4/6] Things that start automatically
  com.google.keystone.agent.plist
  com.shadyupdater.helper.plist

[5/6] Free space and clean-up
  /dev/disk3s1s1   460Gi   410Gi    41Gi    91%    /
  app caches: 6.1G
  Clear app caches (safe; apps rebuild them)? -> yes (automatic)

[extra] Battery, network, hardware test
  battery: 79% of its original capacity, 1043 charge cycles, condition: Service Recommended
  WARNING: the battery is worn.
  internet OK
  Current Wi-Fi Network: DoeFamily-5G
  en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
	ether 3c:22:fb:9a:41:7e
	inet6 fe80::1c2a:5bff:fe3d:9f21%en0 prefixlen 64 secured scopeid 0xe
	inet 192.168.1.37 netmask 0xffffff00 broadcast 192.168.1.255
	inet6 2a02:c7c:1234:5600:14b3:8a2f:9c1e:77d0 prefixlen 64 autoconf secured
  router: 192.168.1.1   DNS: 1.1.1.1
  public address: 81.2.69.160
  Hardware Overview:
      Model Name: MacBook Pro
      Serial Number (system): C02ZK1ABMD6T
      Hardware UUID: 8F1D2C3B-4A5E-6F70-8192-A3B4C5D6E7F8
      Provisioning UDID: 00008103-001A2B3C4D5E6F7A
  Wi-Fi:
      Current Network Information:
        DoeFamily-5G:
          PHY Mode: 802.11ax
          Channel: 149 (5GHz, 80MHz)
      Other Local Wi-Fi Networks:
        NEIGHBOUR_7:
          PHY Mode: 802.11n
        Smiths Hotspot:
          PHY Mode: 802.11ac
      Interfaces:
        en0:
          Status: Connected

[6/6] Virus scan (ClamAV)
  FOUND: Osx.Trojan.Generic-123 in /Users/jdoe/Downloads/Invoice_Jane_Doe_2026.pdf.app/Contents/MacOS/run
    analysis: Mach-O 64-bit executable arm64
    size 51234 bytes, SHA256 9f2c1e7a8b3d4c5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f708192a3b4c5d6
    look it up: https://www.virustotal.com/gui/file/9f2c1e7a8b3d4c5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f708192a3b4c5d6
    locked in quarantine: /Volumes/UNBRICK/Quarantine/Janes-MacBook-Pro-2026-12-20_1405/9f2c1e7a8b3d4c5e.zip
  FOUND: Osx.Adware.Pirrit in /Users/jdoe/Library/Application Support/MyProjectSecret/helper.dylib
  scan error: /Users/jdoe/Documents/Taxes/Jane Doe Tax Return 2025.pdf: Permission denied
  scan error: /Users/jdoe/Pictures/Family/IMG_2041.HEIC: Permission denied
  logged in as jdoe on Janes-MacBook-Pro.local; contact jane.doe@example.com
  jdoe@Janes-MacBook-Pro:~ $ ls ~/Desktop/Passport scan.jpg
  Vault copy: /Volumes/UNBRICK/Vault/Janes-MacBook-Pro/originals/Contract Smith.docx
"""

WINDOWS_REPORT = """=== Scan & Fix: DESKTOP-7QK2M9L, 20/12/2026 14:05:01 ===

[1/7] Disk health
  Samsung SSD 970 EVO Plus 1TB: Healthy (OK)

Host Name:                 DESKTOP-7QK2M9L
OS Name:                   Microsoft Windows 11 Home
OS Version:                10.0.22631 N/A Build 22631
Registered Owner:          Robert Kowalski
Registered Organization:   Kowalski Plumbing Ltd
Product ID:                00342-41513-71123-AAOEM
System Boot Time:          20/12/2026, 09:12:44
Logon Server:              \\\\DESKTOP-7QK2M9L

SerialNumber
5CG1234XYZ

Windows IP Configuration
   Physical Address. . . . . . . . . : 9C-B6-D0-12-34-AB
   IPv4 Address. . . . . . . . . . . : 10.0.0.23(Preferred)
   Default Gateway . . . . . . . . . : 10.0.0.1
   DNS Servers . . . . . . . . . . . : 8.8.8.8

Interface name : Wi-Fi
    Name                   : Wi-Fi
    State                  : connected
    SSID                   : Kowalski_Home
    BSSID                  : a4:91:b1:22:33:44
    Network type           : Infrastructure
    Authentication         : WPA2-Personal
    Profile                : Kowalski_Home

    Key Content            : correct horse battery staple
    Security key           : Present

[4/7] Startup programs
  OneDrive  "C:\\Users\\Robert Kowalski\\AppData\\Local\\Microsoft\\OneDrive\\OneDrive.exe" /background
  Updater   C:\\Users\\Robert Kowalski\\AppData\\Roaming\\SuperCleanerPro\\svc_update.exe
  FOUND: Trojan:Win32/Wacatac.B!ml in C:\\Users\\Robert Kowalski\\Downloads\\payslip_march.pdf.exe
  Recent: C:\\Users\\Robert Kowalski\\Documents\\Wedding Guests.xlsx
  Backup on E:\\Vault\\DESKTOP-7QK2M9L\\originals.7z
  env: OPENAI_API_KEY=sk-proj-4fJ9kQ2xLm7RtY8vWz3Ab6Cd1Ef5Gh0Ij
"""

LINUX_REPORT = """=== Scan & Fix: mintbox, Sat 20 Dec 14:05:01 GMT 2026 ===
Linux mintbox 6.8.0-49-generic #49-Ubuntu SMP x86_64 GNU/Linux
 Static hostname: mintbox
       Icon name: computer-laptop
      Machine ID: 3f6c0a8e1b2d4c5f9a7e6d5c4b3a2910
         Boot ID: 0d1e2f3a4b5c6d7e8f90a1b2c3d4e5f6

[3/7] Failed services and errors
Dec 20 13:58:12 mintbox systemd[1]: Failed to start cups.service - CUPS Scheduler.
Dec 20 13:58:40 mintbox kernel: EXT4-fs error (device sda2): ext4_find_entry:1455: inode #131074: comm nautilus
2026-12-20T13:59:01+0000 mintbox NetworkManager[812]: <info> device (wlp2s0): Activation: successful, connected to 'TALKTALK-8E2F10'

[network]
$ nmcli dev status
DEVICE   TYPE      STATE      CONNECTION
wlp2s0   wifi      connected  TALKTALK-8E2F10
lo       loopback  unmanaged  --
$ nmcli -t -f NAME,TYPE con show
TALKTALK-8E2F10:802-11-wireless
Grandmas Wifi:802-11-wireless
Wired connection 1:802-3-ethernet
$ nmcli dev wifi
IN-USE  BSSID              SSID             MODE   CHAN  RATE        SIGNAL  BARS  SECURITY
*       F4:3E:61:AA:BB:CC  TALKTALK-8E2F10  Infra  6     130 Mbit/s  72      ***   WPA2
        12:34:56:78:9A:BC  BTWi-fi          Infra  1     54 Mbit/s   40      **    --
$ ip addr
2: wlp2s0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500
    link/ether 28:c6:3f:01:02:03 brd ff:ff:ff:ff:ff:ff
    inet 192.168.0.14/24 brd 192.168.0.255 scope global dynamic
    inet6 fe80::2ac6:3fff:fe01:203/64 scope link
$ sudo dmidecode -t system
System Information
	Manufacturer: LENOVO
	Product Name: 20KH002JUK
	Serial Number: PF1ABCDE
	UUID: 4c4c4544-0042-3510-8051-b4c04f4d4e32
$ lsblk
sda2  /  UUID="1b2c3d4e-aaaa-bbbb-cccc-1234567890ab"
[packages]
  dpkg: /home/mike/.local/share/applications/brother-printer.desktop modified
  open file: /home/mike/Documents/CV - Michael O'Brien.odt
  /media/mike/MIKE'S USB/backup.tar
mike@mintbox:~$ cat ~/.config/autostart/evil.desktop
  aws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY
  AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE
  ghp_A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8
  Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U
  git remote: https://mike:hunter2pass@github.example.org/mike/dotfiles.git
  random: Zq3Xv9Lm2Pw8Rt5Ny7Kb4Hc6Jd1Fg0Ss
-----BEGIN OPENSSH PRIVATE KEY-----
b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAABAAAAMwAAAAtzc2gtZW
-----END OPENSSH PRIVATE KEY-----
"""

PHONE_REPORT = """[phones]
  DeviceName: Jane's iPhone
  ProductType: iPhone14,5
  ProductVersion: 18.2
  SerialNumber: F2LXK0ABCD12
  UniqueDeviceID: 00008110-000A1B2C3D4E801E
  PhoneNumber: +44 7700 900123
  WiFiAddress: 6c:4a:85:11:22:33
"""


class MacReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = clean(MAC_REPORT)

    def test_people_and_computer_gone(self):
        for s in ("jdoe", "Jane", "Janes-MacBook-Pro", "jane.doe@example.com", "Doe"):
            self.assertNotIn(s, self.out, s)
        self.assertIn("[COMPUTER]", self.out)
        self.assertIn("[USER]", self.out)
        self.assertIn("[EMAIL]", self.out)

    def test_wifi_gone(self):
        for s in ("DoeFamily-5G", "NEIGHBOUR_7", "Smiths Hotspot"):
            self.assertNotIn(s, self.out, s)
        self.assertIn("Current Wi-Fi Network: [WIFI]", self.out)
        self.assertIn("PHY Mode: 802.11ax", self.out)       # the useful part stays

    def test_addresses_gone_useful_ones_kept(self):
        for s in ("3c:22:fb:9a:41:7e", "192.168.1.37", "192.168.1.1", "81.2.69.160",
                  "fe80::1c2a:5bff:fe3d:9f21", "2a02:c7c:1234:5600"):
            self.assertNotIn(s, self.out, s)
        self.assertIn("DNS: 1.1.1.1", self.out)
        self.assertIn("[local-IP]", self.out)
        self.assertIn("public address: [IP]", self.out)

    def test_serials_gone(self):
        for s in ("C02ZK1ABMD6T", "8F1D2C3B-4A5E", "00008103-001A2B3C4D5E6F7A"):
            self.assertNotIn(s, self.out, s)
        self.assertIn("Serial Number (system): [SERIAL]", self.out)

    def test_paths(self):
        self.assertNotIn("Invoice_Jane_Doe_2026", self.out)
        self.assertNotIn("MyProjectSecret", self.out)
        self.assertNotIn("Tax Return", self.out)
        self.assertNotIn("Taxes", self.out)
        self.assertNotIn("Passport", self.out)
        self.assertIn("/Users/[USER]/Library/Application Support/.../helper.dylib", self.out)
        self.assertIn("/Users/[USER]/Documents/.../[file].pdf: Permission denied", self.out)
        self.assertIn("/Users/[USER]/Pictures/.../[file].HEIC: Permission denied", self.out)
        self.assertIn("~/Desktop/[file].jpg", self.out)

    def test_vault(self):
        self.assertNotIn("Contract Smith", self.out)
        self.assertIn("/Volumes/UNBRICK/Vault/[PRIVATE]", self.out)

    def test_diagnostics_kept(self):
        for s in ("Safari-2026-12-19-101544.ips", "com.shadyupdater.helper.plist",
                  "Osx.Trojan.Generic-123", "Service Recommended", "1043 charge cycles",
                  "APPLE SSD AP0512Q", "MacBook Pro"):
            self.assertIn(s, self.out, s)

    def test_malware_hash_kept(self):
        h = "9f2c1e7a8b3d4c5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f708192a3b4c5d6"
        self.assertEqual(self.out.count(h), 2)


class WindowsReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = clean(WINDOWS_REPORT)

    def test_names(self):
        for s in ("DESKTOP-7QK2M9L", "Robert", "Kowalski", "00342-41513-71123-AAOEM", "5CG1234XYZ"):
            self.assertNotIn(s, self.out, s)
        self.assertIn("Host Name:                 [COMPUTER]", self.out)
        self.assertIn("Logon Server:              \\\\[COMPUTER]", self.out)

    def test_wifi_and_password(self):
        for s in ("Kowalski_Home", "horse", "staple", "a4:91:b1:22:33:44", "9C-B6-D0-12-34-AB"):
            self.assertNotIn(s, self.out, s)
        self.assertIn("Key Content            : [SECRET]", self.out)
        self.assertIn("Security key           : Present", self.out)
        self.assertIn("Authentication         : WPA2-Personal", self.out)

    def test_windows_paths(self):
        self.assertIn("C:\\Users\\[USER]\\AppData\\Local\\Microsoft\\OneDrive\\OneDrive.exe", self.out)
        self.assertIn("C:\\Users\\[USER]\\AppData\\Roaming\\...\\svc_update.exe", self.out)
        self.assertIn("C:\\Users\\[USER]\\Downloads\\payslip_march.pdf.exe", self.out)
        self.assertIn("C:\\Users\\[USER]\\Documents\\[file].xlsx", self.out)
        self.assertNotIn("SuperCleanerPro", self.out)
        self.assertIn("E:\\Vault\\[PRIVATE]", self.out)

    def test_keys_and_ips(self):
        self.assertNotIn("sk-proj-", self.out)
        self.assertIn("OPENAI_API_KEY=[SECRET]", self.out)
        self.assertNotIn("10.0.0.23", self.out)
        self.assertIn("8.8.8.8", self.out)
        self.assertIn("10.0.22631", self.out)        # Windows version is not an address

    def test_crlf_preserved(self):
        out = clean(WINDOWS_REPORT.replace("\n", "\r\n"))
        self.assertIn("\r\n", out)
        self.assertNotIn("Kowalski", out)
        self.assertEqual(out.replace("\r\n", "\n"), self.out)


class LinuxReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = clean(LINUX_REPORT)

    def test_host_and_user(self):
        for s in ("mintbox", "mike", "Michael", "O'Brien", "MIKE'S USB"):
            self.assertNotIn(s, self.out, s)
        self.assertIn("[COMPUTER] systemd[1]: Failed to start cups.service", self.out)
        self.assertIn("[USER]@[COMPUTER]:~$", self.out)

    def test_wifi(self):
        for s in ("TALKTALK-8E2F10", "Grandmas Wifi", "BTWi-fi"):
            self.assertNotIn(s, self.out, s)
        self.assertIn("Wired connection 1:802-3-ethernet", self.out)

    def test_addresses_and_ids(self):
        for s in ("F4:3E:61:AA:BB:CC", "28:c6:3f:01:02:03", "192.168.0.14", "fe80::2ac6",
                  "3f6c0a8e1b2d4c5f9a7e6d5c4b3a2910", "PF1ABCDE", "4c4c4544-0042"):
            self.assertNotIn(s, self.out, s)
        self.assertIn("brd ff:ff:ff:ff:ff:ff", self.out)
        self.assertIn('UUID="1b2c3d4e-aaaa-bbbb-cccc-1234567890ab"', self.out)   # disk UUIDs are needed for boot repair

    def test_secrets(self):
        for s in ("wJalrXUtnFEMI", "AKIAIOSFODNN7EXAMPLE", "ghp_A1b2", "eyJhbGci", "hunter2pass",
                  "Zq3Xv9Lm2Pw8Rt5Ny7Kb4Hc6Jd1Fg0Ss", "b3BlbnNzaC1rZXktdjEAAAAABG5vbmUA"):
            self.assertNotIn(s, self.out, s)
        self.assertIn("Authorization: Bearer [SECRET]", self.out)

    def test_paths(self):
        self.assertIn("/home/[USER]/.local/share/applications/brother-printer.desktop modified", self.out)
        self.assertIn("/home/[USER]/Documents/[file].odt", self.out)
        self.assertIn("~/.config/autostart/evil.desktop", self.out)

    def test_kept(self):
        for s in ("EXT4-fs error (device sda2)", "6.8.0-49-generic", "cups.service", "LENOVO"):
            self.assertIn(s, self.out, s)


class Pieces(unittest.TestCase):
    def test_phone(self):
        out = clean(PHONE_REPORT)
        for s in ("Jane", "F2LXK0ABCD12", "00008110-000A1B2C3D4E801E", "7700 900123", "6c:4a:85:11:22:33"):
            self.assertNotIn(s, out, s)
        self.assertIn("ProductType: iPhone14,5", out)

    def test_extra_terms(self):
        out = clean("Customer: Acme Widgets at 12 Baker Street\nacme widgets again", ["Acme Widgets", "Baker Street"])
        self.assertNotIn("Acme", out)
        self.assertNotIn("acme", out)
        self.assertNotIn("Baker", out)
        self.assertIn("[PRIVATE]", out)

    def test_extra_terms_string(self):
        self.assertNotIn("Zebedee", clean("hello Zebedee", "Zebedee"))

    def test_same_value_same_placeholder(self):
        out = clean("gw 192.168.1.1, me 192.168.1.50, gw again 192.168.1.1")
        self.assertEqual(out, "gw [local-IP], me [local-IP-2], gw again [local-IP]")

    def test_generic_names_kept(self):
        out = clean("/home/pi/.bashrc and /Users/Shared/x.log, root@raspberrypi:~#")
        self.assertIn("/home/pi/.bashrc", out)
        self.assertIn("/Users/Shared/x.log", out)
        self.assertIn("raspberrypi", out)

    def test_versions_and_times_kept(self):
        txt = "version 1.2.3.4 at 14:05:01 build 10.0.19045.3803 ::1 127.0.0.1"
        self.assertEqual(clean(txt), txt)

    def test_email_like_assets_kept(self):
        txt = "icon@2x.png git@github.com:org/repo.git"
        self.assertEqual(clean(txt), txt)

    def test_idempotent(self):
        for rep in (MAC_REPORT, WINDOWS_REPORT, LINUX_REPORT):
            once = clean(rep)
            self.assertEqual(clean(once), once)

    def test_placeholders_not_redacted_by_terms(self):
        out = clean("user: file\n/home/file/x.log", ["USER", "file"])
        self.assertIn("[USER]", out)

    def test_glued_names(self):
        out = clean("Host Name: KOWALSKI-PC\nbackup-kowalski-pc-old.zip")
        self.assertNotIn("kowalski", out.lower())

    def test_quarantine_report_without_personal_data_unchanged(self):
        txt = "  analysis: PE32 executable\n  size 1234 bytes, SHA256 " + "ab" * 32 + "\n  nothing found\n"
        self.assertEqual(clean(txt), txt)

    def test_names_with_spaces(self):
        self.assertEqual(clean("/Users/bob/Downloads/40-50 AR - Main Roof Works"),
                         "/Users/[USER]/Downloads/[file]")
        self.assertEqual(clean("/Users/bob is the home folder"), "/Users/[USER] is the home folder")
        self.assertEqual(clean("Clearing /Users/bob/Library/Caches now"),
                         "Clearing /Users/[USER]/Library/Caches now")
        self.assertEqual(clean("/Users/bob/Documents/a b.pdf  12K  Dec 3"),
                         "/Users/[USER]/Documents/[file].pdf  12K  Dec 3")
        self.assertEqual(clean("WIN_ISO=~/Win11.iso sudo ./build.sh 32"), "WIN_ISO=~/Win11.iso sudo ./build.sh 32")

    def test_usage_text_not_mistaken(self):
        txt = "usage: backup on [user@host:/backup/path] | off; password: infected"
        self.assertEqual(clean(txt), txt)

    def test_empty(self):
        self.assertEqual(clean(""), "")

    def test_summary(self):
        r = R.Redactor(system=False, stick=None)
        r.redact("Host Name: BOBPC\nip 10.1.2.3 key sk-ant-api03-abcdefghijklmnopqrstuvwxyz012345")
        s = r.summary()
        self.assertIn("computer name", s)
        self.assertIn("IP address", s)
        self.assertIn("1 key, token or password", s)

    def test_this_computer(self):
        import getpass
        import socket
        me, host = getpass.getuser(), socket.gethostname().split(".")[0]
        out = R.redact("report by %s on %s" % (me, host), stick=None)
        if me.lower() not in R.GENERIC_USERS and len(me) >= 3:
            self.assertNotIn(me, out)
        if host.lower() not in R.GENERIC_HOSTS and len(host) >= 3:
            self.assertNotIn(host, out)

    def test_stick_names(self):
        d = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(d, "Vault", "GRANDPA-PC"))
            os.makedirs(os.path.join(d, "Reports"))
            open(os.path.join(d, "Reports", "Aunties-iMac-2026-11-02_0930.txt"), "w").close()
            out = R.redact("seen GRANDPA-PC and Aunties-iMac", system=False, stick=d)
            self.assertNotIn("GRANDPA", out)
            self.assertNotIn("Aunties", out)
        finally:
            shutil.rmtree(d)


class Hardening(unittest.TestCase):
    """Found by the independent check: hostile files must not hang it, and more ways of
    writing a name, phone number or MAC address must not leak."""

    def test_hostile_input_is_fast(self):
        import time
        n = 30000
        sp = " " * n
        hostile = [" " * n + "x", "SSID: " + sp + "x" + sp, "password: x" + sp + "y" + sp,
                   "Host Name: " + sp, "x" + sp + "y" + sp + "Infra", "\t" * n + "x",
                   "a" * n + "@" + "b." * n, "1." * n, "=== Scan & Fix: " + "a, " * n,
                   "eyJ-" + "x" * 36 * (n // 36), "1-+" * n, ("+1" + "1" * 30 + " ") * 1000,
                   "a.b-c_d " * n, ": " * n, "a=" * n, "\\" * n]
        for text in hostile:
            start = time.time()
            clean(text)
            self.assertLess(time.time() - start, 5, repr(text[:30]))

    def test_more_name_and_number_formats(self):
        text = "\n".join([
            "   Host Name . . . . . . . . . . . . : ZOLTAN-DESKTOP9",
            "   Physical Address. . . . . . . . . : 3C-22-FB-9A-41-7E",
            "   DHCPv6 Client DUID. . . . . . . . : 00-01-00-01-2A-3B-4C-5D-3C-22-FB-9A-41-7E",
            '    | |   "IOMACAddress" = <3c22fb9a417e>',
            "Apple ID: zk1987",
            "Mobile: 07700 900111",
            "Tel: 020 7946 0958",
            "call +44 7700 900123 or +1 (555) 123-4567 or +447700900124",
            "card 4539 1488 0343 6467, IBAN DE89 3704 0044 0532 0130 00",
            "[zk@fedora-box ~]$ ls",
            "zk@kovacs-mbp ~ % ls"])
        out = clean(text)
        for s in ("ZOLTAN-DESKTOP9", "3C-22-FB", "3c22fb9a417e", "2A-3B-4C-5D", "zk1987", "900111",
                  "7946", "900123", "123-4567", "900124", "4539", "DE89", "fedora-box", "kovacs-mbp"):
            self.assertNotIn(s, out, s)

    def test_not_mistaken_for_phone_or_card(self):
        txt = ("Sat, 20 Dec 2026 14:05:01 +1000 2026, 14:05 +0530, delta +10485760 bytes, @@ -1,5 +12,10 @@, "
               "kernel 6.8.0-49 +2 more, uuid 1234-5678-9012-3456, Phone: iPhone 14 detected, Telephony: on")
        self.assertEqual(clean(txt), txt)


class CommandLine(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.rep = os.path.join(self.d, "report.txt")
        with open(self.rep, "w") as fh:
            fh.write(LINUX_REPORT)

    def tearDown(self):
        shutil.rmtree(self.d)

    def run_cli(self, *args, **kw):
        return subprocess.run([sys.executable, os.path.join(SCAN, "redact.py")] + list(args),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)

    def test_stdout(self):
        p = self.run_cli(self.rep, "--no-system", "--no-stick")
        self.assertEqual(p.returncode, 0)
        self.assertNotIn(b"mintbox", p.stdout)
        self.assertIn(b"[COMPUTER]", p.stdout)

    def test_output_file_and_summary(self):
        out = os.path.join(self.d, "safe.txt")
        p = self.run_cli(self.rep, "-o", out, "--summary", "--no-system", "--no-stick", "--term", "brother")
        self.assertEqual(p.returncode, 0)
        self.assertTrue(p.stderr.decode().startswith("Removed "))
        with open(out) as fh:
            body = fh.read()
        self.assertNotIn("brother", body)
        # existing output is not replaced without --force
        p = self.run_cli(self.rep, "-o", out, "--no-system")
        self.assertEqual(p.returncode, 1)
        self.assertIn(b"--force", p.stderr)
        self.assertEqual(self.run_cli(self.rep, "-o", out, "--force", "--no-system").returncode, 0)

    def test_never_overwrites_original(self):
        p = self.run_cli(self.rep, "-o", self.rep, "--force")
        self.assertEqual(p.returncode, 1)
        with open(self.rep) as fh:
            self.assertEqual(fh.read(), LINUX_REPORT)

    def test_output_folder_and_part_file(self):
        part = os.path.join(self.d, "safe.txt.part")
        with open(part, "w") as fh:
            fh.write("someone's file")
        p = self.run_cli(self.rep, "-o", self.d, "--force", "--no-system")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(len(p.stderr.decode().strip().splitlines()), 1)
        self.assertEqual(self.run_cli(self.rep, "-o", os.path.join(self.d, "safe.txt"), "--no-system").returncode, 0)
        with open(part) as fh:
            self.assertEqual(fh.read(), "someone's file")     # a file next to the output is never touched
        self.assertEqual(sorted(os.listdir(self.d)), ["report.txt", "safe.txt", "safe.txt.part"])

    def test_plain_errors(self):
        for args in (["/no/such/report.txt"], [], ["a", "b", "c"]):
            p = self.run_cli(*args)
            self.assertEqual(p.returncode, 1)
            err = p.stderr.decode()
            self.assertNotIn("Traceback", err)
            self.assertEqual(len(err.strip().splitlines()), 1, err)

    def test_stdin_and_utf16(self):
        p = self.run_cli("-", "--no-system", "--no-stick", input=WINDOWS_REPORT.encode("utf-16"))
        self.assertEqual(p.returncode, 0)
        self.assertNotIn(b"Kowalski", p.stdout)
        self.assertIn(b"[WIFI]", p.stdout)


BASH = "/bin/bash" if os.path.exists("/bin/bash") else (shutil.which("bash") or "bash")


@unittest.skipUnless(shutil.which("bash") or os.path.exists("/bin/bash"), "bash not available")
class SafeReportScript(unittest.TestCase):
    def setUp(self):
        self.stick = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.stick, "ScanAndFix"))
        os.makedirs(os.path.join(self.stick, "Reports"))
        for f in ("redact.py", "ai-safe-report.sh"):
            shutil.copy(os.path.join(SCAN, f), os.path.join(self.stick, "ScanAndFix", f))
        self.rep = os.path.join(self.stick, "Reports", "Janes-MacBook-Pro-2026-12-20_1405.txt")
        with open(self.rep, "w") as fh:
            fh.write(MAC_REPORT)

    def tearDown(self):
        shutil.rmtree(self.stick)

    def run_sh(self, *args, env=None):
        e = dict(os.environ)
        e.update(env or {})
        return subprocess.run([BASH, os.path.join(self.stick, "ScanAndFix", "ai-safe-report.sh")] + list(args),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=e)

    def check(self, p, basic=False):
        self.assertEqual(p.returncode, 0, p.stderr)
        path = p.stdout.decode().strip()
        self.assertTrue(os.path.isfile(path), path)
        self.assertNotIn("Janes", os.path.basename(path))
        self.assertIn(os.sep + "ai-safe" + os.sep, path)
        with open(path) as fh:
            body = fh.read()
        for s in ("jdoe", "192.168.1.37", "3c:22:fb:9a:41:7e", "jane.doe@example.com", "DoeFamily-5G",
                  "NEIGHBOUR_7", "C02ZK1ABMD6T", "Janes-MacBook-Pro", "Tax Return", "Contract Smith"):
            self.assertNotIn(s, body, s)
        with open(self.rep) as fh:
            self.assertEqual(fh.read(), MAC_REPORT)       # original untouched
        return path

    def test_latest_report(self):
        p = self.run_sh()
        path = self.check(p)
        self.assertTrue(path.endswith("report-2026-12-20_1405.txt"), path)
        # running again replaces its own copy
        self.check(self.run_sh(self.rep))

    def test_already_safe_copy(self):
        path = self.check(self.run_sh(self.rep))
        p = self.run_sh(path)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(p.stdout.decode().strip(), path)

    def test_basic_fallback_without_python(self):
        p = self.run_sh(self.rep, env={"UNBRICK_NO_PYTHON": "1"})
        self.check(p, basic=True)
        self.assertIn(b"basic", p.stderr)

    def test_basic_fallback_windows_and_linux(self):
        cases = {"DESKTOP-7QK2M9L": (WINDOWS_REPORT, ("Kowalski", "horse", "5CG1234XYZ", "DESKTOP-7QK2M9L", "10.0.0.23")),
                 "mintbox": (LINUX_REPORT, ("mintbox", "mike", "TALKTALK", "Grandmas Wifi", "BTWi-fi", "PF1ABCDE",
                                            "hunter2", "wJalrXUtnFEMI", "fe80::2ac6", "192.168.0.14"))}
        for host, (text, secrets) in cases.items():
            rep = os.path.join(self.stick, "Reports", host + "-2026-12-21_0900.txt")
            with open(rep, "w") as fh:
                fh.write(text)
            p = self.run_sh(rep, env={"UNBRICK_NO_PYTHON": "1"})
            self.assertEqual(p.returncode, 0)
            with open(p.stdout.decode().strip()) as fh:
                body = fh.read()
            for s in secrets:
                self.assertNotIn(s, body, s)

    def test_basic_fallback_odd_words_and_case(self):
        with open(os.path.join(self.stick, "ai-private-words.txt"), "w") as fh:
            fh.write("C++ team\nfoo(bar\nKowalski\r\n")
        rep = os.path.join(self.stick, "Reports", "DESKTOP-7QK2M9L-2026-12-21_0900.txt")
        with open(rep, "w") as fh:
            fh.write(WINDOWS_REPORT + "\nC++ team, foo(bar, KOWALSKI, desktop-7qk2m9l\n")
        p = self.run_sh(rep, env={"UNBRICK_NO_PYTHON": "1"})
        self.assertEqual(p.returncode, 0, p.stderr)
        with open(p.stdout.decode().strip()) as fh:
            body = fh.read()
        for s in ("C++ team", "foo(bar", "KOWALSKI", "Kowalski", "desktop-7qk2m9l"):
            self.assertNotIn(s, body, s)

    def test_report_name_starting_with_dash(self):
        rep = os.path.join(self.stick, "-odd.txt")
        shutil.copy(self.rep, rep)
        p = subprocess.run([BASH, os.path.join("ScanAndFix", "ai-safe-report.sh"), "-odd.txt"], cwd=self.stick,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.path.isfile(p.stdout.decode().strip()))

    def test_no_report(self):
        os.remove(self.rep)
        p = self.run_sh()
        self.assertEqual(p.returncode, 1)
        self.assertEqual(p.stdout, b"")
        self.assertEqual(len(p.stderr.decode().strip().splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
