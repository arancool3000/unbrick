# Stash rig for the fight: shades, toy water blaster, shoulder/hip/head pivots and pose().
from common import *

class Stash:
    def __init__(self):
        for o in O:
            if o.name.startswith("Cube"): o.hide_render = True; o.hide_viewport = True
        self.rig = empty("s_rig"); self.upper = empty("s_upper", (0, 0, 0.55), self.rig)
        self.headp = empty("s_head", (0, -0.1, 1.75), self.upper)
        self.sh = {s: empty("s_sh" + s, (0.36 * k, -0.42, 1.48), self.upper) for s, k in (("1", 1), ("-1", -1))}
        bpy.context.view_layer.update()
        HEAD = ("head", "muzzle", "nose", "cheekL", "cheekR", "eye1", "eye-1", "ring1", "ring-1", "glint1", "glint-1", "glint21",
                "glint2-1", "ear1", "ear-1", "tuft1", "tuft-1", "tongue", "smile", "philtrum", "cowlick") + tuple(
                f"wh{a}{b}" for a in ("", "-") for b in ("10", "11", "12"))
        for o in list(O):
            if o.type not in ("MESH", "CURVE") or o.name == "Plane" or o.name.startswith("Cube") or o.parent: continue
            n = o.name
            if n in HEAD: reparent(o, self.headp)
            elif n.startswith(("foot", "thigh")): reparent(o, self.rig)
            elif n in ("arm1", "hand1"): reparent(o, self.sh["1"])
            elif n in ("arm-1", "hand-1"): reparent(o, self.sh["-1"])
            else: reparent(o, self.upper)
        self.build_shades(); self.build_gun()
        self.parts = [o for o in O if o.type in ("MESH", "CURVE", "EMPTY") and o.name != "Plane" and self.mine(o)]
        self.base = {o.name: (o.location.copy(), o.rotation_euler.copy(), o.scale.copy()) for o in self.parts}
        self.smile0 = [bp.co.copy() for bp in O["smile"].data.splines[0].bezier_points]
        self.gun_on_hand = False

    def mine(self, o):
        while o.parent: o = o.parent
        return o == self.rig

    # ---- accessories ----------------------------------------------------------------------------------------
    def build_shades(self):
        gold = mat("shade_gold", (1.0, 0.62, 0.18), metal=1.0, rough=0.18)
        red = mat("shade_red", (0.75, 0.05, 0.03), metal=0.7, rough=0.25)
        lens = mat("shade_lens", (0.35, 0.05, 0.02), rough=0.03, alpha=0.82)
        lens.node_tree.nodes["Principled BSDF"].inputs["Coat Weight"].default_value = 1.0
        self.shade_parts = []
        for side in (1, -1):
            cx, cz = 0.245 * side, 2.17
            ring = []
            for i in range(40):
                t = i / 40 * 2 * math.pi; s, c = math.sin(t), math.cos(t)
                x = 0.175 * c + (0.03 * -s * side if s < 0 else 0)     # aviator teardrop: lower-outer corner drops out
                z = 0.13 * s if s > 0 else 0.175 * s
                X = cx + x; Y = -0.865 + 0.42 * abs(X) - 0.6 * x * x
                ring.append((X, Y, cz + z))
            me = bpy.data.meshes.new("lens"); bm = bmesh.new()
            vs = [bm.verts.new(p) for p in ring]; bm.faces.new(vs); bm.to_mesh(me)
            lo = bpy.data.objects.new("lens%d" % side, me); link(lo); me.materials.append(lens)
            sd = lo.modifiers.new("s", "SOLIDIFY"); sd.thickness = 0.012
            pts = ring[::2]
            cu = bpy.data.curves.new("rim", "CURVE"); cu.dimensions = "3D"; cu.bevel_depth = 0.014; cu.bevel_resolution = 3
            sp = cu.splines.new("POLY"); sp.points.add(len(pts) - 1); sp.use_cyclic_u = True
            for p, q in zip(sp.points, pts): p.co = (q[0], q[1] - 0.004, q[2], 1)
            rim = bpy.data.objects.new("rim%d" % side, cu); cu.materials.append(gold); link(rim)
            ox = cx + 0.175 * side
            arm = curve("temple%d" % side, [(ox, -0.865 + 0.42 * abs(ox) - 0.02, cz + 0.06), (0.5 * side, -0.45, cz + 0.08),
                                            (0.6 * side, -0.05, cz + 0.02)], 0.016, red)
            self.shade_parts += [lo, rim, arm]
        b1 = curve("bridge", [(-0.075, -0.84, 2.27), (0, -0.855, 2.29), (0.075, -0.84, 2.27)], 0.013, gold)
        b2 = curve("brow", [(-0.4, -0.7, 2.31), (-0.2, -0.81, 2.32), (0, -0.83, 2.33), (0.2, -0.81, 2.32), (0.4, -0.7, 2.31)], 0.017, red)
        self.shade_parts += [b1, b2]
        for o in self.shade_parts: reparent(o, self.headp)

    def build_gun(self):
        # hold pose first, then build the blaster between the hands
        self.sh["1"].rotation_euler = (math.radians(-38), 0, math.radians(3))
        self.sh["-1"].rotation_euler = (math.radians(-38), 0, math.radians(-3))
        bpy.context.view_layer.update()
        inv = self.upper.matrix_world.inverted()
        h1 = inv @ O["hand1"].matrix_world.translation; h2 = inv @ O["hand-1"].matrix_world.translation
        print("HANDS", h1, h2)
        cy, cz = (h1.y + h2.y) / 2, (h1.z + h2.z) / 2
        hw = abs(h1.x) - 0.085
        self.gunp = empty("s_gun", (0, cy, cz), self.upper)
        green = mat("gun_green", (0.25, 0.85, 0.08), rough=0.35); orange = mat("gun_orange", (1.0, 0.42, 0.02), rough=0.3)
        tank = mat("gun_tank", (0.15, 0.5, 1.0), rough=0.05, alpha=0.55); yel = mat("gun_yel", (1.0, 0.85, 0.05), rough=0.3)
        g = self.gunp
        prim("cube", "gun_body", (0, -0.08, 0.0), (hw, 0.36, 0.11), m=green, parent=g, bevel=0.04)
        prim("cylinder", "gun_tank", (0, -0.02, 0.21), (0.13, 0.13, 0.2), (math.pi / 2, 0, 0), m=tank, parent=g, vertices=24)
        for yy in (-0.22, 0.18):
            prim("cylinder", "gun_cap", (0, yy, 0.21), (0.135, 0.135, 0.025), (math.pi / 2, 0, 0), m=orange, parent=g, vertices=24)
        prim("cylinder", "gun_barrel", (0, -0.52, 0.03), (0.065, 0.065, 0.12), (math.pi / 2, 0, 0), m=orange, parent=g, vertices=20)
        prim("cylinder", "gun_tip", (0, -0.65, 0.03), (0.05, 0.05, 0.03), (math.pi / 2, 0, 0), m=yel, parent=g, vertices=16)
        self.pump = prim("cylinder", "gun_pump", (0, -0.3, -0.12), (0.08, 0.08, 0.14), (math.pi / 2, 0, 0), m=orange, parent=g, vertices=20)
        prim("cube", "gun_grip", (0, 0.2, -0.14), (hw * 0.8, 0.06, 0.12), (math.radians(-18), 0, 0), m=orange, parent=g, bevel=0.03)
        prim("cube", "gun_stripe", (0, -0.1, 0.0), (hw + 0.005, 0.03, 0.06), m=yel, parent=g)
        self.nozzle = empty("s_nozzle", (0, -0.69, 0.03), g); g.scale = (1, 1.3, 1.3)
        self.chest = empty("s_chest", (0, -0.45, 1.55), self.upper)
        self.sh["1"].rotation_euler = self.sh["-1"].rotation_euler = (0, 0, 0)

    # ---- posing -----------------------------------------------------------------------------------------------
    def reset(self):
        for o in self.parts:
            l, r, s = self.base[o.name]; o.location = l.copy(); o.rotation_euler = r.copy(); o.scale = s.copy()
        self.smile(0)

    def smile(self, k):
        big = [Vector((-0.175, -0.855, 1.875)), Vector((-0.075, -0.935, 1.76)), Vector((0.075, -0.935, 1.76)), Vector((0.175, -0.855, 1.875))]
        set_curve(O["smile"], [a.lerp(b, k) for a, b in zip(self.smile0, big)])
        O["smile"].data.bevel_depth = 0.012 + 0.008 * k
        O["tongue"].location.z += 0.015 * k

    def hold(self, sh1=(0, 0, 0), sh2=(0, 0, 0)):
        self.sh["1"].rotation_euler = (math.radians(-38 + sh1[0]), math.radians(sh1[1]), math.radians(3 + sh1[2]))
        self.sh["-1"].rotation_euler = (math.radians(-38 + sh2[0]), math.radians(sh2[1]), math.radians(-3 + sh2[2]))

    def gun_to_hand(self):
        """the blaster leaves the two-handed grip and is carried by hand1 (for the dance)."""
        if self.gun_on_hand: return
        self.reset(); self.hold(); bpy.context.view_layer.update()
        reparent(self.gunp, self.sh["1"]); self.base["s_gun"] = (self.gunp.location.copy(), self.gunp.rotation_euler.copy(), self.gunp.scale.copy())
        self.gun_on_hand = True

    def pose(self, yaw=80, x=0, z=0, up=(0, 0, 0), upl=(0, 0, 0), head=(0, 0, 0), feet=((0, 0, 0), (0, 0, 0)),
             tail=(0, 0), ears=0.0, squint=0.0, smile=0.0, recoil=0.0, pump=0.0, gun=True, sh=None, sq=0.0, gunrot=(0, 0, 0)):
        self.reset()
        self.rig.location = (x, 0, z); self.rig.rotation_euler = (0, 0, math.radians(yaw))
        u = self.upper; u.rotation_euler = up; u.location = Vector((0, 0, 0.55)) + Vector(upl)
        self.headp.rotation_euler = head
        for (dy, dz, rx), s in zip(feet, ("1", "-1")):
            f, t = O["foot" + s], O["thigh" + s]
            f.location.y += dy; f.location.z += dz; f.rotation_euler.x += rx
            t.location.y += dy * 0.45; t.location.z += dz * 0.45
        ph, amp = tail
        for k in range(7):
            o = O["tail%d" % k]; w = k / 6
            o.location.x += amp * w * w * math.sin(ph - k * 0.55); o.location.z += amp * 0.3 * w * math.cos(ph - k * 0.55)
        for s, sg in (("1", 1), ("-1", -1)):
            O["ear" + s].rotation_euler.y += ears * sg; O["tuft" + s].location.x += ears * 0.2 * sg
        if squint:
            for e in ("eye1", "eye-1", "ring1", "ring-1"): O[e].scale.z *= 1 - 0.6 * squint
            for e in ("glint1", "glint-1", "glint21", "glint2-1"): O[e].scale.z *= 1 - 0.8 * squint
            for e in ("cheekL", "cheekR"): O[e].location.z += 0.04 * squint
        self.smile(smile)
        for n in ("head", "muzzle", "cheekL", "cheekR"):          # stretchy face (stash-v5 shape keys)
            sk = O[n].data.shape_keys
            if sk and "Stretch" in sk.key_blocks:
                sk.key_blocks["Stretch"].value = max(0.0, sq); sk.key_blocks["Squash"].value = max(0.0, -sq)
        if sh: self.sh['1'].rotation_euler, self.sh['-1'].rotation_euler = sh
        elif not self.gun_on_hand: self.hold()
        self.gunp.rotation_euler = gunrot; self.gunp.location.y += recoil * 0.06; self.pump.location.y += pump * 0.12
        for o in self.gunp.children_recursive + [self.gunp]:
            if o.type == "MESH": o.hide_render = not gun
