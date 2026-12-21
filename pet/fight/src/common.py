# Shared setup for the Stash vs robot-wolf fight scene.
# Loaded by the shot scripts:  blender -b ../stash-v4.blend --python shots.py -- <shot> [preview]
import bpy, bmesh, math, os, json, random
from mathutils import Vector, Matrix, Euler
from bpy_extras.object_utils import world_to_camera_view

O = bpy.data.objects; sc = bpy.context.scene
HERE = os.path.dirname(os.path.abspath(__file__))

def setup_render(preview):
    sc.render.engine = os.environ.get("ENGINE", "CYCLES")
    if sc.render.engine != "CYCLES":
        sc.eevee.taa_render_samples = 16 if preview else 48
    p = bpy.context.preferences.addons["cycles"].preferences
    try:
        p.compute_device_type = "METAL"; p.get_devices()
        for d in p.devices: d.use = True
        sc.cycles.device = "GPU"
    except Exception: pass
    sc.render.film_transparent = True
    sc.render.resolution_x = sc.render.resolution_y = 360
    sc.render.resolution_percentage = 50 if preview else 100
    sc.render.image_settings.file_format = "PNG"; sc.render.image_settings.color_mode = "RGBA"
    sc.cycles.samples = 6 if preview else 16
    sc.cycles.use_denoising = True
    sc.cycles.use_adaptive_sampling = True
    if "Plane" in O: O["Plane"].hide_render = True
    cam = O["Camera"]; cam.location = (3.4, -6.4, 2.0)
    cam.rotation_euler = (Vector((0, -0.1, 1.42)) - cam.location).to_track_quat("-Z", "Y").to_euler(); cam.data.lens = 44
    return cam

def mat(name, col, metal=0.0, rough=0.4, emit=0.0, alpha=1.0, ecol=None):
    m = bpy.data.materials.new(name); m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*col, 1); b.inputs["Metallic"].default_value = metal
    b.inputs["Roughness"].default_value = rough; b.inputs["Alpha"].default_value = alpha
    if emit:
        b.inputs["Emission Color"].default_value = (*(ecol or col), 1); b.inputs["Emission Strength"].default_value = emit
    return m

def emit_set(m, s): m.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"].default_value = s

def link(o, parent=None):
    sc.collection.objects.link(o)
    if parent: o.parent = parent
    return o

def empty(name, loc=(0, 0, 0), parent=None):
    e = bpy.data.objects.new(name, None); link(e, parent); e.location = loc; return e

def reparent(o, p):
    mw = o.matrix_world.copy(); o.parent = p; o.matrix_parent_inverse = p.matrix_world.inverted() @ Matrix.Identity(4)
    bpy.context.view_layer.update(); o.matrix_world = mw

def prim(kind, name, loc, scale=(1, 1, 1), rot=(0, 0, 0), m=None, parent=None, bevel=0.0, smooth=True, **kw):
    getattr(bpy.ops.mesh, "primitive_%s_add" % kind)(location=(0, 0, 0), **kw)
    o = bpy.context.active_object; o.name = name
    if parent: bpy.context.collection.objects.unlink(o) if False else None
    o.scale = scale; o.rotation_euler = rot
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    if bevel:
        md = o.modifiers.new("bv", "BEVEL"); md.width = bevel; md.segments = 3
    if smooth:
        try: bpy.ops.object.shade_smooth_by_angle()
        except Exception: bpy.ops.object.shade_smooth()
    if m: o.data.materials.append(m)
    o.location = loc
    if parent: o.parent = parent
    return o

def curve(name, pts, depth, m, parent=None, res=8):
    cu = bpy.data.curves.new(name, "CURVE"); cu.dimensions = "3D"; cu.bevel_depth = depth; cu.bevel_resolution = 3
    cu.resolution_u = res; sp = cu.splines.new("BEZIER"); sp.bezier_points.add(len(pts) - 1)
    for bp, p in zip(sp.bezier_points, pts):
        bp.co = p; bp.handle_left_type = bp.handle_right_type = "AUTO"
    o = bpy.data.objects.new(name, cu); cu.materials.append(m); link(o, parent); return o

def set_curve(o, pts):
    for bp, p in zip(o.data.splines[0].bezier_points, pts):
        bp.co = p; bp.handle_left_type = bp.handle_right_type = "AUTO"

def anchor(cam, obj, local=(0, 0, 0)):
    bpy.context.view_layer.update()
    v = world_to_camera_view(sc, cam, obj.matrix_world @ Vector(local)); return [round(v.x, 4), round(v.y, 4)]

def render(path):
    bpy.context.view_layer.update(); sc.render.filepath = path; bpy.ops.render.render(write_still=True)

def jitter(seed): r = random.Random(seed); return lambda a=1.0: r.uniform(-a, a)
