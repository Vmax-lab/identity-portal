# Drafts of the four subjects, modelled and lit. Blender as a library; at most two cores.
import bpy, bmesh, math, os, sys, numpy as np
from mathutils import Vector, Matrix, Euler
RAD = math.pi / 180


def lin(c):
    c = np.asarray(c, float) / 255
    return tuple(np.where(c <= .04045, c / 12.92, ((c + .055) / 1.055) ** 2.4))


def start(w, h, spp=96):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = bpy.context.scene
    s.render.engine = 'CYCLES'
    s.cycles.device = 'CPU'
    s.render.threads_mode, s.render.threads = 'FIXED', 2
    s.cycles.samples, s.cycles.use_denoising, s.cycles.use_adaptive_sampling = spp, True, True
    s.cycles.max_bounces, s.cycles.transparent_max_bounces, s.cycles.sample_clamp_indirect = 8, 16, 6
    s.render.film_transparent = True
    s.render.resolution_x, s.render.resolution_y = w, h
    s.view_settings.view_transform = 'Standard'
    s.render.image_settings.file_format, s.render.image_settings.color_mode = 'PNG', 'RGBA'
    s.render.image_settings.color_depth = '16'
    return s


def camera(eye, look_x, z_mid, dist_w, w, h, fov_px):
    """Eye at `eye`, looking level along +y; the picture is a crop of one big frame, so the perspective is the same for all."""
    s = bpy.context.scene
    c = bpy.data.cameras.new('c')
    o = bpy.data.objects.new('c', c)
    s.collection.objects.link(o)
    o.location, o.rotation_euler = eye, (90 * RAD, 0, 0)
    d = -eye[1]
    wide = dist_w / d                      # tangent across the picture
    c.sensor_fit, c.sensor_width, c.lens = 'HORIZONTAL', 36, 36 / wide
    c.shift_x = (look_x - eye[0]) / dist_w
    c.shift_y = (z_mid - eye[2]) / dist_w
    c.clip_end = 5000
    s.camera = o
    return o


def sky(strength=1.0, warm_at=20, warm=1.0):
    """The morning as light: warm low behind (at warm_at degrees to the right of straight ahead), cool and dim elsewhere."""
    W, H = 512, 256
    az = (np.arange(W) + .5) / W * 360 - 180
    el = 90 - (np.arange(H) + .5) / H * 180
    A, E = np.meshgrid(az, el)
    d = np.abs((A - warm_at + 180) % 360 - 180)
    near = np.exp(-(d / 34) ** 2)
    up = np.maximum(E, 0)
    cool = np.array(lin((58, 70, 104)))[None, None] * np.exp(-up / 55)[..., None] * .9 + np.array(lin((20, 26, 46)))
    hot = np.array(lin((255, 172, 112)))[None, None] * np.exp(-(up / 15) ** 1.1)[..., None] * 2.6 * warm + np.array(lin((120, 92, 112)))[None, None] * np.exp(-up / 26)[..., None]
    c = cool + hot * near[..., None]
    c = np.where((E < 0)[..., None], np.array(lin((9, 12, 20))), c)
    img = bpy.data.images.new('sky', W, H, float_buffer=True)
    px = np.ones((H, W, 4), np.float32)
    px[..., :3] = c
    img.pixels.foreach_set(px[::-1].ravel())
    w = bpy.data.worlds.new('w')
    bpy.context.scene.world = w
    w.use_nodes = True
    n, l = w.node_tree.nodes, w.node_tree.links
    e = n.new('ShaderNodeTexEnvironment'); e.image = img
    m = n.new('ShaderNodeMapping'); t = n.new('ShaderNodeTexCoord')
    m.inputs['Rotation'].default_value = (0, 0, 90 * RAD)      # azimuth 0 of the picture is +y
    l.new(t.outputs['Generated'], m.inputs['Vector']); l.new(m.outputs['Vector'], e.inputs['Vector'])
    b = n['Background']; b.inputs['Strength'].default_value = strength
    l.new(e.outputs['Color'], b.inputs['Color'])


def sun(az, el, energy, color=(255, 170, 112), angle=2.5):
    d = bpy.data.lights.new('sun', 'SUN'); d.energy, d.color, d.angle = energy, lin(color), angle * RAD
    o = bpy.data.objects.new('sun', d)
    # light comes from azimuth az (right of +y) and elevation el
    to = Vector((math.sin(az * RAD) * math.cos(el * RAD), math.cos(az * RAD) * math.cos(el * RAD), math.sin(el * RAD)))
    o.rotation_euler = to.to_track_quat('Z', 'Y').to_euler()
    bpy.context.scene.collection.objects.link(o)
    return o


