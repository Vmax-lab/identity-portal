# Emby: a cloth screen put up in the open, a projector, empty chairs. The beam itself is drawn in compose.py from the same eye.
from kit import *
w, h, spp, out = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
s = start(w, h, spp)
pole = mat('pole', (64, 50, 42), .6, bump=(9, .4, (1, 1, .1))); metal = mat('metal', (70, 74, 84), .35, .8); black = mat('black', (22, 22, 26), .5)
canvas = cloth('canvas', (44, 40, 44), .25); wood = mat('chair', (52, 40, 34), .45); rope = mat('rope', (120, 110, 100), .8); hem = mat('hem', (40, 40, 46), .8)
SW, SH, SZ, YAW, AT = 4.5, 2.53, 1.05, 27 * RAD, (1.35, 1.6)
c, q = math.cos(YAW), math.sin(YAW)
at = lambda x, y, z: (AT[0] + x * c + y * q * 1, AT[1] + x * -q * -1 + y * c, z)       # x along the screen, y behind it
# the picture: only light, uneven the way a lamp throws it
W, H = 512, 288
u, v = np.meshgrid((np.arange(W) + .5) / W, (np.arange(H) + .5) / H)
fall = np.exp(-(((u - .46) / .74) ** 2 + ((v - .50) / .80) ** 2)) * np.clip(np.minimum(np.minimum(u - .035, .965 - u) * 220, np.minimum(v - .055, .945 - v) * 130), 0, 1)
g = (np.sin(u * 5 + 1.2 * np.sin(v * 4)) * .5 + .5) * .16
px = np.ones((H, W, 4), np.float32); a, b = np.array(lin((255, 240, 220))), np.array(lin((206, 220, 255)))
px[..., :3] = (a + (b - a) * np.clip(v * .9 + g - .15, 0, 1)[..., None]) * (fall * (.86 + g))[..., None] + np.array(lin((58, 58, 70)))
img = bpy.data.images.new('p', W, H, float_buffer=True); img.pixels.foreach_set(px[::-1].ravel())
m = bpy.data.materials.new('screen'); m.use_nodes = True; n, l = m.node_tree.nodes, m.node_tree.links
t, e, uv = n.new('ShaderNodeTexImage'), n.new('ShaderNodeEmission'), n.new('ShaderNodeTexCoord'); t.image = img; e.inputs['Strength'].default_value = .66
l.new(uv.outputs['UV'], t.inputs['Vector']); l.new(t.outputs['Color'], e.inputs['Color']); l.new(e.outputs[0], n['Material Output'].inputs['Surface'])
us, vs = np.linspace(0, 1, 60), np.linspace(0, 1, 36)
def f(u, v):
    x, z = (u - .5) * SW, SZ + v * SH
    y = .10 * np.sin(np.pi * u) * np.sin(np.pi * v) + .012 * np.sin(u * 40) * (1 - np.abs(v - .5) * 1.2)
    return AT[0] + x * c + y * q, AT[1] + x * q * 1 + y * c, z
f0 = f
def f(u, v):
    x, z = (u - .5) * SW, SZ + v * SH
    y = .10 * np.sin(np.pi * u) * np.sin(np.pi * v) + .012 * np.sin(u * 40) * (1 - np.abs(v - .5) * 1.2)
    return AT[0] + x * c - y * q, AT[1] - x * q + y * c, z
