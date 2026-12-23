# Tail: satellites catching the light. sat.py w h spp out which : one satellite per picture, each seen its own way.
from kit import *
w, h, spp, out, which = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5]
start(w, h, spp)
foil = mat('foil', (214, 158, 84), .28, .95, bump=(5.5, .9, (1, 1, 1)))
white = mat('white', (206, 206, 210), .45); grey = mat('grey', (120, 124, 134), .4, .7); black = mat('black', (26, 28, 34), .5)
silver = mat('silver', (200, 202, 210), .25, 1)
cell = mat('cell', (22, 34, 84), .16, .35, spec=.9, coat=.6, vary=(1.6, .35, (1, 1, 1)))
red = glow('red', (255, 90, 70), 3)
root = []
have = set()
# body: a box wrapped in foil, white radiators, instruments
box((-.95, -.95, -1.3), (.95, .95, 1.3), foil, .05)
box((-1.0, -.62, -.8), (-.94, .62, .8), white, .01); box((.94, -.62, -.8), (1.0, .62, .8), white, .01)
box((-.8, -1.02, .15), (.1, -.94, 1.05), white, .02); box((.25, -1.06, .3), (.75, -.94, .9), black, .02)
tube((.5, -1.35, .6), (.5, -1.0, .6), .17, grey, 24); tube((.5, -1.37, .6), (.5, -1.34, .6), .13, black, 24)
box((-1.02, -1.02, 1.28), (1.02, 1.02, 1.38), grey, .02); box((-1.02, -1.02, -1.38), (1.02, 1.02, -1.28), grey, .02)
for x in (-.6, .6): tube((x, -.6, 1.38), (x, -.6, 1.75), .03, silver)
ball((.6, -.6, 1.8), .06, red)
# the dish that looks down at the ground
def dish(at, r, tilt, spin):
    e = bpy.data.objects.new('dish', None); bpy.context.scene.collection.objects.link(e)
    o = grid(lambda u, v: (v * r * np.cos(u), v * r * np.sin(u), .42 * r * v * v), np.linspace(0, 2 * np.pi, 72), np.linspace(.02, 1, 18), white, 'dish'); o.parent = e
    k = o.modifiers.new('s', 'SOLIDIFY'); k.thickness = .03
    for a in (0, 2.1, 4.2): t = tube((r * .92 * math.cos(a), r * .92 * math.sin(a), .36 * r), (0, 0, .95 * r), .018, silver, 8); t.parent = e
    t = tube((0, 0, .88 * r), (0, 0, 1.06 * r), .07, black, 16); t.parent = e
    e.location, e.rotation_euler = at, (tilt, 0, spin)
dish((-.15, -.35, -1.75), 1.25, 150 * RAD, .25)
tube((-.1, -.2, -1.3), (-.12, -.3, -1.75), .07, grey)
# two wings of cells
def wing(k):
    e = bpy.data.objects.new('wing', None); bpy.context.scene.collection.objects.link(e)
    tube((k * .95, 0, 0), (k * 2.0, 0, 0), .05, silver).parent = e
    for a in (-1, 1): tube((k * 2.0, 0, 0), (k * 2.55, a * .95, 0), .03, silver).parent = e
    for i in range(3):
        x0 = k * (2.55 + i * 2.36); x1 = x0 + k * 2.26
        a, b = min(x0, x1), max(x0, x1)
        box((a, -1.3, -.03), (b, 1.3, .0), silver, .004).parent = e
        for p in range(4):
            for q in range(5):
                cx, cy = a + .06 + p * (2.14 / 4), -1.24 + q * (2.48 / 5)
                box((cx + .012, cy + .012, .0), (cx + 2.14 / 4 - .012, cy + 2.48 / 5 - .012, .012), cell, 0).parent = e
        for y in (-.62, .62): box((a, y - .012, -.07), (b, y + .012, -.03), silver, 0).parent = e
        if i < 2: tube((x1, -.5, -.02), (x1 + k * .10, -.5, -.02), .035, grey).parent = e; tube((x1, .5, -.02), (x1 + k * .10, .5, -.02), .035, grey).parent = e
    e.rotation_euler = (WING * RAD, 0, 0)
    return e
# how each one hangs in the sky: tilt, roll, heading, wing angle
POSE = {'a': (-24, 17, 24, 62), 'b': (-14, -24, -38, 66), 'c': (-30, 38, 52, 58), 'd': (-10, -8, -16, 70), 'e': (-36, 30, -30, 52)}
tilt, roll, head, WING = POSE[which]
WINGS = {k: wing(k) for k in (-1, 1)}
bpy.context.view_layer.update()
top = bpy.data.objects.new('all', None); bpy.context.scene.collection.objects.link(top)
for o in list(bpy.context.scene.objects):
    if o is not top and o.parent is None: o.parent = top
top.rotation_euler = Matrix.Rotation(roll * RAD, 4, 'Y').__matmul__(Matrix.Rotation(tilt * RAD, 4, 'X')).__matmul__(Matrix.Rotation(head * RAD, 4, 'Z')).to_euler()
sky(1.0, 40, 1.4); sun(98, -6, 6, (255, 176, 118), 1.2); sun(-160, 40, .35, (120, 150, 220), 8)
# the low sun stands where the cells throw it back at us
bpy.context.view_layer.update()
N = (WINGS[1].matrix_world.to_3x3() @ Vector((0, 0, 1))).normalized(); V = Vector((0, -1, 0))
G = 2 * N.dot(V) * N - V
k = lamp(G * 40 + Vector((9, 0, 7)), 5200, (255, 176, 112), kind="AREA", shape="DISK", size=17); k.rotation_euler = G.to_track_quat('Z', 'Y').to_euler()
camera((0, -90, 0), 0, 0, 20.5, w, h, 0)
shoot(out)
