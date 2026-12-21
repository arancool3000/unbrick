# Shared helpers for the Unbrick F1 scene renders (Blender 5, background).
import bpy, bmesh, math, os, json, mathutils
from mathutils import Vector, Matrix
from bpy_extras.object_utils import world_to_camera_view

# Unbrick brand colours (sRGB hex from the app)
BRAND = {"dark": "#1D1D1F", "orange": "#C8692E", "cream": "#F3E3CC", "light": "#E8955A", "ink": "#17191C"}

def srgb(h):
    h = h.lstrip("#"); c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = lambda v: v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    return (lin(c[0]), lin(c[1]), lin(c[2]), 1.0)

_mats = {}
def mat(name, color, rough=0.4, metal=0.0, emit=0.0, alpha=1.0, coat=0.0):
    if name in _mats: return _mats[name]
    m = bpy.data.materials.new(name); m.use_nodes = True
    b = m.node_tree.nodes.get("Principled BSDF")
    col = srgb(color) if isinstance(color, str) else color
    b.inputs["Base Color"].default_value = col
    b.inputs["Roughness"].default_value = rough; b.inputs["Metallic"].default_value = metal
    if coat and "Coat Weight" in b.inputs: b.inputs["Coat Weight"].default_value = coat
    if emit:
        b.inputs["Emission Color"].default_value = col; b.inputs["Emission Strength"].default_value = emit
    if alpha < 1: b.inputs["Alpha"].default_value = alpha
    _mats[name] = m; return m

def link(o, coll=None):
    (coll or bpy.context.scene.collection).objects.link(o); return o

def smooth(o):
    if o.type == "MESH":
        for p in o.data.polygons: p.use_smooth = True
    return o

def from_bm(name, bm, m=None, sub=0, bevel=0.0, shade=True):
    me = bpy.data.meshes.new(name); bm.to_mesh(me); bm.free()
    o = link(bpy.data.objects.new(name, me))
    if m: o.data.materials.append(m)
    if bevel:
        md = o.modifiers.new("bev", "BEVEL"); md.width = bevel; md.segments = 3; md.limit_method = "ANGLE"
    if sub:
        md = o.modifiers.new("sub", "SUBSURF"); md.levels = sub; md.render_levels = sub
    if shade: smooth(o)
    return o

def box(name, c, s, m=None, bevel=0.03, sub=0):
    bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts: v.co = Vector((v.co.x * s[0] + c[0], v.co.y * s[1] + c[1], v.co.z * s[2] + c[2]))
    return from_bm(name, bm, m, sub, bevel)

def sphere(name, c, r, m=None, seg=32, ring=16):
    bm = bmesh.new(); bmesh.ops.create_uvsphere(bm, u_segments=seg, v_segments=ring, radius=1.0)
    rr = r if isinstance(r, (tuple, list)) else (r, r, r)
    for v in bm.verts: v.co = Vector((v.co.x * rr[0] + c[0], v.co.y * rr[1] + c[1], v.co.z * rr[2] + c[2]))
    return from_bm(name, bm, m)

def cyl(name, a, b, r, m=None, seg=24, r2=None, cap=True):
    """Cylinder (or cone with r2) from point a to point b."""
    a, b = Vector(a), Vector(b); d = b - a
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=cap, segments=seg, radius1=r, radius2=r if r2 is None else r2, depth=d.length)
    q = d.to_track_quat("Z", "Y"); M = Matrix.Translation((a + b) / 2) @ q.to_matrix().to_4x4()
    bmesh.ops.transform(bm, matrix=M, verts=bm.verts)
    o = from_bm(name, bm, m); return o

def torus(name, c, R, r, m=None, axis="Z", seg=40, mseg=14):
    bm = bmesh.new()
    for i in range(seg):
        a = 2 * math.pi * i / seg
        for j in range(mseg):
            b = 2 * math.pi * j / mseg
            x = (R + r * math.cos(b)) * math.cos(a); y = (R + r * math.cos(b)) * math.sin(a); z = r * math.sin(b)
            bm.verts.new((x, y, z))
    bm.verts.ensure_lookup_table()
    for i in range(seg):
        for j in range(mseg):
            v = lambda ii, jj: bm.verts[(ii % seg) * mseg + (jj % mseg)]
            bm.faces.new((v(i, j), v(i + 1, j), v(i + 1, j + 1), v(i, j + 1)))
    R_ = {"Z": Matrix(), "X": Matrix.Rotation(math.pi / 2, 4, "Y"), "Y": Matrix.Rotation(math.pi / 2, 4, "X")}[axis]
    bmesh.ops.transform(bm, matrix=Matrix.Translation(c) @ R_, verts=bm.verts)
    return from_bm(name, bm, m)

