# The villain: an original cartoon robot wolf ("Malwolf"). Built from primitives, faces -Y, feet at the origin.
from common import *

class Robot:
    def __init__(self):
        steel = mat("r_steel", (0.42, 0.46, 0.52), metal=0.9, rough=0.32)
        dark = mat("r_dark", (0.06, 0.065, 0.075), metal=0.6, rough=0.5)
        plate = mat("r_plate", (0.55, 0.09, 0.07), metal=0.6, rough=0.35)
        brass = mat("r_brass", (0.85, 0.6, 0.22), metal=1.0, rough=0.25)
        self.eyem = mat("r_eye", (1, 0.05, 0.02), emit=9.0, ecol=(1, 0.05, 0.02))
        self.antm = mat("r_ant", (1, 0.1, 0.05), emit=6.0)
        white = mat("r_tooth", (0.95, 0.95, 0.9), metal=0.2, rough=0.3)
        black = mat("r_cavity", (0.01, 0.01, 0.01), rough=0.9)
        self.sparkm = mat("r_spark", (1, 0.8, 0.3), emit=25.0, ecol=(1, 0.75, 0.25))
        copper = mat("r_copper", (1, 0.45, 0.15), metal=1, rough=0.2, emit=1.5, ecol=(1, 0.4, 0.1))
        oil = mat("r_oil", (0.12, 0.2, 0.08), metal=0.3, rough=0.2)
        self.rig = R = empty("r_rig"); R.scale = (1.22, 1.22, 1.22)
        self.body = B = empty("r_body", (0, 0, 0.92), R)
        # legs
        self.hip = {}
        for s in (1, -1):
            h = self.hip[s] = empty("r_hip%d" % s, (0.24 * s, 0.02, 0.92), R)
            prim("cylinder", "r_thigh", (0, 0, -0.2), (0.11, 0.11, 0.22), m=steel, parent=h, vertices=20)
            prim("uv_sphere", "r_knee", (0, 0, -0.44), (0.1, 0.1, 0.1), m=dark, parent=h, segments=16, ring_count=8)
            prim("cylinder", "r_shin", (0, 0.02, -0.64), (0.09, 0.09, 0.2), m=steel, parent=h, vertices=20)
            prim("cube", "r_foot", (0, -0.1, -0.86), (0.13, 0.24, 0.06), m=dark, parent=h, bevel=0.03)
            for cx in (-0.08, 0, 0.08):
                prim("cone", "r_toe", (cx, -0.36, -0.88), (0.035, 0.035, 0.07), (-math.pi / 2, 0, 0), m=steel, parent=h, vertices=10)
        # torso (B local, B is at hip height)
        prim("cube", "r_torso", (0, 0, 0.45), (0.38, 0.29, 0.44), m=steel, parent=B, bevel=0.08)
        prim("cube", "r_pelvis", (0, 0, 0.0), (0.3, 0.22, 0.1), m=dark, parent=B, bevel=0.04)
        prim("cube", "r_chestplate", (0, -0.27, 0.72), (0.3, 0.04, 0.12), m=plate, parent=B, bevel=0.03)
        for x in (-0.33, 0.33):
            for z in (0.1, 0.8):
                prim("cylinder", "r_bolt", (x, -0.29, z), (0.028, 0.028, 0.02), (math.pi / 2, 0, 0), m=brass, parent=B, vertices=12)
        # belly hatch + what's behind it
        self.cav = prim("cube", "r_cavity", (0, -0.285, 0.33), (0.2, 0.01, 0.19), m=black, parent=B)
        self.hinge = empty("r_hinge", (0, -0.31, 0.12), B)
        self.hatch = prim("cube", "r_hatch", (0, -0.015, 0.21), (0.23, 0.018, 0.215), m=plate, parent=self.hinge, bevel=0.015)
        for x in (-0.17, 0.17):
            for z in (0.06, 0.37):
                prim("cylinder", "r_hbolt", (x, -0.035, z), (0.022, 0.022, 0.015), (math.pi / 2, 0, 0), m=brass, parent=self.hinge, vertices=10)
        prim("cube", "r_handle", (0, -0.04, 0.36), (0.07, 0.015, 0.02), m=dark, parent=self.hinge)
        self.wcols = [mat("r_w%d" % i, c, rough=0.4) for i, c in enumerate(((0.9, 0.08, 0.05), (1, 0.8, 0.05), (0.1, 0.35, 1), (0.1, 0.8, 0.2)))]
        self.wires = []
        for i, wx in enumerate((-0.12, -0.03, 0.06, 0.14)):
            w = curve("r_wire%d" % i, [(wx, -0.29, 0.48), (wx, -0.33, 0.3), (wx, -0.35, 0.15), (wx, -0.36, 0.0)], 0.014, self.wcols[i], parent=B)
            tip = prim("uv_sphere", "r_wtip", (0, 0, 0), (0.022, 0.022, 0.03), m=copper, parent=B, segments=8, ring_count=6)
            self.wires.append((w, tip, wx, i))
        self.emitter = empty("r_emit", (0, -0.36, 0.33), B)
        # arms
        self.sh = {}
        for s in (1, -1):
            a = self.sh[s] = empty("r_sh%d" % s, (0.45 * s, 0, 0.78), B)
            prim("uv_sphere", "r_shoulder", (0, 0, 0), (0.12, 0.12, 0.12), m=plate, parent=a, segments=16, ring_count=8)
            prim("cylinder", "r_uarm", (0.02 * s, 0, -0.2), (0.075, 0.075, 0.17), m=steel, parent=a, vertices=16)
            prim("cylinder", "r_farm", (0.02 * s, -0.17, -0.38), (0.07, 0.07, 0.18), (math.pi / 2, 0, 0), m=steel, parent=a, vertices=16)
            if s == 1:   # left arm: oil squirter
                prim("cylinder", "r_cannon", (0.03, -0.42, -0.38), (0.085, 0.085, 0.16), (math.pi / 2, 0, 0), m=dark, parent=a, vertices=20)
                prim("cylinder", "r_cmuzzle", (0.03, -0.6, -0.38), (0.05, 0.05, 0.04), (math.pi / 2, 0, 0), m=plate, parent=a, vertices=16)
                prim("uv_sphere", "r_oiltank", (0.03, -0.25, -0.24), (0.08, 0.12, 0.08), m=oil, parent=a, segments=16, ring_count=8)
                self.cannon = empty("r_cannontip", (0.03, -0.66, -0.38), a)
            else:
                for cx in (-0.04, 0.0, 0.04):
                    prim("cone", "r_claw", (cx, -0.4, -0.4), (0.025, 0.025, 0.08), (-math.pi / 2, 0, 0), m=white, parent=a, vertices=8)
        # tail: chain of pivots
        p = B; self.tail = []
        for k in range(6):
            t = empty("r_tail%d" % k, (0, 0.3 if k == 0 else 0.17, 0.12 if k == 0 else 0.0), p)
            t.rotation_euler.x = math.radians(-28 if k == 0 else -9)
            prim("cylinder", "r_tseg", (0, 0.085, 0), (0.07 - k * 0.007, 0.07 - k * 0.007, 0.075), (math.pi / 2, 0, 0), m=steel if k % 2 == 0 else plate, parent=t, vertices=14)
            prim("uv_sphere", "r_tjoint", (0, 0.17, 0), (0.05 - k * 0.005,) * 3, m=dark, parent=t, segments=10, ring_count=6)
            self.tail.append(t); p = t
        # neck + head
        prim("cylinder", "r_neck", (0, 0, 0.95), (0.1, 0.1, 0.1), m=dark, parent=B, vertices=16)
        self.head = H = empty("r_head", (0, -0.02, 1.0), B)
        prim("cube", "r_skull", (0, 0, 0.2), (0.27, 0.26, 0.2), m=steel, parent=H, bevel=0.07)
        prim("cube", "r_snout", (0, -0.38, 0.14), (0.15, 0.2, 0.09), m=steel, parent=H, bevel=0.04)
        prim("uv_sphere", "r_nose", (0, -0.58, 0.19), (0.06, 0.04, 0.045), m=dark, parent=H, segments=12, ring_count=8)
        prim("cube", "r_brow", (0, -0.27, 0.33), (0.26, 0.04, 0.035), m=plate, parent=H, bevel=0.015)
        self.eyes = []
        for s in (1, -1):
            self.eyes.append(prim("cube", "r_eye", (0.12 * s, -0.27, 0.25), (0.07, 0.02, 0.03), (0, math.radians(-18 * s), 0), m=self.eyem, parent=H))
            prim("cone", "r_ear", (0.17 * s, 0.03, 0.47), (0.1, 0.05, 0.17), (0, math.radians(14 * s), 0), m=plate, parent=H, vertices=4)
            prim("cylinder", "r_earbolt", (0.27 * s, 0, 0.2), (0.04, 0.04, 0.02), (0, math.pi / 2, 0), m=brass, parent=H, vertices=12)
            for z in (-0.29, -0.4, -0.5):
                prim("cone", "r_tooth", (0.11 * s, z, 0.04), (0.022, 0.022, 0.05), (math.pi, 0, 0), m=white, parent=H, vertices=8)
        self.jaw = empty("r_jaw", (0, -0.18, 0.06), H)
        prim("cube", "r_ljaw", (0, -0.17, -0.03), (0.13, 0.18, 0.04), m=steel, parent=self.jaw, bevel=0.02)
        for s in (1, -1):
            prim("cone", "r_ltooth", (0.09 * s, -0.27, 0.03), (0.018, 0.018, 0.04), m=white, parent=self.jaw, vertices=8)
        self.ant = empty("r_ant", (0.13, 0.08, 0.38), H)
        prim("cylinder", "r_antrod", (0, 0, 0.14), (0.012, 0.012, 0.14), m=dark, parent=self.ant, vertices=8)
        prim("uv_sphere", "r_antball", (0, 0, 0.3), (0.04, 0.04, 0.04), m=self.antm, parent=self.ant, segments=12, ring_count=8)
        self.mouthp = empty("r_mouth", (0, -0.52, 0.06), H)   # where the paper is bitten
        self.chest = empty("r_chest", (0, -0.3, 0.45), B)
        # sparks pool
        self.sparks = [prim("uv_sphere", "r_spark", (0, 0, -50), (1, 1, 1), m=self.sparkm, parent=R, segments=6, ring_count=4) for _ in range(28)]
        self.parts = [o for o in O if o.name.startswith("r_") and o.type in ("MESH", "CURVE", "EMPTY")]
        self.base = {o.name: (o.location.copy(), o.rotation_euler.copy(), o.scale.copy()) for o in self.parts}
        self.spark_events = []

    def reset(self):
        for o in self.parts:
            l, r, s = self.base[o.name]; o.location = l.copy(); o.rotation_euler = r.copy(); o.scale = s.copy()
        for s in self.sparks: s.location = (0, 0, -50)

    def wires_show(self, on, t=0.0, swing=0.0):
        for w, tip, wx, i in self.wires:
            w.hide_render = tip.hide_render = not on
            if not on: continue
            sw = swing * math.sin(t * 0.35 + i * 1.7); L = 0.42 + 0.07 * (i % 2)
            end = (wx + sw * 0.6 + 0.05 * (i - 1.5), -0.42 - 0.05 * abs(sw), 0.4 - L)
            set_curve(w, [(wx, -0.27, 0.48), (wx * 1.1, -0.36, 0.38), (wx + sw * 0.3, -0.42, 0.18), end])
            tip.location = (end[0], end[1], end[2] - 0.02)

    def pose(self, yaw=-23, x=0, z=0, tilt=(0, 0), lean=(0, 0, 0), bz=0.0, head=(0, 0, 0), jaw=0.0, legs=(0, 0),
             arms=((0, 0, 0), (0, 0, 0)), tail=(0, 0), hatch=0.0, eyes=1.0, ant=1.0, antdroop=0.0, wires=None):
        self.reset()
        R = self.rig; R.location = (x, 0, z); R.rotation_euler = (math.radians(tilt[0]), math.radians(tilt[1]), math.radians(yaw))
        self.body.rotation_euler = lean; self.body.location.z += bz
        self.head.rotation_euler = head; self.jaw.rotation_euler.x = math.radians(jaw)
        for s, a in zip((1, -1), legs): self.hip[s].rotation_euler.x = a
        for s, a in zip((1, -1), arms): self.sh[s].rotation_euler = a
        ph, amp = tail
        for k, t in enumerate(self.tail): t.rotation_euler.z = amp * math.sin(ph - k * 0.6)
        self.hinge.rotation_euler.x = math.radians(hatch)
        emit_set(self.eyem, 9.0 * eyes); emit_set(self.antm, 6.0 * ant)
        self.ant.rotation_euler.x = math.radians(antdroop)
        self.wires_show(wires is not None, *(wires or (0, 0)))

    def burst(self, f0, n, speed=1.6, seed=0, src=None):
        r = random.Random(seed)
        for _ in range(n):
            v = Vector((r.uniform(-0.6, 0.6), r.uniform(-1.0, -0.3), r.uniform(0.2, 1.0))).normalized() * speed * r.uniform(0.5, 1.1)
            self.spark_events.append((f0 + r.uniform(0, 1.5), v, src or self.emitter, r.uniform(5, 9)))

    def sparks_at(self, f):
        bpy.context.view_layer.update()
        inv = self.rig.matrix_world.inverted(); i = 0
        for f0, v, src, life in self.spark_events:
            t = f - f0
            if t < 0 or t > life or i >= len(self.sparks): continue
            dt = t / 30; p0 = inv @ src.matrix_world.translation
            vel = v + Vector((0, 0, -9.8 * dt)); pos = p0 + v * dt + Vector((0, 0, -4.9 * dt * dt))
            s = self.sparks[i]; i += 1; s.location = pos
            s.rotation_euler = vel.to_track_quat("Z", "Y").to_euler(); k = 1 - t / life
            s.scale = (0.012 * k + 0.004, 0.012 * k + 0.004, 0.02 + 0.05 * k)