o = grid(f, us, vs, m, 'screen'); me = o.data; me.uv_layers.new(); idx = np.zeros(len(me.loops), np.int32); me.loops.foreach_get('vertex_index', idx)
me.uv_layers[0].data.foreach_set('uv', np.stack([(idx % 60) / 59, (idx // 60) / 35], -1).astype(np.float32).ravel())
P = lambda x, y, z: (AT[0] + x * c - y * q, AT[1] - x * q + y * c, z)
b_ = SW / 2
back = mesh('back', [P(-b_, .02, SZ), P(b_, .02, SZ), P(b_, .02, SZ + SH), P(-b_, .02, SZ + SH)], [(0, 1, 2, 3)], hem); back.location = (0.12 * q, .16 * c, 0)
for x in (-b_ - .17, b_ + .17):
    tube(P(x, .05, -.1), P(x, .05, SZ + SH + .42), .055, pole); ball(P(x, .05, SZ + SH + .44), .075, pole)
    for k in (-1, 1): tube(P(x, .05, SZ + SH + .3), P(x + (.5 if x > 0 else -.5), k * 1.6, 0), .010, rope, 6)
tube(P(-b_ - .3, .05, SZ + SH + .20), P(b_ + .3, .05, SZ + SH + .20), .045, pole); tube(P(-b_ - .17, .05, SZ - .14), P(b_ + .17, .05, SZ - .14), .035, pole)
for i in range(13): x = -b_ + SW * i / 12; tube(P(x, .03, SZ + SH), P(x, .04, SZ + SH + .19), .009, rope, 5)
for i in range(7): x = -b_ + SW * i / 6; tube(P(x, .03, SZ), P(x, .04, SZ - .13), .009, rope, 5)
# the projector on its stand, two reels
PX, PY, PZ = -3.55, -3.0, 1.28
aim = Vector(P(0, 0, SZ + SH / 2)) - Vector((PX, PY, PZ)); ang = math.atan2(aim.y, aim.x)
e = bpy.data.objects.new('proj', None); bpy.context.scene.collection.objects.link(e); before = set(bpy.context.scene.objects)
box((-.30, -.14, -.17), (.26, .14, .17), metal, .025); tube((.26, 0, .02), (.44, 0, .02), .062, black, 20); tube((.44, 0, .02), (.455, 0, .02), .052, glow('lens', (255, 238, 210), 26), 20)
for x, z in ((-.20, .42), (.24, .44)):
    tube((x, -.035, z), (x, -.02, z), .205, metal, 40); tube((x, .02, z), (x, .035, z), .205, metal, 40); tube((x, -.02, z), (x, .02, z), .155, black, 40); tube((x, -.05, z), (x, .05, z), .03, metal, 12)
box((-.03, -.03, .15), (.03, .03, .45), metal, .005)
box((-.4, -.24, -.235), (.4, .24, -.19), wood, .006)
for o in set(bpy.context.scene.objects) - before: o.parent = e
e.location, e.rotation_euler = (PX, PY, PZ), (0, 0, ang)
for a in (.6, 2.7, 4.7): tube((PX + .1 * math.cos(a), PY + .1 * math.sin(a), PZ - .22), (PX + .5 * math.cos(a), PY + .5 * math.sin(a), 0), .024, wood, 8)
# chairs: folding frames with a sling of cloth, all looking at the screen, nobody there yet
def chair(x, y, turn):
    e = bpy.data.objects.new('chair', None); bpy.context.scene.collection.objects.link(e); before = set(bpy.context.scene.objects)
    for k in (-.29, .29):
        tube((k, -.42, .02), (k, .40, .50), .018, wood, 8); tube((k, .40, .02), (k, -.40, .98), .018, wood, 8); tube((k, -.18, .58), (k, .30, .58), .02, wood, 8)
    for y_, z in ((-.40, .98), (.38, .49), (-.30, .10)): tube((-.31, y_, z), (.31, y_, z), .018, wood, 8)
    grid(lambda u, v: (u * .27, .37 - v * .76, .485 - .20 * np.sin(np.pi * np.clip(v * 1.45, 0, 1)) + .49 * np.clip((v - .42) / .58, 0, 1) ** 1.15), np.linspace(-1, 1, 8), np.linspace(0, 1, 24), canvas)
    for o in set(bpy.context.scene.objects) - before: o.parent = e
    e.location, e.rotation_euler = (x, y, 0), (0, 0, turn)
r = np.random.default_rng(2)
for i, (x, y) in enumerate([(-1.75, -2.75), (-.72, -3.05), (.32, -3.35), (1.36, -3.7), (-1.05, -1.5), (0, -1.85), (1.05, -2.2)]):
    d = Vector(P(0, 0, 0)) - Vector((x, y, 0)); chair(x, y, math.atan2(d.y, d.x) - math.pi / 2 + r.normal(0, .10))
near = lambda x, y: np.where((np.hypot(x + .3, y + 2.6) < 2.4), .35, 1)
field(-13, 13, -10, 9, 120000, 5, .13, near)
# what the screen gives back to the ground
k = lamp(P(0, -.12, SZ + SH / 2), 46, (226, 226, 240), kind='AREA', shape='RECTANGLE', size=SW, size_y=SH); k.rotation_euler = (90 * RAD, 0, -YAW)
k.visible_camera = False
sky(1.15, -8); sun(-14, 6, 5); lamp((8, -14, 9), 480, (90, 116, 176), 4)
camera((0, -40, 2.35), -.35, 1.72, 10.6, w, h, 0)
shoot(out)
