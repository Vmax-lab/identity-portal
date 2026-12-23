# Mission: a small wooden house at dawn, its paper doors lit from inside, people sitting together behind them.
# The two middle doors meet at x = 0; the knot that ties them is a layer of its own (knot.py), not in this picture.
from kit import *
w, h, spp, out = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
start(w, h, spp)
wood = mat('wood', (58, 42, 34), .62, bump=(9, .5, (1, 1, .12)), vary=(5, .35, (1, 1, .1)))
lat = mat('lattice', (52, 36, 28), .6)
dark = mat('dark', (34, 28, 28), .7, bump=(12, .4, (.12, 1, 1)), vary=(4, .3, (.12, 1, 1)))
tile = mat('tile', (52, 56, 66), .42, spec=.55, bump=(26, .25, (1, 1, 1)), vary=(2.5, .25, (1, 1, 1)))
stone = mat('stone', (84, 82, 82), .8, bump=(14, .8, (1, 1, 1)), vary=(6, .25, (1, 1, 1)))
paper = cloth('paper', (250, 240, 222), .82)
body = mat('people', (18, 14, 14), .9)
straw = mat('floor', (150, 128, 88), .9)
board = mat('board', (66, 50, 42), .7, bump=(8, .5, (1, 1, .1)), vary=(4, .4, (1, 1, .12)))
wall = mat('plaster', (176, 158, 134), .95, bump=(30, .2, (1, 1, 1)))
F, L, R, D = .46, -3.0, 3.0, 3.5          # floor height, left, right, depth
T = F + 1.86                               # top of the screens
# floor, veranda, foundation stones
box((L, 0, F - .10), (R, D, F), straw)
for i in range(6):
    box((L - .12, -1.05 + i * .172, F - .07), (R + .12, -1.05 + i * .172 + .163, F - .015), wood, .004)
box((L - .12, -1.07, F - .20), (R + .12, -1.01, F - .06), dark)
for x in (L, -1.9, 1.9, R):
    box((x - .055, -.98, .06), (x + .055, -.87, 2.42), wood, .01)
    box((x - .14, -1.07, -.05), (x + .14, -.78, .08), stone, .03)
box((L - .3, -.99, 2.36), (R + .3, -.86, 2.50), dark, .01)
box((L, -.02, .02), (R, .06, F - .08), dark)
# back and side walls keep the light in
box((L, D, 0), (R, D + .1, 2.6), wall, 0)
for x, k in ((L, -1), (R, 1)):
    box((x - .05, 0, F - .1), (x + .05, D, 2.6), dark, 0)
    for i in range(18): box((x + k * .05, i * D / 18 + .004, .12), (x + k * (.075 + .008 * (i % 2)), (i + 1) * D / 18 - .004, 2.62), board, .006)
    for y in (0, D / 2, D): box((x + k * .05, y - .07, 0), (x + k * .12, y + .07, 2.62), wood, .01)
    for z in (.16, 1.42, 2.55): box((x + k * .05, 0, z - .06), (x + k * .11, D, z + .06), wood, .008)
box((L, 0, 2.58), (R, D, 2.64), wood, 0)
# posts and rails of the front
P = [L, -1.5, 1.5, R]
for x in (L, R): box((x - .06, -.05, F), (x + .06, .07, 2.6), wood, .008)
for x in (-1.5, 1.5): box((x - .05, -.045, T + .04), (x + .05, .06, 2.6), wood, .008)
box((L, -.045, T), (R, .06, T + .085), wood); box((L, -.045, F), (R, .06, F + .05), wood); box((L, -.045, 2.50), (R, .06, 2.62), wood)
# transom lattice over everything
def panel(x0, x1, z0, z1, y, nx, nz, fr=.042, k=.017, foot=0):
    box((x0, y - .016, z0), (x0 + fr, y + .016, z1), lat, .002); box((x1 - fr, y - .016, z0), (x1, y + .016, z1), lat, .002)
    box((x0, y - .016, z1 - fr), (x1, y + .016, z1), lat, .002); box((x0, y - .016, z0), (x1, y + .016, z0 + fr + foot), lat, .002)
    a, b, c, d = x0 + fr, x1 - fr, z0 + fr + foot, z1 - fr
    for i in range(1, nx): x = a + (b - a) * i / nx; box((x - k / 2, y - .012, c), (x + k / 2, y + .004, d), lat, 0)
    for i in range(1, nz): z = c + (d - c) * i / nz; box((a, y - .012, z - k / 2), (b, y + .004, z + k / 2), lat, 0)
    mesh('paper', [(a, y + .006, c), (b, y + .006, c), (b, y + .006, d), (a, y + .006, d)], [(0, 1, 2, 3)], paper)
