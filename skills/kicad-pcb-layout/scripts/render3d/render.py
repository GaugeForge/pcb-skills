"""Render a KiCad board with Blender Cycles from the GLB written by prepare.py.

  blender -b --factory-startup -P render.py -- [--config render.json] [--view hero rear top under part]
              [--ref REF ...] [--angle AZ EL] [--field MM] [--dist M] [--fstop N] [--preview] [--samples N]
              [--res W H] [--save-blend] [--tag=TEXT] [--glb-suffix TEXT]
              [--mask black|green] [--stage studio|optical-table|workbench] [--mat none|cutting-mat|esd]
              [--colours [REF ...]]

Writes out/<name>-<view>[suffix].png next to the config, 2560 x 1440 (top: 2560 wide, board aspect), or out/preview/...
with --preview (1280 x 720, few samples; use it for every check, the full render only for the pictures to keep).
hero and rear look at the top side from two opposite corners, under shows the bottom side (the board turned over
about its X axis), top is straight from above without perspective, part frames each --ref from --angle with depth
of field at --fstop (--angle 0 85 --field 10 looks almost straight down at a small chip, the way the board
file shows it: use it to check pin 1). --save-blend also writes work/<name>-<view>.blend for adjusting the scene by hand.
--colours prints the model colours of the named parts (all parts if none is named) and stops; use it to fill
"roles" in the config. A --tag that starts with a dash must be written --tag=-x.

Solder mask defaults to matte black (--mask black); pass --mask green for green LPI.
Stage and mat are two independent options (bench.py, assets/cutting_mat):
  --stage studio          dark charcoal studio floor (default); default --mat is none
  --stage optical-table   1000 x 700 mm brushed stainless M6 optical table; default --mat is cutting-mat (black mask) or esd (green mask)
  --stage workbench       2400 x 1000 mm butcher-block wooden electronics workbench; default --mat is esd
  --mat none|cutting-mat|esd   explicitly override the mat on any stage
Non-studio stages use "bench_hdri" from the config (if set) and default to f/22 depth of field unless --fstop is given.

Read from the config (render.json, see prepare.py): "name", "hdri" (an equirectangular studio HDRI; the look below
was set with Poly Haven's studio_small_09, 4k, CC0), and optionally
  "roles": [{"refs": ["J1", "J2"], "colour": [0.38, 0.23, 0.0], "role": "gold"}]   where the colour rule guesses
           wrong: colour is the model colour as --colours prints it, role one of enig gold tin nickel molded white
           ivory glossy plastic;
  "logo_refs": ["U3", ...]   parts whose model in the project itself is an LCEDA model (prepare.py already lists
           the ones it puts in with "logo": true);
  "views": {"hero": [-32, 33], "rear": [148, 32], "under": [-32, 36]}   azimuth and elevation in degrees;
  "dist": camera distance in m (default 2.75 x the board's longer side).

What the script changes on the way (KiCad's own colours are flat; the numbers below are looks, not data):
- board layers get physical materials: ENIG copper, white silkscreen, FR4 edge, and solder mask that is lighter
  and raised over copper on each side (work/copper_top.png and work/copper_bottom.png);
- part colours from the models become metal (pins, shells), gold (contacts) or plastic by their colour, with the
  per-part fixes in "roles";
- LCEDA models carry an "LCEDA EasyEDA" logo and package names drawn as many tiny faces; lettering laid on a
  surface is dropped, lettering inlaid in it is pressed flat and given the surface's material (clean_logos).
"""
import argparse
import colorsys
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from refs import is_ref  # noqa: E402  (refs.py and bench.py sit next to this script)

MM = 0.001
# set from the config in configure()
HERE = NAME = GLB = HDRI = BENCH_HDRI = OUT = WORK = None
LOGO_REFS = set()
OVERRIDES = {}      # (ref, model colour rounded to 2 places) -> role
VIEWS = {'hero': (-32.0, 33.0), 'rear': (148.0, 32.0), 'under': (-32.0, 36.0)}     # azimuth, elevation in degrees
DIST = None         # camera distance in m; None: from the board size
# KiCad's library models paint housings and ceramic bodies (pin headers, LEDs, resistor sides) in this ivory,
# which the colour rule would take for metal
KICAD_WHITE_BODY = (0.776, 0.768, 0.624)
# solder mask colours: (base, over bare laminate, over copper). Black mask hides the copper almost completely;
# tracks show mostly by their relief. Looks, not data.
MASK = {
    'green': ((0.01, 0.1, 0.035), (0.007, 0.080, 0.028), (0.028, 0.165, 0.048)),
    'black': ((0.006, 0.006, 0.007), (0.0045, 0.0045, 0.005), (0.009, 0.009, 0.010)),
}
# light powers (W) and HDRI strength, set by eye
LIGHT = dict(key=6.0, rim=3.0, top=0.9, hdri=0.25)


