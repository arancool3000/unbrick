# Unbrick's own tiny rescue system

The rescue system in `rescue/` is a full Debian live system (a few hundred MB, systemd, NetworkManager). This one
is built from scratch instead: Debian's kernel, a first stage we wrote ourselves (busybox + our own `/init`), and
only the tools Unbrick's repairs need. **About 120 MB for everything, and it reaches Unbrick's menu in about
20 seconds even in a slow emulator** (a real PC: a few seconds after GRUB).

It is also a learning document: below, every stage from pressing the power button to Unbrick's menu is
explained in plain English, with the file that does it.

```
unbrick/unbrick-stick.txt            the marker file: how every stage recognises the Unbrick stick
unbrick/tiny/vmlinuz-ARCH            the Linux kernel, exactly as Debian built and signed it        (~11-37 MB)
unbrick/tiny/initrd-ARCH.img         the first stage: busybox, our /init, 50 drivers                (~4 MB)
unbrick/tiny/tools-ARCH.squashfs     the tools system, compressed, read-only                        (~80 MB)
unbrick/tiny/grub-tiny-ARCH.cfg      the start menu entries
```
ARCH is `amd64` (ordinary PCs) or `arm64` (Arm laptops, Arm servers, Raspberry Pi 4/5 with UEFI firmware).

## Boot stages, one by one

**1. Firmware.** Pressing the power button starts the firmware: the small program built into the computer
(UEFI; on very old PCs, BIOS). It tests the hardware, then looks for something to start. On a USB stick it
looks for one file at a fixed place: `EFI/BOOT/BOOTX64.EFI` on a PC, `EFI/BOOT/BOOTAA64.EFI` on Arm. It does
not care about the stick's name, only that it is FAT and that file exists.