for i, n in ((0, 6), (1, 12), (2, 6)): panel(P[i] + .06, P[i + 1] - .06, T + .085, 2.50, .02, n, 1, .03)
for x0, x1, y in ((L + .06, -1.44, .036), (-1.47, 0, 0), (0, 1.47, 0), (1.44, R - .06, .036)): panel(x0, x1, F + .05, T, y, 5, 6, foot=.20, k=.020)
# people round a low table: their shadows (people.py), just behind the paper
def shadows(path, y=.10, up=.045):
    m = bpy.data.materials.new('shadows'); m.use_nodes = True; n, l = m.node_tree.nodes, m.node_tree.links
    t, d, c, x = n.new('ShaderNodeTexImage'), n.new('ShaderNodeBsdfDiffuse'), n.new('ShaderNodeBsdfTransparent'), n.new('ShaderNodeMixShader')
    t.image = bpy.data.images.load(path); t.image.colorspace_settings.name = 'Non-Color'; t.extension = 'CLIP'; d.inputs['Color'].default_value = (*lin((40, 26, 20)), 1)
    l.new(t.outputs['Color'], x.inputs[0]); l.new(c.outputs[0], x.inputs[1]); l.new(d.outputs[0], x.inputs[2]); l.new(x.outputs[0], n['Material Output'].inputs['Surface'])
    z = F + up; o = mesh('shadows', [(L, y, z), (R, y, z), (R, y, z + 1.9), (L, y, z + 1.9)], [(0, 1, 2, 3)], m); o.data.uv_layers.new()
    o.data.uv_layers[0].data.foreach_set('uv', [0, 0, 1, 0, 1, 1, 0, 1])
shadows(os.path.join(os.path.dirname(os.path.abspath(out)), 'people.png'))
# light inside: a paper lantern hung behind them, a little one in the hall
lamp((0, 2.45, F + 1.06), 290, (255, 192, 120), .08)
lamp((0, 2.2, 2.35), 14, (255, 190, 120), .3)
# roof: tiles in rows, two slopes, a ridge
ov, sl, ez = 1.45, 27 * RAD, 2.56
ry = D / 2; run = ry + ov + .15; rz = ez + run * math.tan(sl)
xs = np.arange(L - .85, R + .8501, .022)
per, row = .245, .27
def slope(sign):
    def f(u, v):
        t = v / math.cos(sl)
        wave = np.abs(np.sin(u / per * np.pi)) ** .7 * .07
        step = .028 * (1 - (t / row) % 1)
        lift = .10 * np.exp(-(run - v) / .55) * 0 + wave + step + .10 * np.clip((v - run + .8) / .8, 0, 1) ** 2
        n = (-math.sin(sl), math.cos(sl))
        return u, ry + sign * (v + 0) + 0 * u, rz - v * math.tan(sl) + lift * 1.1
    return f
