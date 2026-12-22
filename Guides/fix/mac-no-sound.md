# No sound on Mac

keywords: no sound audio not working mac speakers headphones silent volume
os: Mac
tool: audio

## Symptoms
- No sound
- Sound goes to the wrong device (AirPods, TV)

## Quick checks
- Check volume keys and mute.
- Unplug headphones and disconnect Bluetooth audio.

## Fixes (safest first)
1. System Settings > Sound > Output: pick the internal speakers.
2. Restart the Mac.
3. Restart the audio service: in Terminal run sudo killall coreaudiod (it restarts by itself).

## Unbrick tool
- More tools > Audio doctor

## When to stop and get a pro
- No output devices listed at all.
- Always back up important files before bigger fixes.
