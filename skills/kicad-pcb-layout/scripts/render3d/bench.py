"""Lab stages to put a rendered board on: optical table or wooden workbench, with optional cutting mat or ESD mat.
Blender module (bpy), no other needs.

Used by render.py (--stage / --mat) and usable from any other Blender script:

    import sys; sys.path.insert(0, '<this directory>'); import bench
    rig = bench.build(scene, centre_mm=(x, y), top_z=z_in_metres,
                      stage='optical-table', mat='cutting-mat')   # stage: optical-table|workbench|studio
                                                                  # mat:   cutting-mat|esd|none
    rig.location.z = new_top                                      # everything follows the empty

build() returns an empty; the mat and/or table are its children, named bench_*. top_z is the height of the surface
under the board (the mat's upper face when a mat is present, or the table top when mat='none').
- optical-table: brushed stainless steel with M6 holes on a 25 mm grid, 1000 x 700 x 60 mm.
- workbench: glued butcher-block wooden electronics bench top, 2400 x 1000 x 40 mm, stave-by-stave grain and seams.
- cutting-mat: A3 green cutting mat (450 x 300 x 2 mm, assets/cutting_mat) with printed grid and knife marks.
- esd: dark grey-blue static-dissipative mat (450 x 300 x 2 mm on optical table, 600 x 400 x 2 mm on workbench).
"""
import math
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector

MM = 0.001
ASSET = Path(__file__).resolve().parent / 'assets' / 'cutting_mat'
MAT_SIZE = (450.0, 300.0, 2.0)          # A3 mat: width, depth, thickness
WORKBENCH_ESD_SIZE = (600.0, 400.0, 2.0)
MAT_R = 6.0                             # corner radius
TABLE_SIZE = (1000.0, 700.0, 60.0)
WORKBENCH_SIZE = (2400.0, 1000.0, 40.0) # butcher-block wooden bench top (mm)
STAVE = 45.0                            # width of wooden staves (mm)
PIECE = 0.62                            # length of pieces along a stave (m)
WOOD = ((0.050, 0.026, 0.012), (0.120, 0.066, 0.031))  # darkest and lightest wood (linear RGB)
PITCH = 25.0                            # optical-table hole grid (mm)
ESD_BLUE = (0.040, 0.065, 0.095)        # linear RGB, a dark grey-blue bench mat
STEEL = (0.56, 0.57, 0.58)


