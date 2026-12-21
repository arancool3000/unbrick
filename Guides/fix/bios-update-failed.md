# PC dead after a BIOS update

keywords: bios update failed bricked motherboard black screen no post flashback q-flash plus flash bios button crashfree dell bios recovery hp win+b lenovo novo asus msi gigabyte asrock acer
os: Both
tool: biosrescue

## Symptoms
- Fans spin and lights come on, but nothing on screen after a BIOS update
- The update was interrupted (power cut, switched off)
- The PC restarts endlessly before showing a logo

## Quick checks
- Keep it on mains power (laptops: charger in and battery fitted).
- Wait 10 minutes: many boards retry or restore from a backup chip on their own.
- Find the exact model (Dell service tag, the sticker, or the name printed on the motherboard plus its revision).

## Fixes (safest first)
1. HP: hold Win+B (some desktops Win+V) and press power to restore the backup BIOS.
2. Dell: a FAT32 stick with the BIOS .exe renamed to BIOS_IMG.rcv, then hold Ctrl+Esc at power-on.
3. Motherboards: MSI.ROM (MSI Flash BIOS button), GIGABYTE.bin (Q-Flash Plus), creative.rom (ASRock Flashback), or the BIOSRenamer .CAP name (ASUS FlashBack), on a FAT32 stick in the marked port, then press the button.
4. Lenovo, Acer and ASUS laptops: only where the model's manual or BIOS readme documents a recovery.

## Unbrick tool
Run: biosrescue (Failed BIOS update rescue)

## Get a professional
If the maker documents no recovery for your model, or the recovery light/screen never appears, contact the maker: a board without recovery needs its chip reprogrammed.
