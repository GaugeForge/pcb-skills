# blender -b --factory-startup -P make_blend.py [-- --wear 0.35]
#
# Save the cutting mat alone as cutting_mat_a3.blend next to this file: the object "cutting_mat" (450 x 300 x 2 mm,
# origin at the middle of its upper face, lying below z = 0), its material and the two textures, referenced by
# relative path. To use it elsewhere: File > Append > cutting_mat_a3.blend > Object > cutting_mat (keep the two PNG
# files next to the .blend), or copy this folder. Run make_print.py first if the textures are missing.
import sys
from pathlib import Path

import bpy

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
import bench  # noqa: E402

argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
wear = float(argv[argv.index('--wear') + 1]) if '--wear' in argv else 0.35
bpy.ops.wm.read_factory_settings(use_empty=True)
mat = bench.cutting_mat(wear=wear)
mat.name = 'cutting_mat'
bpy.context.scene.collection.objects.link(mat)
mat.asset_mark()
out = HERE / 'cutting_mat_a3.blend'
bpy.ops.wm.save_as_mainfile(filepath=str(out))
bpy.ops.file.make_paths_relative()
bpy.ops.wm.save_mainfile()
print('wrote', out)
