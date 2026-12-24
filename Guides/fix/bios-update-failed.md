# PC dead after a BIOS update

keywords: bios update failed bricked motherboard black screen no post flashback q-flash plus flash bios button crashfree dell bios recovery hp win+b lenovo novo asus msi gigabyte asrock acer
os: Both
tool: biosrescue

## Symptoms
- Fans spin and lights come on, but nothing on screen after a BIOS update
- The update was interrupted (power cut, switched off)
- The PC restarts endlessly before showing a logo

## Quick checks
- Use only the BIOS file for your exact model. The wrong one can kill the board for good.
- Keep it on mains power (laptops: charger in and battery fitted).
- Wait 10 minutes: many boards retry or restore from a backup chip on their own.
- Find the exact model (Dell service tag, the sticker, or the name printed on the motherboard plus its revision).

## Fixes (safest first)
1. HP: switch off, charger in. Hold Win+B (some desktops Win+V), then press power for 2 to 3 seconds. Let go of power but keep the other keys held until the screen lights up or it beeps.
2. Dell: a FAT32 stick with the BIOS .exe renamed to BIOS_IMG.rcv, then switch off, hold Ctrl+Esc and plug the charger back in (desktops: press power). Newer models only.
3. Motherboards: MSI.ROM (MSI Flash BIOS button), GIGABYTE.bin (Q-Flash Plus), creative.rom (ASRock Flashback), or the BIOSRenamer .CAP name (ASUS FlashBack), on a FAT32 stick in the marked port, then press the button.
4. Lenovo, Acer and ASUS laptops: only where the model's manual or BIOS readme documents a recovery.

## Unbrick tool
- More tools > Failed BIOS update rescue. It prepares the file and shows the steps; it has not been tried on a real dead board.

## When to stop and get a pro
- The maker has no recovery steps for your model, or the recovery light or screen never appears. Contact the maker: a board without recovery needs its chip reprogrammed.
