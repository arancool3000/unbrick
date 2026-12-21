# How Stash moves (motion.py + frames3/)

Research, and what each part of the motion system takes from it.

## Disney's 12 principles (Thomas & Johnston), as applied
- **Squash & stretch**: rendered into the bound (torso squashes when the front paws land and when the hind legs gather,
  stretches on push-off); runtime squash/stretch about the feet for hops, takes, landings, the end of a kick.
- **Anticipation**: crouch before a hop; kick frame 0 is held 6 ticks; a "take" starts with a small squash; a
  determined held look before the kick in the pop-ups scene.
- **Staging**: the head is a separate layer turned 3/4 toward the viewer so the face is readable while he walks in profile.
- **Follow-through / overlapping action**: the tail is a 7-segment chain with a travelling wave that lags the body
  (phase offset per segment); tail flick after landing; the head layer lags the body's bounce on a spring; head yaw
  springs slightly overshoot.
- **Slow in / slow out**: speed eases in from a stop and eases out into the target (sqrt falloff); every spring eases.
- **Arcs**: paths are curves (see steering); every bound is a little arc; hops have a flattened top (hang time).
- **Secondary action**: blinks, breathing, tail flicks, glances at the cursor / the thing he's going for.
- **Timing**: uneven timing on purpose (kick 6-3-2-1-3-2-3-4 ticks; holds on takes, then snaps).
- **Exaggeration**: cartoon faces (lids, brows, squash/stretch face shape keys), double takes.
- **Appeal / solid drawing**: big glossy eyes kept large in every expression (squints close lids, never shrink the
  eyeballs), fur-free eye area, short muzzle, big cheeks: always a cute animal, never a human face.

## Squirrel locomotion
Squirrels and chipmunks mostly use asymmetric gaits: bounds and half-bounds (Wölfer et al. 2021, Frontiers in Ecology
& Evolution). Body sequence used: push-off with the hind legs -> brief extension/flight -> front paws land -> hind feet
swing forward and land close to/ahead of where the front paws were (gathered, back rounded) -> front paws lift ->
push-off. Left/right paws are 5% out of phase (half-bound feel). The tail counterbalances and undulates behind.
Stop-and-scan: they stop, pop the head up, look one way then the other, flick the tail, carry on. Only the kick
rears up on two feet.

## Paths that never look robotic
- Reynolds' wander steering and its noise variant (Nature of Code): curvature is the sum of a seek term and two
  octaves of smooth value noise with unrelated rates, so it keeps changing, is never exactly zero (a floor of
  0.0012 rad/tick) and never repeats (no sine waves -> no visible pattern). Turn rate itself is low-pass filtered,
  so curvature rises and falls smoothly instead of jumping.
- Speed: noise-modulated, eased, slower in tight curves, with a per-bound surge (faster on push-off).
- Feet: the gait frame is advanced by distance travelled (stride measured from the hind foot's stance in the
  render), so paws don't slide. Each bound gets its own hop height.
- Pauses are rare and have a reason: after a big change of direction or on long walks (30%, at most one per walk),
  plus the scene's own "size it up" stops.
- Turning around plays 3/4 -> toward viewer -> mirrored 3/4 through in-between body frames; the head leads.
- Head yaw is a spring toward a target (ahead, a point of interest, the cursor now and then), shown through
  six rendered in-between yaws plus a look-up.

## Faces
Expressions: neutral-curious, happy, startled, determined, smug/proud, suspicious, effort (gritted teeth),
sheepish, eye-roll. They change behind a blink (a change of mind) or snap without one in a "take" (anticipation
squash, snap, hold). Blinks: 2-6 s apart, half-closed -> closed -> half-closed, 15% double blinks.

Sources: en.wikipedia.org/wiki/Twelve_basic_principles_of_animation; thecodingtrain.com (Nature of Code 5.5 Wander);
Reynolds, "Steering Behaviors For Autonomous Characters" (1999); frontiersin.org/articles/10.3389/fevo.2021.636039.