def args():
    argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    ap = argparse.ArgumentParser(prog='render.py')
    ap.add_argument('--config', default='render.json')
    ap.add_argument('--view', nargs='+', choices=('hero', 'top', 'rear', 'under', 'part'), default=['hero'])
    ap.add_argument('--ref', nargs='+', default=[], help='with --view part: the parts to look at closely')
    ap.add_argument('--angle', type=float, nargs=2, metavar=('AZ', 'EL'),
                    help='camera direction in degrees, AZ from the front edge (-Y) toward +X')
    ap.add_argument('--field', type=float, default=50.0,
                    help='part: least width of the picture in mm; 10 or so to check pin 1 of a small chip')
    ap.add_argument('--dist', type=float, help='hero, rear, under: camera distance in m')
    ap.add_argument('--fstop', type=float, default=0.0, help='depth of field at this f-number')
    ap.add_argument('--preview', action='store_true')
    ap.add_argument('--samples', type=int)
    ap.add_argument('--res', type=int, nargs=2)
    ap.add_argument('--save-blend', action='store_true')
    ap.add_argument('--colours', nargs='*', help='print the model colours of these parts and stop')
    ap.add_argument('--keep-logos', action='store_true', help='leave the lettering on LCEDA models (to see what the clean-up takes)')
    ap.add_argument('--tag', default='', help='suffix for the output file name')
    ap.add_argument('--glb-suffix', default='', help='suffix on work/<name><suffix>.glb written by prepare.py --suffix')
    ap.add_argument('--stage', choices=('studio', 'optical-table', 'workbench'), default='studio',
                    help='surface under the board: dark studio floor (default), optical table, or wooden workbench')
    ap.add_argument('--mat', choices=('none', 'cutting-mat', 'esd'), default=None,
                    help='mat under the board; defaults to none (studio), cutting-mat/esd (optical-table), esd (workbench)')
    ap.add_argument('--mask', choices=tuple(MASK), default='black',
                    help='solder mask colour (default: black)')
    return ap.parse_args(argv)


def resolve_mat(stage, mat, mask):
    if mat is not None:
        return mat
    if stage == 'studio':
        return 'none'
    if stage == 'workbench':
        return 'esd'
    return 'cutting-mat' if mask == 'black' else 'esd'


def norm_suffix(s):
    return ('-' + s) if (s and not s.startswith(('-', '_'))) else s


def configure(path, glb_suffix=''):
    global HERE, NAME, GLB, HDRI, BENCH_HDRI, OUT, WORK, DIST
    path = Path(path).resolve()
    cfg = json.loads(path.read_text(encoding='utf-8'))
    HERE = path.parent
    NAME = cfg['name']
    WORK, OUT = HERE / 'work', HERE / 'out'
    GLB = WORK / f'{NAME}{norm_suffix(glb_suffix)}.glb'
    HDRI = HERE / cfg['hdri']
    BENCH_HDRI = HERE / cfg['bench_hdri'] if cfg.get('bench_hdri') else None
    for p in (GLB, HDRI):
        if not p.is_file():
            raise SystemExit(f'not found: {p}')
    for o in cfg.get('roles', []):
        for ref in o['refs']:
            OVERRIDES[(ref, tuple(round(float(x), 2) for x in o['colour']))] = o['role']
    LOGO_REFS.update(cfg.get('logo_refs', []))
    used = WORK / 'models_used.json'
    if used.is_file():
        LOGO_REFS.update(ref for ref, m in json.loads(used.read_text(encoding='utf-8')).items() if m.get('logo'))
    VIEWS.update({k: tuple(v) for k, v in cfg.get('views', {}).items()})
    DIST = cfg.get('dist')


# ---------------------------------------------------------------- materials

