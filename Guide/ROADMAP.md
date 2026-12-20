# Unbrick roadmap: what the web research found missing (20 Dec 2026)

Five research passes (other rescue toolkits, malware defence, repair techniques, firmware/hardware, trust and selling),
merged, de-duplicated, and with anything Unbrick already does removed. Ranked by how many people it helps and how much
it can save or lose. Items raised by several passes independently are marked ×N.

## Must do before selling
1. **Secure Boot 2026** ×3: Microsoft's 2011 Secure Boot certificates expire June/October 2026 and old boot loaders are
   being revoked (BlackLotus fix). The stick's boot loader needs current signing, or updated PCs refuse it. Report the
   PC's Secure Boot state and whether the 2023 certificate is present.
2. **BitLocker first** ×4: before any boot, firmware or disk repair, detect BitLocker, make sure the recovery key is saved
   (show the key ID and aka.ms/myrecoverykey), suspend/resume protection around changes, and unlock offline before
   repairing. Same for FileVault and Linux LUKS (back up the LUKS header first).
3. **Safety net before every fix** ×3: preview ("what will happen"), dry-run, restore point / snapshot, undo log, and
   resume after reboot.
4. **Copy a failing disk before repairing it** ×3: if a disk shows errors or bad health, image it with ddrescue (mapfile)
   and repair the copy. Offer "save my files first" to an external drive.
5. **Licensing** ×2: no Hiren's BootCD or Windows PE on sold sticks (download on the user's machine instead); GPL source
   offer on the stick; check stress-ng's licence. Terms of sale, product liability insurance, EU Cyber Resilience Act.
   (Needs a lawyer.)
6. **Signing**: Mac Developer ID + notarisation; Windows OV certificate or Azure signing (company); build the app as a
   folder not one file, sign every build, submit releases to Microsoft to avoid false alarms.

## Biggest real-world losses (malware)
7. **"Paste this command" scams (ClickFix)**: check Run-box history for script engines and LOLBins.
8. **After a password stealer**: guide signing out of every session and changing passwords; flag Chrome started with
   remote debugging.
9. **Scammer remote-access tools** (AnyDesk, ScreenConnect, TeamViewer): list, show unattended access, offer removal.
10. **Defences being switched off**: Defender exclusions, tamper protection, Memory Integrity, vulnerable-driver blocklist
    (match loaded drivers against loldrivers.io); re-check in every Live cycle.
11. **Ransomware deleting backups** (vssadmin, wmic, wbadmin, bcdedit recovery off): instant tripwire triggers.
12. **BitLocker-abusing ransomware (ShrinkLocker)**: watch key-protector changes; point to the free decryptor.
13. **Full autostart sweep**: Autoruns (incl. WMI subscriptions), hidden scheduled tasks via TaskCache, forced browser
    extensions (ExtensionInstallForcelist), risky/hijacked extensions, rogue proxy/PAC, planted root certificates, hosts,
    DNS. YARA/IOC pass (Loki). Second-opinion scanners downloaded at run time (Defender Offline, KVRT, AdwCleaner).
14. **Crypto clippers**: a process rewriting the clipboard repeatedly.
15. **Mac**: launch items with random/fake-Apple names (KnockKnock-style scan), fake password prompts.
16. **Linux/Pi**: ld.so.preload, unknown SSH keys, systemd user units, default "pi" account / password SSH (hardening
    wizard), eBPF/preload rootkits (scan from the booted stick: bpftool, /proc vs ps).

## Common repairs not yet automated
17. **Windows won't start**: Startup Repair, then boot records (bootrec/bcdboot, with BCD backup); revert pending actions;
    uninstall the latest update or driver offline; System Restore from outside; Safe Mode on/off from outside; check
    whether Windows 11 Quick Machine Recovery already ran.
18. **Windows**: broken Windows Update (reset its folders), corrupted profile, stuck print queue, broken Store apps,
    in-place reinstall keeping apps and files, product key backup before any reinstall.
19. **Mac**: reinstall macOS over itself keeping data, Safe Mode, NVRAM/SMC on Intel, Time Machine restore.
20. **Linux**: "grub rescue", older-kernel fallback, initramfs rebuild, black screen from a GPU driver (nomodeset).
21. **Raspberry Pi 4/5 bootloader recovery** (rpi-eeprom recovery card, usbboot).
22. **RAID/LVM**: assemble read-only first.
23. **Driver loading** so internal disks show up (Intel RST/VMD, NVMe, RAID).

## Hardware and firmware health
24. TPM status; dying CMOS battery (clock years off, BIOS reset); Intel 13th/14th-gen microcode check; SSD firmware with
    known bugs; firmware updates via fwupd; thermal/throttling test (stress-ng + sensors); hardware error log
    (rasdaemon / WHEA); BIOS settings sanity (CSM, RAID vs AHCI, unstable XMP); GPU/display, Wi-Fi/Bluetooth drivers and
    firmware, keyboard/trackpad, USB over-current, charger wattage, unexpected power loss.
25. Hand-off to maker diagnostics (Dell ePSA, HP, Lenovo, Apple Diagnostics) with an error-code lookup table.

## Trust, accessibility, helping each other
26. Calm, honest wording (no scareware feel); ask before anything goes to an online AI; data stays local; short privacy
    notice.
27. Updates via The Update Framework (python-tuf); build attestations and an SBOM.
28. Helper mode pairing with a PAKE code (SPAKE2) + matching words, session expiry, a visible "being helped" banner.
29. Screen readers, keyboard-only, high contrast, dyslexia-friendly mode, translation-ready text.
30. Shareable redacted diagnosis report; repair-shop export; bloatware removal; partition manager / move to a new SSD;
    owner-only local password reset (Microsoft accounts and BitLocker excluded); network backup to a NAS.

## Decision needed from the owner
- The 10-second countdown: keep auto-fixing, or auto-scan then one Fix button (the trust research recommends the latter).