def lamp(at, power, color, r=.12, kind='POINT', **k):
    d = bpy.data.lights.new('l', kind); d.energy, d.color = power, lin(color)
    if kind == 'POINT': d.shadow_soft_size = r
    for a, b in k.items(): setattr(d, a, b)
    o = bpy.data.objects.new('l', d); o.location = at
    bpy.context.scene.collection.objects.link(o)
    return o


def mat(name, color, rough=.7, metal=0, bump=None, spec=.4, vary=None, coat=0):
    """color in display values. bump: (scale, strength, stretch); vary: (scale, amount, stretch) darkens unevenly."""
    m = bpy.data.materials.new(name); m.use_nodes = True
    n, l = m.node_tree.nodes, m.node_tree.links
    b = n['Principled BSDF']
    b.inputs['Base Color'].default_value = (*lin(color), 1)
    b.inputs['Roughness'].default_value, b.inputs['Metallic'].default_value = rough, metal
    b.inputs['Specular IOR Level'].default_value, b.inputs['Coat Weight'].default_value = spec, coat
    tc = n.new('ShaderNodeTexCoord')
    def noise(scale, stretch, detail=6):
        mp = n.new('ShaderNodeMapping'); mp.inputs['Scale'].default_value = stretch
        t = n.new('ShaderNodeTexNoise'); t.inputs['Scale'].default_value, t.inputs['Detail'].default_value = scale, detail
        l.new(tc.outputs['Object'], mp.inputs['Vector']); l.new(mp.outputs['Vector'], t.inputs['Vector'])
        return t.outputs['Fac']
    if vary:
        r = n.new('ShaderNodeMapRange'); r.inputs['From Min'].default_value, r.inputs['From Max'].default_value = .3, .7
        r.inputs['To Min'].default_value, r.inputs['To Max'].default_value = 1 - vary[1], 1 + vary[1]
        l.new(noise(vary[0], vary[2]), r.inputs['Value'])
        x = n.new('ShaderNodeVectorMath'); x.operation = 'SCALE'; x.inputs[0].default_value = lin(color)
        l.new(r.outputs['Result'], x.inputs['Scale']); l.new(x.outputs['Vector'], b.inputs['Base Color'])
    if bump:
        u = n.new('ShaderNodeBump'); u.inputs['Strength'].default_value = bump[1]; u.inputs['Distance'].default_value = .02
        l.new(noise(bump[0], bump[2]), u.inputs['Height']); l.new(u.outputs['Normal'], b.inputs['Normal'])
    return m


def glow(name, color, strength):
    m = bpy.data.materials.new(name); m.use_nodes = True
    n, l = m.node_tree.nodes, m.node_tree.links
    e = n.new('ShaderNodeEmission'); e.inputs['Color'].default_value, e.inputs['Strength'].default_value = (*lin(color), 1), strength
    l.new(e.outputs[0], n['Material Output'].inputs['Surface'])
    return m


def cloth(name, color, through=.7, weave=None):
    """Thin stuff that lets light through: paper, linen."""
    m = bpy.data.materials.new(name); m.use_nodes = True
    n, l = m.node_tree.nodes, m.node_tree.links
    d, t, x = n.new('ShaderNodeBsdfDiffuse'), n.new('ShaderNodeBsdfTranslucent'), n.new('ShaderNodeMixShader')
    for s in (d, t): s.inputs['Color'].default_value = (*lin(color), 1)
    x.inputs[0].default_value = through
    l.new(d.outputs[0], x.inputs[1]); l.new(t.outputs[0], x.inputs[2]); l.new(x.outputs[0], n['Material Output'].inputs['Surface'])
    return m


def mesh(name, v, f, m, smooth=False, at=(0, 0, 0)):
    me = bpy.data.meshes.new(name); me.from_pydata([tuple(map(float, p)) for p in v], [], [tuple(map(int, q)) for q in f]); me.update()
    if smooth: me.polygons.foreach_set('use_smooth', np.ones(len(me.polygons), bool))
    if m: me.materials.append(m)
    o = bpy.data.objects.new(name, me); o.location = at
    bpy.context.scene.collection.objects.link(o)
    return o


def box(a, b, m, bevel=.006, rot=None, about=None):
    """A beam from corner a to corner b."""
    a, b = np.minimum(a, b), np.maximum(a, b)
    c, h = (a + b) / 2, (b - a) / 2
    v = [(sx * h[0], sy * h[1], sz * h[2]) for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]
    f = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    o = mesh('box', v, f, m); o.location = c
    if rot: o.rotation_euler = rot
    if bevel:
        k = o.modifiers.new('b', 'BEVEL'); k.width, k.segments = min(bevel, .3 * min(h)), 2
    return o


