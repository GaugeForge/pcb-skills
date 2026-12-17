# blender -b --factory-startup --python-exit-code 1 -P bbox.py -- [--config render.json] ALL | REF ...
#
# Bounding boxes, in mm, of the parts in the GLB written by prepare.py: the named ones, or every part with ALL.
# The board's own layers (body, copper, mask, silkscreen) are always printed. Lines start with "BBOX"; redirect
# the ALL output to work/bbox_all.txt for fit.py. In the GLB, x is the board file's x, y is minus its y, and the
# board's bottom face is at z = 0. The BOARD_Z line gives the outer board surfaces, including its layers.
#
# For connectors, switches and the like (refs.py: J, P, CN, SW, ... including J_PWR1, SW_BOOT1) and for named
# parts, a "SEAT" line follows: the model's surface sampled on a 0.2 mm grid in board-file mm (X right, Y down),
# each cell with the lowest and highest z of the surface above the board's mid-plane and of the surface below it.
# fit.py reads it to find the model's leads (thin metal resting on a board face with nothing over it) and pins
# through the board, to check that an edge connector is not on backwards.
import json
import sys
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from refs import is_electromech, is_ref  # noqa: E402

CELL = 0.2      # mm, SEAT grid

argv = sys.argv[sys.argv.index('--') + 1:]
config = Path(argv[argv.index('--config') + 1] if '--config' in argv else 'render.json').resolve()
if '--config' in argv:
    i = argv.index('--config')
    del argv[i:i + 2]
refs = set(argv)
name = json.loads(config.read_text(encoding='utf-8'))['name']
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=str(config.parent / 'work' / f'{name}.glb'))


def meshes(obj):
    out, stack = [], [obj]
    while stack:
        o = stack.pop()
        if o.type == 'MESH':
            out.append(o)
        stack.extend(o.children)
    return out


def seat_cells(ms, mid):
    """'i,j,up_lo,up_hi,down_lo,down_hi' per grid cell the surface crosses; an empty half is left blank."""
    cells = {}
    step = CELL / 2
    for o in ms:
        mw = o.matrix_world
        vs = [mw @ v.co * 1000 for v in o.data.vertices]
        o.data.calc_loop_triangles()
        for t in o.data.loop_triangles:
            a, b, c = (vs[i] for i in t.vertices)
            n = max(1, int(max((b - a).length, (c - b).length, (a - c).length) / step) + 1)
            for u in range(n + 1):
                for w in range(n + 1 - u):
                    p = a + (b - a) * (u / n) + (c - a) * (w / n)
                    key = (round(p.x / CELL), round(-p.y / CELL))
                    half = cells.setdefault(key, [None, None])
                    k = 0 if p.z >= mid else 1
                    half[k] = (p.z, p.z) if half[k] is None else (min(half[k][0], p.z), max(half[k][1], p.z))
    f = lambda h: f'{h[0]:.2f},{h[1]:.2f}' if h else ','
    return ' '.join(f'{i},{j},{f(up)},{f(dn)}' for (i, j), (up, dn) in sorted(cells.items()))


root = [o for o in bpy.context.scene.objects if o.parent is None][0]
board_z = []                       # z range of the board's own layers: its mid-plane splits SEAT cells
for node in root.children:
    if not is_ref(node.name):
        for o in meshes(node):
            board_z += [(o.matrix_world @ Vector(c)).z * 1000 for c in o.bound_box]
if not board_z:
    raise SystemExit('No board layers in the GLB. Export it with prepare.py before checking fit.')
bottom, top = min(board_z), max(board_z)
mid = (bottom + top) / 2
print(f'BOARD_Z {bottom:.3f} {top:.3f}', flush=True)
for node in root.children:
    ms = meshes(node)
    if not ms:
        continue
    pts = [o.matrix_world @ Vector(c) for o in ms for c in o.bound_box]
    lo = [min(p[i] for p in pts) * 1000 for i in range(3)]
    hi = [max(p[i] for p in pts) * 1000 for i in range(3)]
    named = node.name in refs
    if named or 'ALL' in refs or not is_ref(node.name):
        print('BBOX', node.name.ljust(28), 'x %.2f..%.2f  y %.2f..%.2f  z %.2f..%.2f' % (lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]), flush=True)
    if is_ref(node.name) and (named or ('ALL' in refs and is_electromech(node.name))):
        print('SEAT', node.name, CELL, seat_cells(ms, mid), flush=True)