def _material(name, base, metallic=0.0, rough=0.5, spec=0.5):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    p = next(n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    p.inputs['Base Color'].default_value = (*base, 1.0)
    p.inputs['Metallic'].default_value = metallic
    p.inputs['Roughness'].default_value = rough
    p.inputs['Specular IOR Level'].default_value = spec
    return m, p


def _math(nt, op, a, b=None):
    n = nt.nodes.new('ShaderNodeMath')
    n.operation = op
    for i, v in enumerate((a, b)):
        if v is None:
            continue
        if isinstance(v, (int, float)):
            n.inputs[i].default_value = v
        else:
            nt.links.new(v, n.inputs[i])
    return n.outputs['Value']


def _map(nt, value, to_min, to_max, from_min=0.0, from_max=1.0, smooth=False):
    n = nt.nodes.new('ShaderNodeMapRange')
    if smooth:
        n.interpolation_type = 'SMOOTHSTEP'
    n.inputs['From Min'].default_value = from_min
    n.inputs['From Max'].default_value = from_max
    n.inputs['To Min'].default_value = to_min
    n.inputs['To Max'].default_value = to_max
    nt.links.new(value, n.inputs['Value'])
    return n.outputs['Result']


def _noise(nt, vector, scale, detail=2.0):
    n = nt.nodes.new('ShaderNodeTexNoise')
    n.inputs['Scale'].default_value = scale
    n.inputs['Detail'].default_value = detail
    nt.links.new(vector, n.inputs['Vector'])
    return n.outputs['Fac']


def _bump(nt, height, distance, strength=1.0, normal=None):
    n = nt.nodes.new('ShaderNodeBump')
    n.inputs['Strength'].default_value = strength
    n.inputs['Distance'].default_value = distance
    nt.links.new(height, n.inputs['Height'])
    if normal is not None:
        nt.links.new(normal, n.inputs['Normal'])
    return n.outputs['Normal']


def mat_slab(name, size=MAT_SIZE, radius=MAT_R):
    """A rounded slab, origin at the centre of its upper face, lying below z = 0."""
    w, h, t = (v * MM for v in size)
    r = radius * MM
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    vs = []
    for cx, cy, a0 in ((w / 2 - r, -h / 2 + r, -90), (w / 2 - r, h / 2 - r, 0), (-w / 2 + r, h / 2 - r, 90), (-w / 2 + r, -h / 2 + r, 180)):
        for k in range(9):                      # four quarter circles, counter-clockwise: the face looks up
            a = math.radians(a0 + 90 * k / 8)
            vs.append(bm.verts.new((cx + r * math.cos(a), cy + r * math.sin(a), 0.0)))
    bm.faces.new(vs)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    so = ob.modifiers.new('thick', 'SOLIDIFY')
    so.thickness = t
    so.offset = -1.0                            # grows downward
    bv = ob.modifiers.new('edge', 'BEVEL')
    bv.width = 0.5 * MM
    bv.segments = 3
    bv.limit_method = 'ANGLE'
    return ob


def _rubber(nt, p, coord, rough=(0.62, 0.78)):
    """Matt, slightly uneven surface with a fine grain; returns the bump normal."""
    nt.links.new(_map(nt, _noise(nt, coord, 25.0, 3.0), *rough), p.inputs['Roughness'])
    return _bump(nt, _noise(nt, coord, 2500.0), 30e-6, 0.25)


def esd_mat(size=MAT_SIZE):
    ob = mat_slab('bench_mat', size)
    m, p = _material('bench_esd_mat', ESD_BLUE, rough=0.72, spec=0.35)
    nt = m.node_tree
    coord = nt.nodes.new('ShaderNodeTexCoord').outputs['Object']
    nt.links.new(_rubber(nt, p, coord), p.inputs['Normal'])
    ob.data.materials.append(m)
    return ob


def cutting_mat(size=MAT_SIZE, print_png=None, wear_png=None, wear=0.35):
    """The cutting mat: print from a texture, dull PVC, and knife marks (wear 0..1: how much they show)."""
    print_png = Path(print_png or ASSET / 'cutting_mat_a3_print.png')
    wear_png = Path(wear_png or ASSET / 'cutting_mat_a3_wear.png')
    ob = mat_slab('bench_mat', size)
    m, p = _material('bench_cutting_mat', (0.018, 0.070, 0.040), rough=0.7, spec=0.3)
    nt = m.node_tree
    coord = nt.nodes.new('ShaderNodeTexCoord').outputs['Object']
    uv = nt.nodes.new('ShaderNodeMapping')      # object metres -> 0..1 over the face
    uv.inputs['Scale'].default_value = (1 / (size[0] * MM), 1 / (size[1] * MM), 1.0)
    uv.inputs['Location'].default_value = (0.5, 0.5, 0.0)
    nt.links.new(coord, uv.inputs['Vector'])

    def image(path, colour):
        t = nt.nodes.new('ShaderNodeTexImage')
        t.image = bpy.data.images.load(str(path), check_existing=True)
        if not colour:
            t.image.colorspace_settings.name = 'Non-Color'
        t.extension = 'EXTEND'
        nt.links.new(uv.outputs['Vector'], t.inputs['Vector'])
        return t.outputs['Color']

    face = image(print_png, True)
    marks = _math(nt, 'MULTIPLY', image(wear_png, False), wear)
    col = nt.nodes.new('ShaderNodeMix')         # a knife mark shows a little lighter
    col.data_type = 'RGBA'
    col.inputs['B'].default_value = (0.20, 0.30, 0.22, 1.0)
    nt.links.new(face, col.inputs['A'])
    nt.links.new(_math(nt, 'MULTIPLY', marks, 0.5), col.inputs['Factor'])
    nt.links.new(col.outputs['Result'], p.inputs['Base Color'])
    grain = _rubber(nt, p, coord, rough=(0.60, 0.76))
    nt.links.new(_bump(nt, _math(nt, 'SUBTRACT', 1.0, marks), 40e-6, 0.6, grain), p.inputs['Normal'])
    ob.data.materials.append(m)
    return ob


def optical_table(centre_mm, size=TABLE_SIZE, pitch=PITCH):
    """Table top (a plane, its upper face at z = 0 of the returned object) and a dark slab under it for the sides.
    The holes sit on world multiples of the pitch; the table is shifted so that its edges fall half a pitch from them."""
    w, h, t = size
    x0 = (round((centre_mm[0] - w / 2) / pitch - 0.5) + 0.5) * pitch
    y0 = (round((centre_mm[1] - h / 2) / pitch - 0.5) + 0.5) * pitch
    cx, cy = (x0 + w / 2) * MM, (y0 + h / 2) * MM
    me = bpy.data.meshes.new('bench_table_top')
    bm = bmesh.new()
    bm.faces.new([bm.verts.new((sx * w / 2 * MM, sy * h / 2 * MM, 0.0)) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))])
    bm.to_mesh(me)
    bm.free()
    top = bpy.data.objects.new('bench_table_top', me)
    top.location = (cx, cy, 0.0)
    m, p = _material('bench_optical_table', STEEL, metallic=1.0, rough=0.33)
    nt = m.node_tree
    pos = nt.nodes.new('ShaderNodeNewGeometry').outputs['Position']
    xyz = nt.nodes.new('ShaderNodeSeparateXYZ')
    nt.links.new(pos, xyz.inputs['Vector'])
    cell = []
    for ax in ('X', 'Y'):                       # distance to the nearest grid line along each axis, metres
        f = _math(nt, 'FRACT', _math(nt, 'ADD', _math(nt, 'DIVIDE', xyz.outputs[ax], pitch * MM), 0.5))
        cell.append(_math(nt, 'MULTIPLY', _math(nt, 'SUBTRACT', f, 0.5), pitch * MM))
    r = _math(nt, 'SQRT', _math(nt, 'ADD', _math(nt, 'MULTIPLY', cell[0], cell[0]), _math(nt, 'MULTIPLY', cell[1], cell[1])))
    hole = _map(nt, r, 1.0, 0.0, 0.0025, 0.0027)                    # 1 inside the tapped hole
    rim = _map(nt, r, 0.0, 1.0, 0.0024, 0.0034, smooth=True)        # the chamfer round it
    col = nt.nodes.new('ShaderNodeMix')
    col.data_type = 'RGBA'
    col.inputs['A'].default_value = (*STEEL, 1.0)
    col.inputs['B'].default_value = (0.012, 0.012, 0.012, 1.0)
    nt.links.new(hole, col.inputs['Factor'])
    nt.links.new(col.outputs['Result'], p.inputs['Base Color'])
    nt.links.new(_math(nt, 'SUBTRACT', 1.0, hole), p.inputs['Metallic'])
    stretch = nt.nodes.new('ShaderNodeMapping')                     # brushing: streaks along X
    stretch.inputs['Scale'].default_value = (6.0, 900.0, 1.0)
    nt.links.new(pos, stretch.inputs['Vector'])
    brush = _noise(nt, stretch.outputs['Vector'], 5.0, 4.0)
    nt.links.new(_math(nt, 'MAXIMUM', _map(nt, brush, 0.24, 0.42), _math(nt, 'MULTIPLY', hole, 0.7)), p.inputs['Roughness'])
    nt.links.new(_bump(nt, brush, 15e-6, 0.08, _bump(nt, rim, 0.0009)), p.inputs['Normal'])
    me.materials.append(m)
    sm = bpy.data.meshes.new('bench_table_slab')
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bm.to_mesh(sm)
    bm.free()
    slab = bpy.data.objects.new('bench_table_slab', sm)
    slab.scale = (w * MM, h * MM, t * MM)
    slab.location = (cx, cy, -t * MM / 2 - 0.0002)
    sm.materials.append(_material('bench_table_side', (0.015, 0.015, 0.017), rough=0.45, spec=0.4)[0])
    return top, slab