def tube(a, b, r, m, n=12):
    a, b = Vector(a), Vector(b); d = b - a
    bpy.ops.mesh.primitive_cylinder_add(vertices=n, radius=r, depth=d.length, location=(a + b) / 2, rotation=d.to_track_quat('Z', 'Y').to_euler())
    o = bpy.context.object; o.data.materials.append(m); o.data.polygons.foreach_set('use_smooth', np.ones(len(o.data.polygons), bool))
    return o


def ball(at, r, m, scale=(1, 1, 1), rot=(0, 0, 0), sub=3):
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=sub, radius=r, location=at, rotation=rot, scale=scale)
    o = bpy.context.object; o.data.materials.append(m); o.data.polygons.foreach_set('use_smooth', np.ones(len(o.data.polygons), bool))
    return o


def grid(fx, us, vs, m, name='g', smooth=True):
    """A surface from a function of two parameters."""
    U, V = np.meshgrid(us, vs)
    p = fx(U, V)
    nu, nv = len(us), len(vs)
    i = np.arange(nv - 1)[:, None] * nu + np.arange(nu - 1)[None]
    f = np.stack([i, i + 1, i + nu + 1, i + nu], -1).reshape(-1, 4)
    me = bpy.data.meshes.new(name)
    me.vertices.add(nu * nv); me.vertices.foreach_set('co', np.stack(p, -1).reshape(-1, 3).astype(np.float32).ravel())
    me.loops.add(f.size); me.loops.foreach_set('vertex_index', f.ravel().astype(np.int32))
    me.polygons.add(len(f)); me.polygons.foreach_set('loop_start', np.arange(0, f.size, 4, dtype=np.int32)); me.polygons.foreach_set('loop_total', np.full(len(f), 4, np.int32))
    me.update(); me.validate()
    if smooth: me.polygons.foreach_set('use_smooth', np.ones(len(me.polygons), bool))
    me.materials.append(m)
    o = bpy.data.objects.new(name, me); bpy.context.scene.collection.objects.link(o)
    return o


def field(x0, x1, y0, y1, blades, seed=1, tall=.16, clear=None):
    """Dark ground with short dry grass that catches the light from behind. clear(x, y) -> 0 where nothing grows."""
    r = np.random.default_rng(seed)
    soil = mat('soil', (20, 20, 24), .95, bump=(3.5, .6, (1, 1, 1)))
    bump = lambda x, y: .05 * np.sin(x * .9 + 1.3) * np.sin(y * .7) + .03 * np.sin(x * 2.3 + y * 1.7)
    grid(lambda u, v: (u, v, bump(u, v)), np.linspace(x0, x1, 180), np.linspace(y0, y1, 180), soil, 'soil')
    x, y = r.uniform(x0, x1, blades), r.uniform(y0, y1, blades)
    keep = np.ones(blades) if clear is None else clear(x, y)
    ok = r.random(blades) < keep; x, y = x[ok], y[ok]; n = len(x)
    h = tall * (.45 + r.random(n) ** 1.6 * 1.2) * (.7 + .5 * np.sin(x * 1.7) * np.sin(y * 1.1))
    a = r.uniform(0, 2 * np.pi, n); w = .006 + .006 * r.random(n)
    lx, ly = r.normal(0, .35, n) * h, r.normal(0, .35, n) * h
    z = bump(x, y) - .01
    base = np.stack([x, y, z], -1); side = np.stack([np.cos(a) * w, np.sin(a) * w, 0 * a], -1)
    mid = base + np.stack([lx * .35, ly * .35, h * .6], -1); tip = base + np.stack([lx, ly, h], -1)
    v = np.stack([base - side, base + side, mid + side * .7, mid - side * .7, tip], 1).reshape(-1, 3).astype(np.float32)
    k = np.arange(n)[:, None] * 5
    quad, tri = k + np.array([[0, 1, 2, 3]]), k + np.array([[3, 2, 4]])
    idx = np.concatenate([np.concatenate([quad, tri], 1)]).ravel().astype(np.int32)
    me = bpy.data.meshes.new('grass'); me.vertices.add(len(v)); me.vertices.foreach_set('co', v.ravel())
    me.loops.add(len(idx)); me.loops.foreach_set('vertex_index', idx)
    me.polygons.add(2 * n); tot = np.tile([4, 3], n).astype(np.int32)
    me.polygons.foreach_set('loop_start', np.concatenate([[0], np.cumsum(tot)[:-1]]).astype(np.int32)); me.polygons.foreach_set('loop_total', tot)
    me.update(); me.validate()
    me.materials.append(cloth('grass', (56, 54, 48), .45))
    o = bpy.data.objects.new('grass', me); bpy.context.scene.collection.objects.link(o)
    return bump


def shoot(path):
    s = bpy.context.scene; s.render.filepath = path
    bpy.ops.render.render(write_still=True)
