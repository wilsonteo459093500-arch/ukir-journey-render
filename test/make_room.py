"""测试用的假房间（不是客户的东西）：4 x 3 m、2.8 m 高的房间，一面墙开窗、一个柜子、两个 SketchUp 式的「场景视角」空节点。
python3 test/make_room.py 输出.glb"""
import bpy, sys
out = sys.argv[-1]
bpy.ops.wm.read_factory_settings(use_empty=True)
def box(name, loc, size, color):
    bpy.ops.mesh.primitive_cube_add(location=loc)
    o = bpy.context.active_object
    o.name = name
    o.scale = (size[0] / 2, size[1] / 2, size[2] / 2)
    m = bpy.data.materials.new(name + '_mat')
    m.use_nodes = True
    m.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value = (*color, 1)
    o.data.materials.append(m)
    return o
W, D, H = 4.0, 3.0, 2.8
box('floor', (0, 0, -0.05), (W, D, 0.1), (0.5, 0.35, 0.2))
box('ceiling', (0, 0, H + 0.05), (W, D, 0.1), (0.9, 0.9, 0.9))
box('wall_n', (0, D / 2 + 0.05, H / 2), (W, 0.1, H), (0.85, 0.85, 0.8))
box('wall_e', (W / 2 + 0.05, 0, H / 2), (0.1, D, H), (0.85, 0.85, 0.8))
box('wall_w', (-W / 2 - 0.05, 0, H / 2), (0.1, D, H), (0.85, 0.85, 0.8))
# 南墙开一个窗：左右两块 + 上下两块，中间一块玻璃
box('wall_s_l', (-1.4, -D / 2 - 0.05, H / 2), (1.2, 0.1, H), (0.85, 0.85, 0.8))
box('wall_s_r', (1.4, -D / 2 - 0.05, H / 2), (1.2, 0.1, H), (0.85, 0.85, 0.8))
box('wall_s_b', (0, -D / 2 - 0.05, 0.45), (1.6, 0.1, 0.9), (0.85, 0.85, 0.8))
box('wall_s_t', (0, -D / 2 - 0.05, 2.55), (1.6, 0.1, 0.5), (0.85, 0.85, 0.8))
g = box('window glass', (0, -D / 2 - 0.05, 1.6), (1.6, 0.02, 1.4), (0.8, 0.9, 1.0))
g.active_material.name = 'Glass'
g.active_material.node_tree.nodes['Principled BSDF'].inputs['Alpha'].default_value = 0.2
box('cabinet AG357', (1.2, D / 2 - 0.3, 1.0), (1.4, 0.6, 2.0), (0.75, 0.65, 0.53))
for name, loc in (('Scene 1', (-1.0, 0.0, 1.5)), ('Scene 2', (0.8, -0.6, 1.5))):
    e = bpy.data.objects.new(name, None)
    e.location = loc
    bpy.context.scene.collection.objects.link(e)
bpy.ops.export_scene.gltf(filepath=out, export_format='GLB')
print('wrote', out)
