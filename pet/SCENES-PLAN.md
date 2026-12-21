# Stash destroys viruses: scene plan (build after the natural-motion system lands)

Every scene uses the shared motion system (natural gait, tail, head turns, big cartoon expressions; see ANIMATION-NOTES.md).

## Acting rule for every scene: research the real human reaction first
Before animating a moment, look up how people actually react in that situation (acting references, body-language
research, reaction videos, classic cartoon timing) and write 2-3 lines of notes per beat. Examples of what to look for:
- **Emotional contagion and mirroring:** when someone laughs, onlookers smile and laugh too; Stash should catch the
  emotion of what he sees (a laughing virus makes him start grinning before he means to).
- **Effort:** people brace, hold their breath, grit their teeth, then exhale and relax with a little shoulder drop.
- **Surprise:** a quick freeze, eyebrows up, eyes wide, a small step back, then a double-take.
- **Disgust:** nose wrinkle, head pulls back, chin tucks, holding the thing at arm's length.
- **Pride after a win:** chin up, chest out, a small self-satisfied nod, glance at the audience (the person watching).
- **Sneaking:** exaggerated high-knee tiptoe, shoulders hunched, glances back, finger to lips.
- **Getting bonked:** a beat of delayed reaction, eyes cross, wobble, shake it off.
Use these as the plan for each beat's expression and body language, and keep it readable and natural.

## The ten scenes (triggered by matching real events)
1. **Vacuum** (lots of junk removed): huge vacuum; bugs sucked up one by one; last one clings to the screen edge,
   stretches like gum, *thwip*; Stash pats the vacuum.
2. **Whack-a-virus** (several threats): viruses pop out of Dock app icons; rubber mallet; tempo rises to a blur.
3. **Bug spray** (one threat): a puff; the virus coughs, staggers, long dramatic fake death, peeks; Stash sprays again
   without looking.
4. **Squirrel ninja** (a stubborn threat): drops from the top on a rope; three quick slices; virus stands a beat, then
   falls apart in pieces.
5. **Nut catapult** (a cluster of threats): twig catapult, acorns at a virus fortress; it collapses; one acorn
   bounces back and bonks him.
6. **Hide and seek** (a hidden threat found): virus hides behind a window; exaggerated tiptoe sneak, tail first;
   grab and fling.
7. **Quarantine jar** (one file quarantined): trap it in a jar, lid on, shake, file it in a drawer labelled
   "Quarantine".
8. **Recycle Bin** (something deleted/moved aside): drop-kick into the bin, referee "goal" signal, the bin burps.
9. **Too many viruses** (big clean-up): a swarm floods in; Stash looks at the viewer, shrugs, pulls out a giant red
   button, presses it; they all pop like bubbles.
10. **The tickle** (robot-type malware): the scary robot turns out to be ticklish; Stash tickles it until it laughs
    so hard it falls apart (and Stash catches the laugh: emotional contagion).

## Windows versions of every scene (Windows looks different, so each scene is adapted, not just ported)
- Drawing layer: petcore gets a Windows backend (transparent, click-through, always-on-top layered windows via
  Win32 `UpdateLayeredWindow` through ctypes, or tkinter with a transparent colour as a fallback), so the same
  scene scripts run on both systems.
- Where things are: the Wi-Fi icon is in the **taskbar's system tray, bottom-right** (find it with UI Automation),
  so Stash walks *down* to it instead of up to a menu bar; the copy of the icon is captured with a screen grab and
  Wi-Fi is switched off with `netsh` (and back on in demo mode).
- Whack-a-virus uses the **taskbar** app icons instead of the Dock; the Recycle Bin scene uses the desktop
  **Recycle Bin** icon; recovered files land on the Windows desktop with their real Explorer icons.
- Fake pop-ups look like Windows-style scareware boxes (still clearly fake, no real brands).
- Full-screen apps: leave full screen / show the taskbar before the scene starts.
- "Test the animations" buttons work on Windows too.