vs = np.arange(0, run + .001, .022)
grid(slope(-1), xs, vs, tile, 'roof'); grid(slope(1), xs, vs[::2], tile, 'roof2')
for sign in (-1, 1):                                                         # under side, rafters
    o = grid(lambda u, v: (u, ry + sign * v, rz - v * math.tan(sl) - .06 + .10 * np.clip((v - run + .8) / .8, 0, 1) ** 2), np.linspace(L - .85, R + .85, 3), np.linspace(0, run, 24), wood)
for x in np.arange(L - .75, R + .8, .30):
    a, b = Vector((x, -1.0, ez + (run - (ry + 1.0)) * math.tan(sl) - .03)), Vector((x, ry - run + .05, ez + .0 + .03))
    tube(a, b, .028, dark, 4)
box((L - .85, ry - run - .02, ez - .055 + .09), (R + .85, ry - run + .03, ez + .10 + .01), dark, .008)
box((L - .9, ry - .13, rz - .02), (R + .9, ry + .13, rz + .20), tile, .03)
tube((L - .95, ry, rz + .24), (R + .95, ry, rz + .24), .085, tile, 16)
for x in (L - .95, R + .95): ball((x, ry, rz + .22), .17, tile, (.45, 1.0, 1.25))
for x, k in ((L, -1), (R, 1)):                                               # gables
    mesh('gable', [(x, 0, 2.6), (x, D, 2.6), (x, ry, rz - .12 - (0))], [(0, 1, 2)], board)
    for s_ in (-1, 1):
        a, b = Vector((x + k * .82, ry, rz - .02)), Vector((x + k * .82, ry + s_ * run, ez + .02)); d = b - a
        o = box((-.03, -.08, -d.length / 2), (.03, .08, d.length / 2), dark, .01); o.location = (a + b) / 2; o.rotation_euler = d.to_track_quat('Z', 'X').to_euler()
# the house stands a little turned: its bright side towards the light
bpy.context.view_layer.update()
turn = bpy.data.objects.new('turn', None); bpy.context.scene.collection.objects.link(turn)
for o in list(bpy.context.scene.objects):
    if o is not turn and o.parent is None: o.parent = turn
turn.rotation_euler = (0, 0, -21 * RAD)
have = set(bpy.context.scene.objects)
# step and stones
box((-.62, -1.62, 0), (.62, -1.14, .24), stone, .05)
r = np.random.default_rng(4)
for i in range(6):
    ball((0 + .22 * math.sin(i * 1.7) - i * .16, -2.25 - i * .74, -.02), .30, stone, (1.25 + .3 * r.random(), .85, .22), (0, 0, r.random() * 3), 3)
path = lambda x, y: np.clip(np.hypot((x - (0 - (-2.25 - y) * .2)) / .62, 0 * y) - .4, 0, 1)
for o in set(bpy.context.scene.objects) - have: o.parent = turn
c_, s_ = math.cos(21 * RAD), math.sin(21 * RAD)
def grow(x, y):
    x, y = x * c_ - y * s_, x * s_ + y * c_
    return np.where((x > L - .3) & (x < R + .3) & (y > -1.2) & (y < D + .3), 0, np.where(y < -1.1, path(x, y), 1))
field(-13, 13, -10, 9, 120000, 2, .15, grow)
sky(1.25, 24); sun(34, 7, 2.5); sun(12, 33, 2.6, (255, 178, 122), 3); lamp((-6, -14, 9), 1500, (90, 116, 176), 4)
camera((0, -40, 2.35), 0, 1.72, 10.6, w, h, 0)
import json
from bpy_extras.object_utils import world_to_camera_view as see
bpy.context.view_layer.update(); S_ = bpy.context.scene
json.dump({k: [(lambda q: (q.x * w, (1 - q.y) * h))(see(S_, S_.camera, turn.matrix_world @ Vector(p)))][0] for k, p in dict(tl=(-1.47, -.016, T), tr=(1.47, -.016, T), bl=(-1.47, -.016, F + .05), br=(1.47, -.016, F + .05)).items()}, open(out[:-4] + '.json', 'w'))
shoot(out)