def principled(mat):
    return next(n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')


def new_material(name, base, metallic=0.0, rough=0.45, coat=0.0, coat_rough=0.05, alpha=1.0, spec=0.5):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    p = principled(mat)
    p.inputs['Base Color'].default_value = (*base, 1.0)
    p.inputs['Metallic'].default_value = metallic
    p.inputs['Roughness'].default_value = rough
    p.inputs['Specular IOR Level'].default_value = spec
    p.inputs['Coat Weight'].default_value = coat
    p.inputs['Coat Roughness'].default_value = coat_rough
    p.inputs['Alpha'].default_value = alpha
    return mat


def mask_material(side, copper, colour_name):
    """LPI solder mask that follows the copper under it, as pcb2blender does with its layer maps.

    Each copper map is white on black in board XY coordinates (UV map 'board').
    A 35 um bump models the relief of 1 oz copper under the mask.
    """
    base, laminate, over_copper = MASK[colour_name]
    matte = colour_name == 'black'
    rough_min, rough_max = (0.54, 0.68) if matte else (0.30, 0.46)
    m = new_material(f'solder_mask_{side}', base, spec=0.28 if matte else 0.5)
    nt = m.node_tree
    p = principled(m)
    node = nt.nodes.new
    uv = node('ShaderNodeUVMap')
    uv.uv_map = 'board'
    tex = node('ShaderNodeTexImage')
    tex.image = copper
    tex.image.colorspace_settings.name = 'Non-Color'
    tex.interpolation = 'Cubic'
    tex.extension = 'EXTEND'
    nt.links.new(uv.outputs['UV'], tex.inputs['Vector'])
    colour = node('ShaderNodeMix')
    colour.data_type = 'RGBA'
    colour.inputs['A'].default_value = (*laminate, 1)  # over laminate
    colour.inputs['B'].default_value = (*over_copper, 1)  # over copper
    nt.links.new(tex.outputs['Color'], colour.inputs['Factor'])
    nt.links.new(colour.outputs['Result'], p.inputs['Base Color'])
    coord = node('ShaderNodeTexCoord')
    patches = node('ShaderNodeTexNoise')  # ~3 mm patches of slightly different gloss
    patches.inputs['Scale'].default_value = 300.0
    patches.inputs['Detail'].default_value = 2.0
    roughness = node('ShaderNodeMapRange')
    roughness.inputs['To Min'].default_value = rough_min
    roughness.inputs['To Max'].default_value = rough_max
    nt.links.new(coord.outputs['Object'], patches.inputs['Vector'])
    nt.links.new(patches.outputs['Fac'], roughness.inputs['Value'])
    nt.links.new(roughness.outputs['Result'], p.inputs['Roughness'])
    relief = node('ShaderNodeBump')
    relief.inputs['Distance'].default_value = 35e-6
    nt.links.new(tex.outputs['Color'], relief.inputs['Height'])
    peel = node('ShaderNodeTexNoise')  # ~0.3 mm orange peel
    peel.inputs['Scale'].default_value = 3000.0
    peel.inputs['Detail'].default_value = 3.0
    nt.links.new(coord.outputs['Object'], peel.inputs['Vector'])
    skin = node('ShaderNodeBump')
    skin.inputs['Strength'].default_value = 0.15
    skin.inputs['Distance'].default_value = 20e-6
    nt.links.new(peel.outputs['Fac'], skin.inputs['Height'])
    nt.links.new(relief.outputs['Normal'], skin.inputs['Normal'])
    normal = skin.outputs['Normal']
    if matte:
        grain = node('ShaderNodeTexNoise')  # ~50 um grain over the orange peel
        grain.inputs['Scale'].default_value = 20000.0
        grain.inputs['Detail'].default_value = 1.0
        nt.links.new(coord.outputs['Object'], grain.inputs['Vector'])
        micro = node('ShaderNodeBump')
        micro.inputs['Strength'].default_value = 0.12
        micro.inputs['Distance'].default_value = 2e-6
        nt.links.new(grain.outputs['Fac'], micro.inputs['Height'])
        nt.links.new(normal, micro.inputs['Normal'])
        normal = micro.outputs['Normal']
    nt.links.new(normal, p.inputs['Normal'])
    return m


def copper_maps(scene, copper, lo, hi, px_per_mm=40):
    """Render both outer copper layers with one XY projection shared by the mask UVs."""
    w, h = hi.x - lo.x, hi.y - lo.y
    saved = {o: o.hide_render for o in scene.objects}
    white = bpy.data.materials.new('copper_map')
    white.use_nodes = True
    nt = white.node_tree
    nt.nodes.remove(principled(white))
    em = nt.nodes.new('ShaderNodeEmission')
    nt.links.new(em.outputs['Emission'], nt.nodes['Material Output'].inputs['Surface'])
    layer = scene.view_layers[0]
    old_override, world, old_cam = layer.material_override, scene.world, scene.camera
    bw = bpy.data.worlds.new('black')
    bw.use_nodes = True
    bw.node_tree.nodes['Background'].inputs['Strength'].default_value = 0.0
    camera = bpy.data.cameras.new('copper_cam')
    cam = bpy.data.objects.new('copper_cam', camera)
    scene.collection.objects.link(cam)
    camera.type = 'ORTHO'
    camera.sensor_fit = 'HORIZONTAL'
    camera.ortho_scale = w
    cam.location = ((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, hi.z + 0.1)
    r, c = scene.render, scene.cycles
    view = scene.view_settings
    keep = (r.resolution_x, r.resolution_y, r.pixel_aspect_x, r.pixel_aspect_y, r.filepath,
            c.samples, c.use_denoising, c.filter_width, view.view_transform, view.look)
    images = {}
    try:
        for o in saved:
            o.hide_render = o not in copper
        layer.material_override = white
        scene.world = bw
        scene.camera = cam
        r.resolution_x, r.resolution_y = round(w / MM * px_per_mm), round(h / MM * px_per_mm)
        # Preserve the exact world-space aspect ratio after rounding to whole pixels.
        aspect = w * r.resolution_y / (h * r.resolution_x)
        r.pixel_aspect_x, r.pixel_aspect_y = max(1, aspect), max(1, 1 / aspect)
        c.samples, c.use_denoising, c.filter_width = 4, False, 3.0  # a 3 px filter rounds the copper edges
        view.view_transform = 'Standard'
        view.look = 'None'
        # Look down -Z for both maps. The near plane skips the top and inner copper
        # for the bottom map while keeping +X right and +Y up.
        z = cam.location.z
        for side, near, far in (
                ('top', 0.01, z - (hi.z - 0.03 * MM)),
                ('bottom', z - (lo.z + 0.03 * MM), z - lo.z + 0.1)):
            camera.clip_start, camera.clip_end = near, far
            path = WORK / f'copper_{side}.png'
            r.filepath = str(path)
            bpy.ops.render.render(write_still=True)
            images[side] = bpy.data.images.load(str(path))
    finally:
        (r.resolution_x, r.resolution_y, r.pixel_aspect_x, r.pixel_aspect_y, r.filepath,
         c.samples, c.use_denoising, c.filter_width, view.view_transform, view.look) = keep
        scene.camera, scene.world, layer.material_override = old_cam, world, old_override
        for o, hide_render in saved.items():
            o.hide_render = hide_render
        bpy.data.objects.remove(cam, do_unlink=True)
        bpy.data.cameras.remove(camera)
        bpy.data.worlds.remove(bw)
        bpy.data.materials.remove(white)
    return images


def dress_mask(masks, images, lo, hi, colour_name):
    materials = {side: mask_material(side, image, colour_name) for side, image in images.items()}
    w, h = hi.x - lo.x, hi.y - lo.y
    mid_z = (lo.z + hi.z) / 2
    for o, mask_slots in masks.items():
        if o.data.users > 1:
            o.data = o.data.copy()
        me = o.data
        layer = me.uv_layers.get('board') or me.uv_layers.new(name='board')
        mw = o.matrix_world
        for loop in me.loops:
            p = mw @ me.vertices[loop.vertex_index].co
            layer.data[loop.index].uv = ((p.x - lo.x) / w, (p.y - lo.y) / h)
        normals = mw.to_3x3().inverted().transposed()
        faces = {'top': [], 'bottom': []}
        for face in me.polygons:
            if face.material_index not in mask_slots:
                continue
            nz = (normals @ face.normal).normalized().z
            # Vertical rims use the side of the laminate they sit on.
            bottom = nz < 0 if abs(nz) > 1e-6 else (mw @ face.center).z < mid_z
            faces['bottom' if bottom else 'top'].append(face)
        slots = iter(mask_slots)
        for side, polygons in faces.items():
            if not polygons:
                continue
            index = next(slots, len(me.materials))
            if index == len(me.materials):
                me.materials.append(materials[side])
            else:
                o.material_slots[index].material = materials[side]
            for face in polygons:
                face.material_index = index


_LIB = {}


def lib(role, base=None):
    """Shared physical materials by role; 'plastic' and 'glossy' keep the model's colour."""
    key = (role, tuple(round(c, 3) for c in base) if base else None)
    if key in _LIB:
        return _LIB[key]
    if role == 'enig':
        m = new_material('enig', (0.95, 0.70, 0.36), metallic=1.0, rough=0.30)
    elif role == 'gold':
        m = new_material('gold', (1.0, 0.76, 0.38), metallic=1.0, rough=0.16)
    elif role == 'tin':
        m = new_material('tin', (0.80, 0.80, 0.78), metallic=1.0, rough=0.28)
    elif role == 'nickel':
        m = new_material('nickel', (0.70, 0.68, 0.64), metallic=1.0, rough=0.22)
    elif role == 'silk':
        m = new_material('silkscreen', (0.86, 0.86, 0.84), rough=0.75, spec=0.3)
    elif role == 'fr4':
        m = new_material('fr4', (0.42, 0.40, 0.22), rough=0.7)
    elif role == 'molded':
        m = new_material('molded', (0.07, 0.07, 0.075), rough=0.7, spec=0.3)
    elif role == 'white':
        m = new_material('white_plastic', (0.80, 0.79, 0.76), rough=0.45)
    elif role == 'ivory':
        m = new_material('ivory', (0.78, 0.74, 0.60), rough=0.5)
    elif role == 'glossy':
        m = new_material('glossy', base, rough=0.15, coat=0.5)
    else:
        m = new_material('plastic', tuple(max(c, 0.012) for c in base), rough=0.45)
    _LIB[key] = m
    return m


def model_colour(mat):
    if mat is None or not mat.use_nodes:
        return (0.5, 0.5, 0.5), 1.0, 0.0
    p = principled(mat)
    c = tuple(p.inputs['Base Color'].default_value[:3])
    return c, p.inputs['Alpha'].default_value, p.inputs['Metallic'].default_value


def part_role(ref, mat):
    c, _a, _m = model_colour(mat)
    key = (ref, tuple(round(x, 2) for x in c))
    if key in OVERRIDES:
        return OVERRIDES[key], c
    if max(abs(x - y) for x, y in zip(c, KICAD_WHITE_BODY)) < 0.01:
        return 'ivory', c
    h, s, v = colorsys.rgb_to_hsv(*c)
    lum = 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    if 0.06 < h < 0.17 and s > 0.4 and v > 0.5:
        return 'gold', c
    if s < 0.05 and v > 0.95:
        return 'white', c
    if s < 0.3 and lum > 0.15:
        return 'tin', c
    if s > 0.5 and v > 0.3:  # LED lenses and the like
        return 'glossy', c
    return 'plastic', c


# ---------------------------------------------------------------- scene helpers

def meshes(obj):
    out, stack = [], [obj]
    while stack:
        o = stack.pop()
        if o.type == 'MESH':
            out.append(o)
        stack.extend(o.children)
    return out


def world_box(objs):
    pts = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]
    return Vector([min(p[i] for p in pts) for i in range(3)]), Vector([max(p[i] for p in pts) for i in range(3)])


def import_board():
    bpy.ops.import_scene.gltf(filepath=str(GLB))
    roots = [o for o in bpy.context.scene.objects if o.parent is None]
    if len(roots) != 1:
        raise SystemExit(f'expected one root in {GLB.name}, found {len(roots)}')
    return roots[0]


def board_layers(root):
    """Copper, mask, silkscreen and board body: the root's children that are not parts.

    Returns the board body, copper objects and the mask material slots by object."""
    fr4, copper, masks = None, set(), {}
    for node in root.children:
        if is_ref(node.name):
            continue
        for m in meshes(node):
            for index, slot in enumerate(m.material_slots):
                c, a, metal = model_colour(slot.material)
                if metal > 0.5:
                    slot.material = lib('enig')
                    copper.add(m)
                elif min(c) > 0.9:
                    slot.material = lib('silk')
                elif a < 0.95:                 # the mask is the only translucent layer
                    masks.setdefault(m, []).append(index)
                else:
                    slot.material = lib('fr4')
                    fr4 = m
    if fr4 is None or not copper or not masks:
        raise SystemExit('board body, copper or mask not found in the GLB')
    return fr4, copper, masks


def clean_logos(obj):
    """Hide the logo and lettering of an LCEDA model: a colour with little area spread over many faces."""
    me = obj.data
    if not me.materials:
        return 0
    scale = obj.matrix_world.to_scale()[0] / MM
    area, count = {}, {}
    for p in me.polygons:
        area[p.material_index] = area.get(p.material_index, 0.0) + p.area * scale * scale
        count[p.material_index] = count.get(p.material_index, 0) + 1
    main = max(area, key=area.get)
    logo = {i for i in area if i != main and area[i] < 4.0 and area[i] / count[i] < 0.004}
    if not logo:
        return 0
    # Two kinds of lettering. Laid on: a thin solid over a whole surface (TF cover); its faces are dropped, as
    # recolouring them still showed their outline. Inlaid: the surface is cut round the letters (QFN, lids); there
    # the letters take the material of the surface round them, are pressed flat onto it and get its normal.
    keep = [p for p in me.polygons if p.material_index not in logo]
    tree = BVHTree.FromPolygons([v.co.copy() for v in me.vertices], [tuple(p.vertices) for p in keep])
    gap = 0.02 * MM / obj.matrix_world.to_scale()[0]
    laid, inlaid = set(), []
    for p in me.polygons:
        if p.material_index in logo:
            hit = tree.ray_cast(p.center + p.normal * gap * 0.01, -p.normal, gap)[0]
            if hit is not None:
                laid.add(p.index)
            else:
                inlaid.append(p)
    kept_verts = {i for p in keep for i in p.vertices}
    normals = [tuple(n.vector) for n in me.corner_normals]
    for p in inlaid:
        _at, _normal, i, _dist = tree.find_nearest(p.center)
        p.material_index = keep[i].material_index if i is not None else main
    for i in {v for p in inlaid for v in p.vertices} - kept_verts:
        at = tree.find_nearest(me.vertices[i].co)[0]
        if at is not None:
            me.vertices[i].co = at
    me.update()
    touched = {v for p in inlaid for v in p.vertices}
    letters = {p.index for p in inlaid}
    for p in me.polygons:
        if p.index in letters:
            n = tree.find_nearest(p.center)[1]
        elif p.index not in laid and touched.intersection(p.vertices):
            n = p.normal
        else:
            continue
        if n is not None:
            for li in p.loop_indices:
                normals[li] = tuple(n)
    me.normals_split_custom_set(normals)
    if laid:
        bm = bmesh.new()
        bm.from_mesh(me)
        bm.faces.ensure_lookup_table()
        bmesh.ops.delete(bm, geom=[bm.faces[i] for i in laid], context='FACES_ONLY')
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context='VERTS')
        bm.to_mesh(me)
        bm.free()
    print(f'{obj.parent.name if obj.parent else obj.name}: lettering {len(laid)} faces dropped, '
          f'{len(inlaid)} pressed flat', flush=True)
    return len(logo)


