# blender -b --factory-startup --python-exit-code 1 -P pegs.py -- [--config render.json] REF [zlo zhi]
#
# Where a part's geometry crosses a slab of the board (default: inside the board, 0.25 to 1.3 mm above its bottom
# face): the locating pegs or leads that enter holes. Prints the clusters' extents in board-file mm (X right,
# Y down), to compare with the footprint's holes. This tells which way round a connector with asymmetric pegs
# sits, and whether its model is shifted: a body that is symmetric in outline can still be on backwards.
# For a part on the bottom side of a 1.6 mm board use a slab like 0.3 1.3 as well; the pegs enter from below.
import json
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from refs import is_ref  # noqa: E402

argv = sys.argv[sys.argv.index('--') + 1:]
config = Path(argv[argv.index('--config') + 1] if '--config' in argv else 'render.json').resolve()
if '--config' in argv:
    i = argv.index('--config')
    del argv[i:i + 2]
if not argv or not is_ref(argv[0]):
    raise SystemExit(f'usage: pegs.py -- [--config render.json] REF [zlo zhi]; not a reference: {argv[:1]}')
ref = argv[0]
zlo, zhi = (float(argv[1]), float(argv[2])) if len(argv) >= 3 else (0.25, 1.3)
name = json.loads(config.read_text(encoding='utf-8'))['name']
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=str(config.parent / 'work' / f'{name}.glb'))
node = bpy.data.objects.get(ref)
if node is None:
    raise SystemExit(f'{ref}: no such part in {name}.glb (DNP, or no model?)')
stack, pts = [node], []
while stack:
    o = stack.pop()
    stack.extend(o.children)
    if o.type == 'MESH':
        mw = o.matrix_world
        for v in o.data.vertices:
            w = mw @ v.co
            if zlo <= w.z * 1000 <= zhi:
                pts.append((round(w.x * 1000, 1), round(-w.y * 1000, 1)))
cells = {}
for x, y in pts:
    key = (round(x / 2.5), round(y / 2.5))
    cells.setdefault(key, []).append((x, y))
print(f'PEGS {ref}: {len(pts)} vertices between z {zlo} and {zhi} mm')
for key, ps in sorted(cells.items(), key=lambda kv: -len(kv[1]))[:8]:
    xs, ys = [p[0] for p in ps], [p[1] for p in ps]
    print(f'PEGS   cluster of {len(ps):5d} at x {min(xs):.2f}..{max(xs):.2f}  y {min(ys):.2f}..{max(ys):.2f}', flush=True)