def loft(name, secs, m=None, sub=2, axis_y=0.0):
    """Hull along X through rectangular sections (x, half_width, z_bottom, z_top[, y_centre])."""
    bm = bmesh.new(); rings = []
    for s in secs:
        x, w, zb, zt = s[:4]; yc = s[4] if len(s) > 4 else axis_y
        rings.append([bm.verts.new((x, yc - w, zb)), bm.verts.new((x, yc + w, zb)), bm.verts.new((x, yc + w, zt)), bm.verts.new((x, yc - w, zt))])
    for a, b in zip(rings, rings[1:]):
        for i in range(4): bm.faces.new((a[i], a[(i + 1) % 4], b[(i + 1) % 4], b[i]))
    bm.faces.new(rings[0][::-1]); bm.faces.new(rings[-1])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    return from_bm(name, bm, m, sub)

def empty(name, loc=(0, 0, 0), parent=None):
    e = link(bpy.data.objects.new(name, None)); e.empty_display_size = 0.2
    if parent: e.parent = parent
    bpy.context.view_layer.update()
    e.matrix_world = Matrix.Translation(Vector(loc)); bpy.context.view_layer.update()
    return e

def attach(o, p):
    """Parent o to p, keeping where o is in the world."""
    bpy.context.view_layer.update(); mw = o.matrix_world.copy()
    o.parent = p; o.matrix_parent_inverse = Matrix(); bpy.context.view_layer.update(); o.matrix_world = mw
    bpy.context.view_layer.update()

def setup_render(w, h, engine="CYCLES", samples=10):
    sc = bpy.context.scene
    sc.render.engine = engine if engine != "EEVEE" else "BLENDER_EEVEE"
    sc.render.film_transparent = True; sc.render.resolution_x = w; sc.render.resolution_y = h
    sc.render.resolution_percentage = 100
    sc.render.image_settings.file_format = "PNG"; sc.render.image_settings.color_mode = "RGBA"
    if sc.render.engine == "CYCLES":
        sc.cycles.samples = samples; sc.cycles.use_denoising = True
        try:
            prefs = bpy.context.preferences.addons["cycles"].preferences
            prefs.compute_device_type = "METAL"; prefs.get_devices()
            for d in prefs.devices: d.use = True
            sc.cycles.device = "GPU"
        except Exception as ex: print("gpu:", ex)
    else:
        try: sc.eevee.taa_render_samples = 32
        except Exception: pass
    return sc

def cam_look(cam, loc, target, lens=50):
    cam.location = loc; cam.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler(); cam.data.lens = lens

def uv(sc, cam, p):
    v = world_to_camera_view(sc, cam, Vector(p)); return [round(v.x, 4), round(v.y, 4)]

def fur(o, color, length=0.06, count=3000, children=6, radius=0.004, name=None):
    """Particle hair on o with a simple hair material (Cycles + Eevee)."""
    ps = o.modifiers.new("fur", "PARTICLE_SYSTEM").particle_system; s = ps.settings
    s.type = "HAIR"; s.count = count; s.hair_length = length; s.child_type = "INTERPOLATED" if children else "NONE"
    s.rendered_child_count = children; s.child_percent = max(1, children // 2)
    s.root_radius = radius; s.tip_radius = 0.0 if hasattr(s, "tip_radius") else 0
    try: s.radius_scale = 1.0
    except Exception: pass
    s.use_advanced_hair = True; s.normal_factor = length; s.factor_random = 0.1 * length; s.brownian_factor = 0.004
    hm = mat((name or o.name) + "_fur", color, rough=0.6)
    o.data.materials.append(hm); s.material = len(o.data.materials)
    return ps

def contact_sheet(files, out, cols=8, cell=None, bg=(64, 70, 80), label=True):
    """Build a labelled grid of PNGs (needs PIL from the system python: done in sheets.py instead)."""
    raise NotImplementedError