def part_materials(root, keep_logos=False):
    done = set()
    for node in root.children:
        if not is_ref(node.name):
            continue
        for m in meshes(node):
            if node.name in LOGO_REFS and not keep_logos and m.data.name not in done:
                clean_logos(m)
                done.add(m.data.name)
            for slot in m.material_slots:
                role, c = part_role(node.name, slot.material)
                slot.link = 'OBJECT'  # roles can differ between parts sharing a mesh
                slot.material = lib(role, c)


# ---------------------------------------------------------------- stage

def look_at(obj, target):
    d = Vector(target) - obj.location
    obj.rotation_euler = d.to_track_quat('-Z', 'Y').to_euler()


def from_angle(az, el):
    """Unit vector from the target toward the camera: az from the front edge (-Y) toward +X, el above the board."""
    az, el = math.radians(az), math.radians(el)
    return Vector((math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el)))


def aim_at_part(cam, ref, angle=(-25.0, 45.0), fstop=0.0, least=50.0):
    lo, hi = world_box(meshes(bpy.data.objects[ref]))
    # frame 1.6 times the part, and at least 50 mm (--field) so a small chip shows with its neighbours
    field = max(1.6 * max(hi.x - lo.x, hi.y - lo.y), least * MM)
    target = (lo + hi) / 2
    cam.data.lens = 70.0
    cam.location = target + field / (cam.data.sensor_width / cam.data.lens) * from_angle(*angle)
    look_at(cam, target)
    cam.data.dof.use_dof = fstop > 0
    if fstop > 0:
        cam.data.dof.focus_distance = (target - cam.location).length
        cam.data.dof.aperture_fstop = fstop