**2. shim (Secure Boot's doorman).** With Secure Boot on, the firmware only starts programs signed by a key it
trusts, which in practice means Microsoft's. Linux distributions get one small program signed by Microsoft:
**shim**. Shim carries Debian's own key and checks everything after it against that key. Unbrick uses Debian's
signed shim unchanged (`rescue/` puts it on the stick; see `rescue/README.md` for the 2011/2023 certificate
story). Without Secure Boot, the firmware can start GRUB directly (that is what `test-tiny.sh UEFI=...` does).

**3. GRUB (the start menu).** Debian's signed GRUB shows the menu. It finds the stick by searching every
disk for the marker file (`search --file /unbrick/unbrick-stick.txt`), never by name, because Windows and
phones rename sticks. `grub-tiny-ARCH.cfg` adds two entries: the normal start, and one that shows every
message and stops at a command line first (for troubleshooting). `ScanAndFix/tinyos.py` (the "Tiny rescue
system" card in the app, Fix button) adds these entries to the stick's main menu `EFI/debian/grub.cfg`, after
saving a copy (Undo puts it back). GRUB loads two files into memory: the kernel and the first stage.

**4. The kernel.** Linux starts: it finds the processor, memory, and the hardware it has drivers built in
for. With Secure Boot on, shim has already checked the kernel's signature, and the kernel itself goes into
"lockdown" and only accepts drivers signed by Debian. That is why we use **Debian's kernel unchanged**: we
could build our own, but then nothing would vouch for it and Secure Boot would refuse it. (Unsigned path,
for experiments: build any kernel with the drivers listed in `modules-initrd.txt`, put it in place of
`vmlinuz-ARCH`, and turn Secure Boot off.) The drivers are also Debian's, so their signatures stay valid:
the build only unpacks them from `.ko.xz` to `.ko`, and the signature sits at the end of the unpacked file.
The kernel then unpacks the first stage (a compressed `cpio` archive) into memory and runs its `/init`.

**5. Our `/init` (files/init).** This is the first program, and we wrote it. It is a 100-line busybox shell
script that does five jobs, saying each on the screen:
1. *basics*: mounts `/proc` and `/sys` (where the kernel shows what it knows) and `/dev` (the devices);
2. *drivers*: loads USB, disk and file system drivers, helpers first (the build worked out the order from
   the kernel's `modules.dep`, so `/init` only has to read a list);
3. *stick*: tries every disk and partition, read-only, and keeps the one with `unbrick/unbrick-stick.txt`;
   USB sticks can take seconds to appear, so it keeps looking for up to 20 s (`unbrick.wait=`);
4. *tools*: opens `tools-ARCH.squashfs` from the stick, and lays an empty memory layer (tmpfs) over it with
   **overlayfs**: the result looks like an ordinary writable disk, but every change lives in memory and
   disappears at restart, and the stick's file is never changed;
5. *hand over*: moves `/proc`, `/sys`, `/dev` and the stick into the new system and `switch_root`s into it,
   which throws away the first stage and starts the tools system's own `/sbin/init`.
If a step fails it says which and why in one sentence and opens a command line, instead of a kernel panic.

**6. The tools system's init (busybox init, files/inittab and files/rc.tiny).** No systemd: busybox's init
reads ten lines of `inittab`. `rc.tiny` runs once: it adds busybox's commands, mounts `/tmp`, and asks for a
network address on each network cable in the background. Then init starts the menu, and starts it again
if it ever ends. A spare command line waits on the second screen (Ctrl+Alt+F2).

**7. Unbrick's menu (files/unbrick-tiny-menu).** Shows the stick, Secure Boot, network and kernel, then:
repair this computer / check only (Unbrick's own `ScanAndFix/offline-repair.sh` on the stick, which backs
up first), look at the disks (read-only: each file system is asked "are you damaged?" with `e2fsck -fn`,
`fsck.fat -n`, `ntfsfix -n`), start-up entries (read-only `efibootmgr`), recover deleted files (PhotoRec,
saving onto the stick) or lost partitions (TestDisk), command line, restart, switch off. The menu itself
never writes to a computer's disk; the repairs it starts follow Unbrick's rules (backup first, undo, the
stick and typed confirmation before anything that rewrites a disk).

## What is inside the tools system

`packages-tiny.txt` lists the Debian 13 packages with one reason each: busybox, bash, e2fsprogs, dosfstools,
ntfs-3g, efibootmgr, gdisk, fdisk, util-linux, testdisk/photorec, partclone, smartmontools, python3-minimal
(so Unbrick's Python tools run) and kmod. Their libraries come along automatically. Left out: documentation,
translations, systemd, Debian's package manager, graphics, sound and Wi-Fi drivers (Wi-Fi needs large
firmware files; a network cable works). Not included: MicroPython (python3-minimal is only ~6 MB more and
runs the real tools).

## Build

```bash
sudo rescue-tiny/build-tiny.sh arm64 OUT      # or amd64; on Debian or Ubuntu, either kind of machine
```
It runs a private apt with an **empty** list of installed packages pointed at Debian 13, so it fetches each
package and every library it needs, whatever the build machine is (even Ubuntu, even another architecture:
nothing is run, files are only unpacked). Then: kernel and drivers unpacked, first stage packed with `cpio`,
tools packed with `mksquashfs -comp xz`, menu entries written, sizes printed. Details go to
`OUT/build-tiny-ARCH.log`. Set `WORK=` to a local disk if `/var/tmp` is small (shared folders such as a VM's
host folder often refuse root-owned files).

GitHub Actions: `.github/workflows/tiny-rescue.yml` builds both architectures in a `debian:trixie` container
(amd64 on a PC runner, arm64 on an Arm runner), boot-tests each, and uploads `Unbrick-Tiny-ARCH`.

## Test

```bash
bash rescue-tiny/test-tiny.sh OUT arm64                         # kernel + first stage started directly by QEMU
UEFI=grubaa64.efi bash rescue-tiny/test-tiny.sh OUT arm64       # full chain: UEFI firmware -> Debian's GRUB -> ...
```
The test machine gets a FAT "stick" (marker + tiny system + ScanAndFix) and an ext4 "internal disk" with a
damaged file system. It types into the serial port like a person: waits for the menu, chooses "Look at the
disks", checks the stick is named and the damage is reported, goes back, chooses "Switch off", and checks the
machine powered down. Serial logs from such runs are in `proof/`.
