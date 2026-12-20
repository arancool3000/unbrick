#!/bin/bash
# Visible demo: break the test VM in 6 ways, then let the repair stick fix it.
VM=rstest
say() { printf '\n\033[1;36m%s\033[0m\n' "$*"; sleep 2; }
run() { limactl shell $VM -- bash -c "$1"; }

say "=== Copying the repair stick into the test computer ==="
run 'rm -rf ~/stick && cp -r ${REPAIRSTICK_HOME:-$HOME/RepairStick}/stick ~/stick; sudo apt-get install -y -qq zip >/dev/null 2>&1; echo done'

say "=== BREAKING the test computer ==="
run '
echo "1. corrupting the xxd program (like a bad SD card swapping contents)"; sudo dd if=/dev/urandom of=/usr/bin/xxd bs=1 count=200 seek=1000 conv=notrunc status=none
echo "2. deleting the nano program"; sudo rm -f /usr/bin/nano
echo "3. adding a service that crashes at every start"; printf "[Service]\nExecStart=/bin/false\n[Install]\nWantedBy=multi-user.target\n" | sudo tee /etc/systemd/system/broken-demo.service >/dev/null; sudo systemctl daemon-reload; sudo systemctl enable -q broken-demo; sudo systemctl start broken-demo 2>/dev/null
echo "4. dropping a test virus (EICAR) disguised as an invoice"; printf "%s" "X5O!P%@AP[4\PZX54(P^)7CC)7}\$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!\$H+H*" > ~/invoice.pdf.exe
echo "5. half-installing a package"; cd /tmp; apt-get download -qq cowsay 2>/dev/null; sudo dpkg --unpack cowsay*.deb >/dev/null 2>&1
echo "6. damaging a data disk so it refuses to mount"
sudo umount /mnt/data 2>/dev/null; sudo losetup -D; sudo rm -f /tmp/data.img
sudo dd if=/dev/zero of=/tmp/data.img bs=1M count=64 status=none; sudo mkfs.ext4 -q -F /tmp/data.img
sudo mkdir -p /mnt/data; sudo mount -o loop /tmp/data.img /mnt/data; sudo cp -r /usr/share/doc /mnt/data/; echo "my precious file" | sudo tee /mnt/data/precious.txt >/dev/null; sync; sudo umount /mnt/data
L=$(sudo losetup -f --show /tmp/data.img)
B=$(sudo dumpe2fs $L 2>/dev/null | grep -m1 "Inode table at" | sed -E "s/.*at ([0-9]+).*/\1/")
sudo dd if=/dev/urandom of=$L bs=4096 seek=$((B+1)) count=8 conv=notrunc status=none
sudo dmesg -C; sudo mount $L /mnt/data 2>/dev/null; sudo ls -R /mnt/data >/dev/null 2>&1; sudo cat /mnt/data/precious.txt >/dev/null 2>&1; sudo umount /mnt/data 2>/dev/null
'

say "=== The damage ==="
run '
echo -n "xxd:      "; echo hi | xxd >/dev/null 2>&1 && echo works || echo BROKEN
echo -n "nano:     "; [ -x /usr/bin/nano ] && echo present || echo MISSING
echo -n "service:  "; systemctl is-failed broken-demo
echo -n "packages: "; [ -z "$(sudo dpkg --audit)" ] && echo clean || echo HALF-INSTALLED
echo -n "virus:    "; [ -f ~/invoice.pdf.exe ] && echo PRESENT || echo none
echo -n "disk:     "; sudo dmesg | grep -c -i "ext4-fs error" | sed "s/$/ file system errors logged/"
'

say "=== Plugging in the repair stick: automatic mode ==="
run 'cd ~/stick/ScanAndFix && sudo MODE=auto bash "Linux and Pi - Scan and Fix.sh" </dev/null'

say "=== After the repair ==="
run '
echo -n "xxd:      "; echo hi | xxd >/dev/null 2>&1 && echo FIXED || echo still broken
echo -n "nano:     "; [ -x /usr/bin/nano ] && echo RESTORED || echo still missing
echo -n "service:  "; systemctl is-enabled broken-demo 2>/dev/null | sed "s/disabled/DISABLED (it can never work: it runs \/bin\/false)/"
echo -n "packages: "; [ -z "$(sudo dpkg --audit)" ] && echo CLEAN || echo still half-installed
echo -n "virus:    "; [ -f ~/invoice.pdf.exe ] && echo still there || echo "QUARANTINED + removed"
L=$(sudo losetup -j /tmp/data.img | cut -d: -f1); echo -n "disk:     "; sudo mount $L /mnt/data 2>/dev/null && echo "MOUNTS AGAIN; precious.txt: $(sudo cat /mnt/data/precious.txt 2>/dev/null || echo lost)" || echo "still won'"'"'t mount"
'
say "=== Demo finished ==="