def stage(scene, centre, size, a):
    """Floor, studio light and render settings; the camera is placed per view by set_view()."""
    bpy.ops.mesh.primitive_plane_add(size=20.0, location=(centre.x, centre.y, 0))
    floor = bpy.context.active_object
    floor.name = 'floor'
    floor.data.materials.append(new_material('floor', (0.018, 0.019, 0.021), rough=0.38, spec=0.4))

    world = bpy.data.worlds.new('studio')
    scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    bg = nt.nodes['Background']
    env = nt.nodes.new('ShaderNodeTexEnvironment')
    env.image = bpy.data.images.load(str(HDRI))
    mapping = nt.nodes.new('ShaderNodeMapping')
    coord = nt.nodes.new('ShaderNodeTexCoord')
    mapping.inputs['Rotation'].default_value = (0, 0, math.radians(120))
    nt.links.new(coord.outputs['Generated'], mapping.inputs['Vector'])
    nt.links.new(mapping.outputs['Vector'], env.inputs['Vector'])
    nt.links.new(env.outputs['Color'], bg.inputs['Color'])
    bg.inputs['Strength'].default_value = LIGHT['hdri']

    def area(name, loc, size, power, colour=(1, 1, 1)):
        data = bpy.data.lights.new(name, 'AREA')
        data.shape = 'DISK'
        data.size = size
        data.energy = power
        data.color = colour
        ob = bpy.data.objects.new(name, data)
        scene.collection.objects.link(ob)
        ob.location = centre + Vector(loc)
        look_at(ob, centre)
        return ob

    k = max(size / 0.134, 0.5)   # the rig was set by eye on a board 134 mm long; scaled with the board
    area('key', (-0.30 * k, -0.28 * k, 0.42 * k), 0.35 * k, LIGHT['key'], (1.0, 0.97, 0.93))
    area('rim', (0.32 * k, 0.36 * k, 0.22 * k), 0.25 * k, LIGHT['rim'], (0.85, 0.92, 1.0))
    area('top', (0.05, 0.02, 0.60 * k), 0.6 * k, LIGHT['top'])

    cam_data = bpy.data.cameras.new('cam')
    cam = bpy.data.objects.new('cam', cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    cam_data.clip_start = 0.005
    cam_data.sensor_width = 36.0

    scene.render.engine = 'CYCLES'
    prefs = bpy.context.preferences.addons['cycles'].preferences
    for kind in ('OPTIX', 'CUDA'):
        try:
            prefs.compute_device_type = kind
            break
        except TypeError:
            continue
    (prefs.refresh_devices if hasattr(prefs, 'refresh_devices') else prefs.get_devices)()
    gpus = [d for d in prefs.devices if d.type == prefs.compute_device_type]
    for d in prefs.devices:
        d.use = d in gpus
    scene.cycles.device = 'GPU' if gpus else 'CPU'
    print('render devices:', [d.name for d in prefs.devices if d.use] or ['CPU'], flush=True)
    scene.cycles.samples = a.samples or (64 if a.preview else 512)
    scene.cycles.use_denoising = True
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.max_bounces = 12
    scene.cycles.transparent_max_bounces = 16
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGB'
    scene.view_settings.view_transform = 'AgX'
    for look in ('AgX - Medium High Contrast', 'Medium High Contrast'):
        try:
            scene.view_settings.look = look
            break
        except TypeError:
            continue


def set_view(scene, view, a, mat='none'):
    """Floor/bench under the lowest point, camera and picture size for this view."""
    floor = bpy.data.objects['floor']
    rig = bpy.data.objects.get('bench')
    lo, hi = world_box([o for o in scene.objects if o.type == 'MESH' and o is not floor and not o.name.startswith('bench_')])
    if rig is not None:
        rig.location.z = lo.z - 0.05 * MM   # top of mat (or bare table) right under the lowest point
    mat_t = 2.0 * MM if (a.stage == 'studio' and mat != 'none') else 0.0
    floor.location.z = lo.z - 0.05 * MM - mat_t
    cam = scene.camera
    cam_data = cam.data
    target = Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, (lo.z + hi.z) / 2))
    res = tuple(a.res) if a.res else ((1280, 720) if a.preview else (2560, 1440))
    cam_data.dof.use_dof = False
    if view == 'top':
        margin = 6 * MM
        w, h = hi.x - lo.x + 2 * margin, hi.y - lo.y + 2 * margin
        cam_data.type = 'PERSP'
        cam_data.lens = 200.0
        dist_top = w * (cam_data.lens / cam_data.sensor_width)
        cam.location = Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, hi.z + dist_top))
        cam.rotation_euler = (0, 0, 0)
        res = (res[0], round(res[0] * h / w))
    elif view != 'part':
        ang = VIEWS[view]
        dist = DIST or 2.75 * max(hi.x - lo.x, hi.y - lo.y)
        cam_data.type = 'PERSP'
        cam_data.lens = 70.0
        cam.location = target + (a.dist or dist) * from_angle(*(a.angle or ang))
        look_at(cam, target)
        cam_data.dof.use_dof = a.fstop > 0
        if a.fstop > 0:
            cam_data.dof.focus_distance = (target - cam.location).length
            cam_data.dof.aperture_fstop = a.fstop
    else:
        cam_data.type = 'PERSP'
    scene.render.resolution_x, scene.render.resolution_y = res