def workbench_table(centre_mm, size=WORKBENCH_SIZE):
    """Glued butcher-block wooden electronics workbench top, upper face at z = 0."""
    w, d, t = (v * MM for v in size)
    me = bpy.data.meshes.new('bench_workbench_top')
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co = Vector((v.co.x * w, v.co.y * d, (v.co.z - 0.5) * t))
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new('bench_workbench_top', me)
    ob.location = (centre_mm[0] * MM, (centre_mm[1] + 120.0) * MM, 0.0)
    bv = ob.modifiers.new('edge', 'BEVEL')
    bv.width, bv.segments, bv.limit_method = 2.5 * MM, 3, 'ANGLE'
    m, p = _material('bench_workbench_wood', WOOD[0], rough=0.42, spec=0.35)
    nt = m.node_tree
    sep = nt.nodes.new('ShaderNodeSeparateXYZ')
    nt.links.new(nt.nodes.new('ShaderNodeTexCoord').outputs['Object'], sep.inputs[0])
    x, y = sep.outputs['X'], sep.outputs['Y']
    across = _math(nt, 'DIVIDE', y, STAVE * MM)
    row = _math(nt, 'FLOOR', across)
    shift = nt.nodes.new('ShaderNodeTexWhiteNoise')
    shift.noise_dimensions = '1D'
    nt.links.new(row, shift.inputs['W'])
    along = _math(nt, 'ADD', _math(nt, 'DIVIDE', x, PIECE), _math(nt, 'MULTIPLY', shift.outputs['Value'], 9.0))
    piece = _math(nt, 'FLOOR', along)
    key = nt.nodes.new('ShaderNodeCombineXYZ')
    nt.links.new(row, key.inputs['X'])
    nt.links.new(piece, key.inputs['Y'])
    tone = nt.nodes.new('ShaderNodeTexWhiteNoise')
    tone.noise_dimensions = '2D'
    nt.links.new(key.outputs['Vector'], tone.inputs['Vector'])
    tone = tone.outputs['Value']
    grain_at = nt.nodes.new('ShaderNodeCombineXYZ')
    nt.links.new(_math(nt, 'ADD', _math(nt, 'MULTIPLY', x, 2.2), _math(nt, 'MULTIPLY', tone, 40.0)), grain_at.inputs['X'])
    nt.links.new(_math(nt, 'MULTIPLY', y, 150.0), grain_at.inputs['Y'])
    grain = _noise(nt, grain_at.outputs['Vector'], 1.0, 5.0)
    fine_at = nt.nodes.new('ShaderNodeCombineXYZ')
    nt.links.new(_math(nt, 'MULTIPLY', x, 14.0), fine_at.inputs['X'])
    nt.links.new(_math(nt, 'MULTIPLY', y, 900.0), fine_at.inputs['Y'])
    fine = _noise(nt, fine_at.outputs['Vector'], 1.0, 2.0)
    shade = _math(nt, 'ADD', _math(nt, 'ADD', _math(nt, 'MULTIPLY', tone, 0.55), _math(nt, 'MULTIPLY', grain, 0.60)),
                  _math(nt, 'MULTIPLY', fine, 0.25))
    wood = nt.nodes.new('ShaderNodeMix')
    wood.data_type = 'RGBA'
    nt.links.new(_map(nt, shade, 0.0, 1.0, 0.35, 1.05), wood.inputs[0])
    wood.inputs[6].default_value, wood.inputs[7].default_value = (*WOOD[0], 1.0), (*WOOD[1], 1.0)
    fy = _math(nt, 'FRACT', across)
    fx = _math(nt, 'FRACT', along)
    gap_y = _math(nt, 'LESS_THAN', _math(nt, 'MINIMUM', fy, _math(nt, 'SUBTRACT', 1.0, fy)), 0.25 / STAVE)
    gap_x = _math(nt, 'LESS_THAN', _math(nt, 'MINIMUM', fx, _math(nt, 'SUBTRACT', 1.0, fx)), 0.0002 / PIECE)
    seam = _math(nt, 'MAXIMUM', gap_y, gap_x)
    dark = nt.nodes.new('ShaderNodeMix')
    dark.data_type = 'RGBA'
    nt.links.new(_math(nt, 'MULTIPLY', seam, 0.7), dark.inputs[0])
    nt.links.new(wood.outputs[2], dark.inputs[6])
    dark.inputs[7].default_value = (0.012, 0.007, 0.004, 1.0)
    nt.links.new(dark.outputs[2], p.inputs['Base Color'])
    nt.links.new(_map(nt, grain, 0.36, 0.52), p.inputs['Roughness'])
    nt.links.new(_bump(nt, _math(nt, 'SUBTRACT', _math(nt, 'MULTIPLY', fine, 0.3), seam), 60e-6, 0.5), p.inputs['Normal'])
    me.materials.append(m)
    return (ob,)