def use_bench(a):
    """Non-studio stage: the room HDRI instead of the studio one (if configured), and some depth of field."""
    global HDRI
    if BENCH_HDRI is not None:
        if not BENCH_HDRI.is_file():
            raise SystemExit(f'not found: {BENCH_HDRI}')
        HDRI = BENCH_HDRI
    if not a.fstop:
        a.fstop = 22.0


def build_bench(scene, centre, stage_kind, mat_kind):
    """Build the chosen stage and/or mat via bench.py; hide the studio floor when a table stage is used."""
    import bench
    if stage_kind != 'studio':
        bpy.data.objects['floor'].hide_render = True
    return bench.build(scene, (centre.x / MM, centre.y / MM), 0.0, stage=stage_kind, mat=mat_kind)


def main():
    a = args()
    mat = resolve_mat(a.stage, a.mat, a.mask)
    configure(a.config, a.glb_suffix)
    if a.stage != 'studio':
        use_bench(a)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    root = import_board()
    if a.colours is not None:
        for node in sorted(root.children, key=lambda o: o.name):
            if is_ref(node.name) and (not a.colours or node.name in a.colours):
                ms = meshes(node)
                cs = sorted({tuple(round(x, 2) for x in model_colour(s.material)[0]) for m in ms for s in m.material_slots})
                lo, hi = world_box(ms) if ms else (Vector(), Vector())
                print('COLOURS', node.name, cs, 'size mm', [round((hi[i] - lo[i]) / MM, 2) for i in range(3)], flush=True)
        return
    fr4, copper, masks = board_layers(root)
    part_materials(root, a.keep_logos)
    lo, hi = world_box([fr4])
    centre = Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, 0))
    if 'part' in a.view and not a.ref:
        raise SystemExit('--view part needs --ref')
    stage(scene, centre, max(hi.x - lo.x, hi.y - lo.y), a)
    dress_mask(masks, copper_maps(scene, copper, lo, hi), lo, hi, a.mask)
    if a.stage != 'studio' or mat != 'none':
        build_bench(scene, centre, a.stage, mat)
    out = OUT / 'preview' if a.preview else OUT
    out.mkdir(parents=True, exist_ok=True)
    stage_tag = '' if (a.stage == 'studio' and mat == 'none') else f'-{a.stage}-{mat}'
    mask_tag = '' if a.mask == 'black' else f'-{a.mask}'
    for view in sorted(a.view, key=lambda v: v == 'under'):     # the board is turned over last
        if view == 'under':
            # turn the board over about its X axis, so the bottom side faces up
            root.matrix_world = (Matrix.Translation(centre) @ Matrix.Rotation(math.pi, 4, 'X')
                                 @ Matrix.Translation(-centre) @ root.matrix_world)
            bpy.context.view_layer.update()
        set_view(scene, view, a, mat)
        if a.save_blend:
            bpy.ops.wm.save_as_mainfile(filepath=str(WORK / f'{NAME}-{view}.blend'))
        for name in ([f'part-{r}' for r in a.ref] if view == 'part' else [view]):
            if view == 'part':
                aim_at_part(scene.camera, name[5:], tuple(a.angle or (-25.0, 45.0)), a.fstop, a.field)
            suffix = mask_tag + stage_tag + norm_suffix(a.glb_suffix) + a.tag
            scene.render.filepath = str(out / f'{NAME}-{name}{suffix}.png')
            print('rendering', scene.render.filepath, flush=True)
            bpy.ops.render.render(write_still=True)


main()