def build(scene, centre_mm, top_z, stage='optical-table', mat='cutting-mat', wear=0.35):
    """Build stage ('optical-table', 'workbench', or 'studio') with optional mat ('cutting-mat', 'esd', or 'none').
    top_z (metres) is the top surface under the board. Returns the parent empty ('bench')."""
    rig = bpy.data.objects.new('bench', None)
    scene.collection.objects.link(rig)
    obs = []
    mat_thickness = 0.0
    if mat == 'cutting-mat':
        m = cutting_mat(size=MAT_SIZE, wear=wear)
        m.location = (centre_mm[0] * MM, centre_mm[1] * MM, 0.0)
        obs.append(m)
        mat_thickness = MAT_SIZE[2] * MM
    elif mat == 'esd':
        esd_size = WORKBENCH_ESD_SIZE if stage == 'workbench' else MAT_SIZE
        m = esd_mat(size=esd_size)
        m.location = (centre_mm[0] * MM, centre_mm[1] * MM, 0.0)
        obs.append(m)
        mat_thickness = esd_size[2] * MM
    elif mat != 'none':
        raise ValueError(f'unknown mat: {mat}')

    table_obs = ()
    if stage == 'optical-table':
        table_obs = optical_table(centre_mm)
    elif stage == 'workbench':
        table_obs = workbench_table(centre_mm)
    elif stage != 'studio':
        raise ValueError(f'unknown stage: {stage}')

    for ob in table_obs:
        ob.location.z -= mat_thickness
        obs.append(ob)
    for ob in obs:
        scene.collection.objects.link(ob)
        ob.parent = rig
    rig.location.z = top_z
    return rig
