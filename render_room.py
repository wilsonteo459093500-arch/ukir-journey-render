"""Dream House Journey 第 1 阶段：把一个房间的 .glb 算成「光线追踪 360」的 6 个面（2026-11-26）

只在开发机 / 以后的算图机上跑，不进网页。用 pip 装的 Blender（`pip install bpy`）：

    python3 render_room.py -- 书房.glb 输出资料夹 [--cam x,y,z] [--face 1024] [--samples 32] [--fov 96]

2026-11-27 第 2b 阶段（云端算 360，GitHub Actions 跑，见 worker.py）加：
    --view-name "Scene 10"   站在 SketchUp 的这个场景视角（导出成同名的空节点）
    --view-at x,y,z          找不到那个名字时站这里（glTF 坐标，Y 朝上；程序转成 Blender 的 Z 朝上）
    --prep 档.blend          只读档 + 修材料，存成 .blend 就停（整屋档读一次要 2 分多；同一个档的几个房间读一次就好）
    输入档是 .blend → 直接打开（跳过读 .glb 和修材料）
    结束码：2 = 读不了这个档、3 = 找不到视角、4 = 档里没有东西（worker.py 照这个告诉设计师原因）
    进度：印「[journey] stage <名字>」和「[journey] <面> <秒>s」给 worker.py 读

做法（样片比过、用户 2026-11-26 选的）：
- 所有材料 metallic 归零、拿掉贴图的透明通道（SketchUp 导出常把这两个弄坏，会变黑 / 变透明）
- 玻璃改成「光能穿过」；每个窗口放一盏面光（日光色）当窗光；天花板中间一盏暖色面光
- 色彩用 Khronos PBR Neutral（不改颜色的那种，柜子颜色才对得上）；先用小图量亮度再定曝光
- 6 个面：每面 fov 度（默认 96，比 90 多一点，拼的时候接缝可以羽化）
- 默认每面 1024 px、32 个采样 + 降噪：4 核机器一个房间约 7 分钟（128 个采样要 27 分钟，看起来差不多；AI 本来就会重画纹理）
- 每个面另出：材料分区图（每种材料一个纯色，给程序比对用）、法线图（描线条图用）
- materials.json：每种材料的名字、原本的颜色（有贴图的用贴图平均色）、分区色

输出：face_<px|nx|py|ny|pz|nz>.png / id_<面>.png / nrm_<面>.png / materials.json / render.json
坐标：Blender 的世界坐标（Z 朝上）。面的方向表跟 src/journey/cube.js 的 FACES 一模一样（有测试对）。
"""
import bpy, sys, os, json, math, time, colorsys
from mathutils import Vector, Matrix

# 跟 src/journey/cube.js 的 FACES 一样：forward / up（right = forward × up）
FACES = {
    'px': ((1, 0, 0), (0, 0, 1)),
    'nx': ((-1, 0, 0), (0, 0, 1)),
    'py': ((0, 1, 0), (0, 0, 1)),
    'ny': ((0, -1, 0), (0, 0, 1)),
    'pz': ((0, 0, 1), (0, -1, 0)),
    'nz': ((0, 0, -1), (0, 1, 0)),
}

GLASS_WORDS = ('glass', 'glazing', 'window', '玻璃', 'translucent', 'mirror_glass')


def parse_args():
    argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else sys.argv[1:]
    opts = {'cam': None, 'face': 1024, 'samples': 32, 'fov': 96.0, 'exposure': None, 'quick': False, 'ids_only': False, 'board': None,
            'view_name': None, 'view_at': None, 'prep': None}
    pos = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == '--cam':
            opts['cam'] = [float(v) for v in argv[i + 1].split(',')]; i += 2
        elif a in ('--face', '--samples'):
            opts[a[2:]] = int(argv[i + 1]); i += 2
        elif a in ('--fov', '--exposure'):
            opts[a[2:]] = float(argv[i + 1]); i += 2
        elif a == '--quick':
            opts['quick'] = True; i += 1
        elif a == '--board':
            opts['board'] = argv[i + 1]; i += 2
        elif a == '--view-name':
            opts['view_name'] = argv[i + 1]; i += 2
        elif a == '--view-at':
            opts['view_at'] = [float(v) for v in argv[i + 1].split(',')]; i += 2
        elif a == '--prep':
            opts['prep'] = argv[i + 1]; i += 2
        elif a == '--ids-only':
            opts['ids_only'] = True; i += 1
        else:
            pos.append(a); i += 1
    if opts['prep'] and len(pos) == 1:
        pos.append(os.path.dirname(os.path.abspath(opts['prep'])))
    if len(pos) < 2:
        sys.exit('用法：python3 render_room.py -- 房间.glb 输出资料夹 [--cam x,y,z] [--face 1024] [--samples 32] [--fov 96]')
    opts['glb'], opts['out'] = pos[0], pos[1]
    return opts


def principled(m):
    if not m or not m.use_nodes:
        return None
    for n in m.node_tree.nodes:
        if n.type == 'BSDF_PRINCIPLED':
            return n
    return None


def linear_to_srgb(c):
    return 12.92 * c if c <= 0.0031308 else 1.055 * (c ** (1 / 2.4)) - 0.055


def hex_of(rgb_linear):
    return '#' + ''.join('%02x' % max(0, min(255, round(linear_to_srgb(max(0.0, c)) * 255))) for c in rgb_linear[:3])


def texture_average(node_socket):
    """Base Color 接了贴图 → 贴图的平均色（线性）。找不到就回 None"""
    seen = set()
    stack = [l.from_node for l in node_socket.links]
    while stack:
        n = stack.pop()
        if n in seen:
            continue
        seen.add(n)
        if n.type == 'TEX_IMAGE' and n.image:
            img = n.image
            try:
                w, h = img.size
                if w * h == 0:
                    continue
                px = list(img.pixels[:])
                step = max(1, (w * h) // 20000) * 4
                r = g = b = 0.0
                k = 0
                for i in range(0, len(px), step):
                    r += px[i]; g += px[i + 1]; b += px[i + 2]; k += 1
                if k:
                    avg = (r / k, g / k, b / k)
                    # 8-bit 的 sRGB 贴图：Blender 给的 pixels 还是 sRGB 编码（实测跟原图一样），要先转线性，
                    # 不然 hex_of 又编码一次 → 颜色变很浅（AG150 鼠尾草绿 #9ea083 被写成 #ced0bd）
                    if img.colorspace_settings.name.lower().startswith('srgb') and not img.is_float:
                        avg = tuple(srgb_to_linear(c) for c in avg)
                    return avg, img.name
            except Exception:
                continue
        for inp in n.inputs:
            for l in inp.links:
                stack.append(l.from_node)
    return None


def is_glass(m, bsdf):
    name = (m.name or '').lower()
    if any(w in name for w in GLASS_WORDS):
        return True
    if bsdf is not None:
        a = bsdf.inputs['Alpha']
        if not a.is_linked and a.default_value < 0.6:
            return True
        t = bsdf.inputs.get('Transmission Weight')
        if t is not None and not t.is_linked and t.default_value > 0.5:
            return True
    return False


def id_color(i):
    """第 i 种材料的分区色：6×6×6 格子上的点（每格差 51，0–255），不用黑色。
    书房真档案有 141 种材料，原本照色相散开的颜色太接近，天花板被认成别的材料（一片黄点）"""
    k = i + 1  # 0 = 黑，留给背景
    if k >= 216:
        k = 1 + (k % 215)
    r, g, b = (k // 36) % 6, (k // 6) % 6, k % 6
    # 打散一点：相邻编号不要只差一格（不影响分得开）
    return (r * 51 / 255, g * 51 / 255, b * 51 / 255)


def fix_materials():
    """metallic 归零、拿掉透明通道、玻璃让光穿过；记下每种材料的颜色"""
    mats = []
    used = set()
    for o in bpy.data.objects:
        if o.type == 'MESH':
            for s in o.material_slots:
                if s.material:
                    used.add(s.material.name)
    for idx, m in enumerate(sorted((bpy.data.materials[n] for n in used), key=lambda m: m.name)):
        bsdf = principled(m)
        glass = is_glass(m, bsdf)
        base = (0.8, 0.8, 0.8)
        tex = None
        if bsdf is not None:
            bc = bsdf.inputs['Base Color']
            if bc.is_linked:
                avg = texture_average(bc)
                if avg:
                    base, tex = avg
            else:
                base = tuple(bc.default_value[:3])
            met = bsdf.inputs['Metallic']
            for l in list(met.links):
                m.node_tree.links.remove(l)
            met.default_value = 0.0
            # 折射率：导入后每种材料都是 IOR 1000（书房 141 种全是）→ 菲涅尔反射接近 100%，每个面都像镜子
            # → 颜色洗白、深色木蒙灰、黑椅框变「银色」。一般材料 1.5、玻璃 1.45
            ior = bsdf.inputs.get('IOR')
            if ior is not None and not ior.is_linked and (ior.default_value > 3 or ior.default_value < 1):
                ior.default_value = 1.45 if glass else 1.5
            al = bsdf.inputs['Alpha']
            for l in list(al.links):
                m.node_tree.links.remove(l)
            if glass:
                # 玻璃：几乎全透明（光和视线都穿过去），留一点反光
                al.default_value = 0.08
                bsdf.inputs['Roughness'].default_value = 0.05
            else:
                al.default_value = 1.0
                # 稍微哑光一点：SketchUp 导出的 roughness 0.5–0.6 偏亮面；板材、木皮、墙漆接近哑光
                rg = bsdf.inputs['Roughness']
                if not rg.is_linked:
                    rg.default_value = max(rg.default_value, 0.6)
        rgb = id_color(idx)
        m.diffuse_color = (*rgb, 1.0)  # Workbench 分区图用
        mats.append({
            'name': m.name, 'color': hex_of(base), 'textured': bool(tex), 'texture': tex,
            'glass': glass, 'id': '#' + ''.join('%02x' % round(c * 255) for c in rgb),
        })
    return mats


def clear_custom_normals():
    """拿掉 SketchUp 带出来的「面朝哪边」（custom normals）。书房真档案 5% 的点朝反了（SketchUp 的「背面」），
    朝墙里那一面收不到光 → 绿山墙壁龛整块黑（白模也黑）。拿掉以后 Cycles 自己按几何算、两面都照得到"""
    n = 0
    for ob in bpy.data.objects:
        if ob.type == 'MESH' and 'custom_normal' in ob.data.attributes:
            ob.data.attributes.remove(ob.data.attributes['custom_normal'])
            n += 1
    return n


GLOW_WORDS = ('glow', 'lamp', 'downlight', 'led', '灯', 'bulb')


def light_up_fixtures():
    """灯具的发光面（材料名有 glow / lamp / led / 灯…，例：D02_Buttercup_Glow = 天花筒灯的灯片）→ 真的发光。
    只点模型里本来就有的灯，不自己加灯带（设计没画的不编）"""
    lit = []
    for m in bpy.data.materials:
        nm = (m.name or '').lower()
        if not any(w in nm for w in GLOW_WORDS):
            continue
        b = principled(m)
        if b is None:
            continue
        b.inputs['Emission Color'].default_value = (1.0, 0.86, 0.66, 1)  # 3000K 暖光
        b.inputs['Emission Strength'].default_value = 25.0
        lit.append(m.name)
    return lit


def window_direction(cam, n=72):
    """从相机水平射一圈：射出房间（没打到东西、或打到透明玻璃后出去）最多的方向 = 窗。回单位向量或 None"""
    dg = bpy.context.evaluated_depsgraph_get()
    sc = bpy.context.scene
    best, open_dirs = None, []
    for k in range(n):
        a = 2 * math.pi * k / n
        for z in (0.0, 0.15):
            d = Vector((math.sin(a), math.cos(a), z)).normalized()
            o_ = cam.copy()
            escaped = False
            for _ in range(6):
                ok, loc, nrm, idx, ob, mx = sc.ray_cast(dg, o_, d)
                if not ok:
                    escaped = True
                    break
                slot = ob.material_slots[ob.data.polygons[idx].material_index] if ob.material_slots else None
                mat = slot.material if slot else None
                if mat is None or not is_glass(mat, principled(mat)):
                    break
                o_ = loc + d * 1e-3
            if escaped:
                open_dirs.append(Vector((d.x, d.y, 0)))
    if not open_dirs:
        return None
    v = sum(open_dirs, Vector((0, 0, 0)))
    return v.normalized() if v.length > 1e-6 else None


def add_sun(win_dir):
    """暖色太阳从窗那边斜照进来（设计效果图都是下午暖阳 + 百叶阴影）。没找到窗就不加"""
    if win_dir is None:
        return False
    l = bpy.data.lights.new('sun', 'SUN')
    l.energy = 4.0
    l.color = (1.0, 0.86, 0.70)
    l.angle = math.radians(1.5)
    o = bpy.data.objects.new('sun', l)
    bpy.context.scene.collection.objects.link(o)
    # 光往屋里、往下 30°，再偏一点点侧面，阴影才斜
    side = Vector((-win_dir.y, win_dir.x, 0)) * 0.35
    toward = (-win_dir + side).normalized()
    d = Vector((toward.x * math.cos(math.radians(30)), toward.y * math.cos(math.radians(30)), -math.sin(math.radians(30))))
    o.matrix_world = look_rotation(d).to_4x4()
    return True


def hex_to_linear(h):
    h = h.lstrip('#')
    return tuple(srgb_to_linear(int(h[i:i + 2], 16) / 255) for i in (0, 2, 4))


def tint_to_board(mats, board):
    """材料名里有溪岸板材编号（AG357…）的，把贴图整体调到「提案材料页那块板」的颜色（纹理留着）。
    书房真档案：SketchUp 里 AG357 麦浪橡的贴图是 #a0927e（偏灰偏暗），提案材料页的板是 #c0a789 → 柜子看起来不对。
    board = {'AG357': '#c0a789', …}（从提案的材料页读）。回调过的编号"""
    done = []
    for d in mats:
        code = next((c for c in board if c.lower() in d['name'].lower()), None)
        if not code:
            continue
        m = bpy.data.materials.get(d['name'])
        b = principled(m)
        if b is None:
            continue
        cur = hex_to_linear(d['color'])
        tgt = hex_to_linear(board[code])
        ratio = [t / max(c, 1e-4) for t, c in zip(tgt, cur)]
        bc = b.inputs['Base Color']
        nt = m.node_tree
        if bc.is_linked:
            src = bc.links[0].from_socket
            mul = nt.nodes.new('ShaderNodeVectorMath')
            mul.operation = 'MULTIPLY'
            mul.inputs[1].default_value = ratio
            nt.links.new(src, mul.inputs[0])
            nt.links.new(mul.outputs['Vector'], bc)
        else:
            bc.default_value = (*tgt, 1)
        d['model_color'] = d['color']
        d['color'] = board[code]
        d['board'] = code
        done.append(code)
    return done


def hide_proxies(max_polys=60, min_detail=1000, cover=0.5, min_side=0.15):
    """SketchUp 组件里藏着的「替身方块」：一个很简单、实心的盒子（≤ 60 面、每边 ≥ 15 cm），
    跟同一个组件里很细的东西（≥ 1000 面）差不多大、包着它。
    3D Warehouse 的家具常带一个（放在隐藏的标签上），SketchUp 里看不到，但导出 .glb 不带「隐藏」→ 椅子外面多一个白色方框
    （书房真档案：3 张椅子各一个，36 面、0.57×0.41×0.71 m，比椅子低 10 cm、偏 10 cm，只重叠 64%）。只藏，不删；名字记进 render.json 给设计师看。
    第一次的规则（只看同一层组件）抓错了书上的小贴纸、漏了椅子方框 → 改成「两层以内有共同的组件」+ 实心 + 大小差不多"""
    def bb(o):
        pts = [o.matrix_world @ Vector(c) for c in o.bound_box]
        return Vector([min(p[i] for p in pts) for i in range(3)]), Vector([max(p[i] for p in pts) for i in range(3)])

    def ups(o, n=2):
        out, g = set(), o.parent
        for _ in range(n):
            if g is None:
                break
            out.add(g.name)
            g = g.parent
        return out

    vol = lambda lo, hi: max(1e-9, (hi.x - lo.x) * (hi.y - lo.y) * (hi.z - lo.z))
    meshes = [o for o in bpy.data.objects if o.type == 'MESH']
    details = [(o, *bb(o), ups(o)) for o in meshes if len(o.data.polygons) >= min_detail]
    hidden = []
    for o in meshes:
        if len(o.data.polygons) > max_polys:
            continue
        lo, hi = bb(o)
        if min(hi - lo) < min_side:
            continue
        mine = ups(o)
        for s_, slo, shi, sups in details:
            if not (mine & sups):
                continue
            ilo = Vector([max(lo[i], slo[i]) for i in range(3)])
            ihi = Vector([min(hi[i], shi[i]) for i in range(3)])
            if any(ihi[i] <= ilo[i] for i in range(3)):
                continue
            inter = vol(ilo, ihi)
            ratio = vol(lo, hi) / vol(slo, shi)
            if inter / vol(lo, hi) >= cover and 0.5 <= ratio <= 2.0:
                o.hide_render = True
                hidden.append({'name': o.name, 'wraps': s_.name, 'polys': len(o.data.polygons), 'size_m': [round(hi[i] - lo[i], 2) for i in range(3)]})
                break
    return hidden


def clearance(cam):
    """相机四周（26 个方向）最近的东西有多远"""
    dg = bpy.context.evaluated_depsgraph_get()
    sc = bpy.context.scene
    best = 99.0
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                if dx == dy == dz == 0:
                    continue
                ok, loc, *_ = sc.ray_cast(dg, cam, Vector((dx, dy, dz)).normalized(), distance=2.0)
                if ok:
                    best = min(best, (loc - cam).length)
    return best


def floor_gap(cam):
    """相机正下方多远打到东西（地板应该是 1.5 m 左右；打到床 / 桌子就很近）"""
    dg = bpy.context.evaluated_depsgraph_get()
    ok, loc, *_ = bpy.context.scene.ray_cast(dg, cam, Vector((0, 0, -1)), distance=3.0)
    return (cam - loc).length if ok else 3.0


def safe_camera(cam, need=0.3, floor_need=1.2, step=0.15, reach=2.1):
    """相机要站在「空地」上：四周 30 cm 内没东西，正下方 1.2 m 以上才打到东西（站在地上，不是飘在床上）。
    整屋真档案的卧室：视角的中间点刚好在床上面 → 360 下半部全是床单；客房的视角贴着窗把手 → 往上看整片黑。
    不行就在附近 2 m 内找最近的空地。高度不动。回 (新位置, 挪了多少米)"""
    def good(p):
        return clearance(p) >= need and floor_gap(p) >= floor_need
    if good(cam):
        return cam, 0.0
    n = int(reach / step)
    cands = sorted(((i * step) ** 2 + (j * step) ** 2, i, j) for i in range(-n, n + 1) for j in range(-n, n + 1))
    for _, i, j in cands:
        p = cam + Vector((i * step, j * step, 0))
        if good(p):
            return p, round((p - cam).length, 2)
    return cam, 0.0


def room_extent(cam, reach=12.0):
    """整屋档：从相机往四周、上下射线，量出「这个房间」的外框（打到第一面墙 / 天花 / 地板为止）。
    单房间档量出来跟整个档差不多；整屋档才不会把天花板灯放到屋顶上"""
    dg = bpy.context.evaluated_depsgraph_get()
    sc = bpy.context.scene
    lo, hi = cam.copy(), cam.copy()
    dirs = [Vector((math.cos(a), math.sin(a), 0)) for a in (k * math.pi / 8 for k in range(16))] + [Vector((0, 0, 1)), Vector((0, 0, -1))]
    for d in dirs:
        ok, loc, *_ = sc.ray_cast(dg, cam, d, distance=reach)
        p = loc if ok else cam + d * min(reach, 4.0)
        lo = Vector(map(min, lo, p))
        hi = Vector(map(max, hi, p))
    return lo, hi


def scene_bounds():
    lo = Vector((1e9, 1e9, 1e9)); hi = Vector((-1e9, -1e9, -1e9))
    for o in bpy.data.objects:
        if o.type != 'MESH':
            continue
        for c in o.bound_box:
            w = o.matrix_world @ Vector(c)
            lo = Vector(map(min, lo, w)); hi = Vector(map(max, hi, w))
    return lo, hi


def glass_panels():
    """每个有玻璃的物体 → 它玻璃面的外框（世界坐标）"""
    out = []
    for o in bpy.data.objects:
        if o.type != 'MESH':
            continue
        gi = {i for i, s in enumerate(o.material_slots) if s.material and is_glass(s.material, principled(s.material))}
        if not gi:
            continue
        pts = []
        nsum = Vector((0, 0, 0))
        mw = o.matrix_world
        for p in o.data.polygons:
            if p.material_index in gi:
                for v in p.vertices:
                    pts.append(mw @ o.data.vertices[v].co)
                nsum += (mw.to_3x3() @ p.normal) * p.area
        if pts:
            lo = Vector(map(min, *pts)) if len(pts) > 1 else pts[0]
            hi = Vector(map(max, *pts)) if len(pts) > 1 else pts[0]
            out.append((lo, hi, nsum))
    return out


def add_area(name, loc, size_x, size_y, rot_matrix, power, color, portal=False):
    l = bpy.data.lights.new(name, 'AREA')
    l.shape = 'RECTANGLE'
    l.size, l.size_y = max(size_x, 0.05), max(size_y, 0.05)
    l.energy = power
    l.color = color
    if portal and hasattr(l, 'cycles'):
        try:
            l.cycles.is_portal = True
        except Exception:
            pass
    o = bpy.data.objects.new(name, l)
    bpy.context.scene.collection.objects.link(o)
    o.matrix_world = Matrix.Translation(loc) @ rot_matrix.to_4x4()
    o.visible_camera = False  # 面光的背面在镜头里是黑的；只要光，不要看到灯
    o.visible_glossy = False
    return o


def look_rotation(forward, up_hint=Vector((0, 0, 1))):
    """面光 / 相机的 -Z 朝 forward"""
    f = forward.normalized()
    if abs(f.dot(up_hint)) > 0.99:
        up_hint = Vector((0, 1, 0))
    r = f.cross(up_hint).normalized()
    u = r.cross(f).normalized()
    return Matrix((r, u, -f)).transposed()


def is_window(plo, phi, lo, hi, edge=0.4):
    """真的窗：够大（≥ 0.3 m²、高 ≥ 0.5 m）、竖的、贴着房间外框（离外墙 edge 米以内）。
    花瓶、玻璃罩、柜子玻璃门都不算（书房真档案有 26 块玻璃，没有一块是窗）"""
    d = phi - plo
    horiz = max(d.x, d.y)
    if d.z < 0.5 or horiz * d.z < 0.3 or min(d.x, d.y) > 0.2:
        return False
    c = (plo + phi) / 2
    return min(c.x - lo.x, hi.x - c.x, c.y - lo.y, hi.y - c.y) <= edge


def add_lights(lo, hi, cam):
    center = (lo + hi) / 2
    panels = [p for p in glass_panels() if is_window(p[0], p[1], lo, hi)]
    for k, (plo, phi, n) in enumerate(panels):
        c = (plo + phi) / 2
        d = phi - plo
        # 朝屋里：从窗口指向房间中心的水平方向（玻璃法线正反不可靠）
        inward = Vector((cam.x - c.x, cam.y - c.y, 0))
        if inward.length < 1e-6:
            inward = Vector((0, 1, 0))
        # 窗是竖的：宽 = 水平方向较大的那边
        horiz = max(abs(d.x), abs(d.y))
        if abs(d.x) > abs(d.y):
            inward = Vector((0, 1 if inward.y > 0 else -1, 0))
        else:
            inward = Vector((1 if inward.x > 0 else -1, 0, 0))
        area = max(horiz * d.z, 0.1)
        add_area(f'window{k}', c + inward * 0.05, horiz, max(d.z, 0.1), look_rotation(inward), 40 * area, (1.0, 0.98, 0.95))
        add_area(f'portal{k}', c - inward * 0.02, horiz, max(d.z, 0.1), look_rotation(inward), 0, (1, 1, 1), portal=True)
    # 天花板暖光：房间中间、天花板下 5 cm，房间 40% 大
    w, dpt = (hi.x - lo.x), (hi.y - lo.y)
    top = Vector((cam.x, cam.y, hi.z - 0.08))
    add_area('ceiling', top, w * 0.4, dpt * 0.4, look_rotation(Vector((0, 0, -1))), 25 * w * dpt * 0.16 + 20, (1.0, 0.82, 0.62))
    return len(panels)


def setup_world():
    w = bpy.data.worlds.new('sky') if not bpy.context.scene.world else bpy.context.scene.world
    bpy.context.scene.world = w
    w.use_nodes = True
    bg = next(n for n in w.node_tree.nodes if n.type == 'BACKGROUND')
    # 中性白（相当于照片调好白平衡）：偏蓝的天会把棕色地板压成灰、米色柜子变蓝灰（书房真档案实测）
    bg.inputs['Color'].default_value = (1.0, 0.96, 0.90, 1)
    bg.inputs['Strength'].default_value = 10.0  # 外面比屋里亮很多：窗外看出去是白亮的天


def make_camera(cam_pos, fov):
    c = bpy.data.cameras.new('cam')
    c.type = 'PERSP'
    c.sensor_fit = 'HORIZONTAL'
    c.angle = math.radians(fov)
    c.clip_start = 0.02
    o = bpy.data.objects.new('cam', c)
    bpy.context.scene.collection.objects.link(o)
    bpy.context.scene.camera = o
    o.location = cam_pos
    return o


def aim(cam, face):
    f, u = (Vector(v) for v in FACES[face])
    r = f.cross(u)
    rot = Matrix((r, u, -f)).transposed()
    cam.matrix_world = Matrix.Translation(cam.location) @ rot.to_4x4()


def set_cycles(scene, size, samples):
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    scene.cycles.max_bounces = 8
    scene.cycles.diffuse_bounces = 4
    scene.cycles.glossy_bounces = 3
    scene.cycles.transparent_max_bounces = 16
    scene.cycles.caustics_reflective = False
    scene.cycles.caustics_refractive = False
    scene.cycles.blur_glossy = 1.0
    scene.render.resolution_x = scene.render.resolution_y = size
    scene.render.resolution_percentage = 100
    scene.render.dither_intensity = 0  # 分区图的颜色要准，不加杂点
    scene.render.film_transparent = False
    scene.view_settings.view_transform = 'Khronos PBR Neutral'
    scene.view_settings.look = 'None'
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGB'
    scene.render.image_settings.color_depth = '8'


def auto_exposure(scene, cam, out):
    """先用小图算一圈（4 面）、量线性亮度的中位数，定曝光：中位数对到 0.18（标准中灰；书房真档案对过提案：0.25 时 麦浪橡 / 地板比板材亮 0.5 档、整张洗白）"""
    import array
    old = (scene.cycles.samples, scene.render.resolution_x, scene.render.image_settings.file_format)
    # 小图要算够、要降噪：16 个采样不降噪时一堆黑点，中位数偏低 → 曝光拉太高（书房真档案地板被洗成白色）
    scene.cycles.samples = 64
    scene.cycles.use_denoising = True
    scene.render.resolution_x = scene.render.resolution_y = 128
    scene.render.image_settings.file_format = 'OPEN_EXR'
    scene.render.image_settings.color_depth = '32'
    lum = []
    for face in ('px', 'nx', 'py', 'ny'):
        aim(cam, face)
        p = os.path.join(out, f'_probe_{face}.exr')
        scene.render.filepath = p
        bpy.ops.render.render(write_still=True)
        img = bpy.data.images.load(p)
        px = img.pixels[:]
        for i in range(0, len(px), 4):
            lum.append(0.2126 * px[i] + 0.7152 * px[i + 1] + 0.0722 * px[i + 2])
        bpy.data.images.remove(img)
        os.remove(p)
    lum.sort()
    med = lum[len(lum) // 2] if lum else 0.18
    # 两个算法取比较亮的那个：
    #  中位数对中灰 0.18（书房：地板洗白的问题靠它修）
    #  第 80 百分位（亮的墙、柜子；窗和太阳光斑在最亮的 10% 里，不算）对 0.6 → 白墙看起来是白的
    #  （整屋真档案的厨房：太阳斑很亮，只看中位数会把整张压暗、白墙变灰、深色胡桃反而变浅灰）
    p80 = lum[int(len(lum) * 0.8)] if lum else 0.6
    ev_med = math.log2(0.18 / max(med, 1e-4)) if med > 0 else 0
    ev_hi = math.log2(0.6 / max(p80, 1e-4)) if p80 > 0 else 0
    ev = max(-8, min(6, max(ev_med, ev_hi)))
    scene.cycles.samples, scene.render.resolution_x, _ = old
    scene.render.resolution_y = scene.render.resolution_x
    scene.cycles.use_denoising = True
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_depth = '8'
    return ev, med


def srgb_to_linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def flat_emission(m, rgb_srgb):
    """把材料换成纯色自发光（算分区图用；美图已经算完，不用还原）"""
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    em = nt.nodes.new('ShaderNodeEmission')
    em.inputs['Color'].default_value = (*[srgb_to_linear(c) for c in rgb_srgb], 1)
    em.inputs['Strength'].default_value = 1.0
    out = nt.nodes.new('ShaderNodeOutputMaterial')
    nt.links.new(em.outputs['Emission'], out.inputs['Surface'])


def render_ids(scene, cam, out, mats):
    """分区图（每种材料一个纯色、不反锯齿）+ 法线图。用 Cycles 1 个采样（Workbench 要显卡，云端没有）"""
    scene.cycles.samples = 1
    scene.cycles.use_denoising = False
    scene.cycles.pixel_filter_type = 'BOX'
    scene.cycles.filter_width = 0.01
    scene.cycles.max_bounces = 0
    scene.cycles.transparent_max_bounces = 0
    scene.view_settings.view_transform = 'Standard'
    scene.view_settings.exposure = 0
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0
    for o in scene.objects:
        if o.type == 'LIGHT':
            o.hide_render = True
    byname = {d['name']: d for d in mats}
    for m in bpy.data.materials:
        d = byname.get(m.name)
        if d:
            h = d['id'].lstrip('#')
            flat_emission(m, [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)])
    for face in FACES:
        aim(cam, face)
        scene.render.filepath = os.path.join(out, f'id_{face}.png')
        bpy.ops.render.render(write_still=True)
    # 法线：世界坐标法线 → 颜色（n*0.5+0.5），用覆盖材料一次算完
    nm = bpy.data.materials.new('_normal')
    nm.use_nodes = True
    nt = nm.node_tree
    nt.nodes.clear()
    geo = nt.nodes.new('ShaderNodeNewGeometry')
    mul = nt.nodes.new('ShaderNodeVectorMath'); mul.operation = 'MULTIPLY_ADD'
    mul.inputs[1].default_value = (0.5, 0.5, 0.5)
    mul.inputs[2].default_value = (0.5, 0.5, 0.5)
    em = nt.nodes.new('ShaderNodeEmission')
    out_n = nt.nodes.new('ShaderNodeOutputMaterial')
    nt.links.new(geo.outputs['Normal'], mul.inputs[0])
    nt.links.new(mul.outputs['Vector'], em.inputs['Color'])
    nt.links.new(em.outputs['Emission'], out_n.inputs['Surface'])
    scene.view_settings.view_transform = 'Raw' if 'Raw' in [i.identifier for i in scene.view_settings.bl_rna.properties['view_transform'].enum_items] else 'Standard'
    bpy.context.view_layer.material_override = nm
    for face in FACES:
        aim(cam, face)
        scene.render.filepath = os.path.join(out, f'nrm_{face}.png')
        bpy.ops.render.render(write_still=True)
    bpy.context.view_layer.material_override = None


def stage(name):
    print('[journey] stage ' + name, flush=True)


def view_position(name, at):
    """SketchUp 的场景视角 → Blender 世界坐标。先照名字找（导出成同名的空节点，重名时 Blender 会加 .001），
    找不到才用 at（glTF 坐标 Y 朝上 → Blender Z 朝上：(x, y, z) → (x, -z, y)，跟 Blender 的 glTF 导入一样）"""
    if name:
        for ob in bpy.data.objects:
            if ob.name == name or (ob.name.startswith(name + '.') and ob.name[len(name) + 1:].isdigit()):
                return list(ob.matrix_world.translation)
    if at:
        x, y, z = at
        return [x, -z, y]
    return None


def main():
    o = parse_args()
    os.makedirs(o['out'], exist_ok=True)
    t0 = time.time()
    stage('load')
    if o['glb'].lower().endswith('.blend'):
        # 同一个档的第二、三个房间：worker.py 先 --prep 存好的（已经修过材料）
        bpy.ops.wm.open_mainfile(filepath=o['glb'])
        with open(o['glb'] + '.json') as f:
            prep = json.load(f)
        nfix, proxies, mats, tinted = prep['nfix'], prep['proxies'], prep['mats'], prep['tinted']
    else:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        try:
            bpy.ops.import_scene.gltf(filepath=o['glb'])
        except Exception as e:  # 不是 .glb、坏掉的档
            print('[journey] import failed', type(e).__name__, flush=True)
            sys.exit(2)
        nfix = clear_custom_normals()
        proxies = hide_proxies()
        mats = fix_materials()
        tinted = []
        if o['board']:
            with open(o['board']) as f:
                tinted = tint_to_board(mats, json.load(f))
    if not any(ob.type == 'MESH' for ob in bpy.data.objects):
        print('[journey] no meshes', flush=True)
        sys.exit(4)
    if o['prep']:
        bpy.ops.wm.save_as_mainfile(filepath=o['prep'])
        with open(o['prep'] + '.json', 'w') as f:
            json.dump({'nfix': nfix, 'proxies': proxies, 'mats': mats, 'tinted': tinted}, f, ensure_ascii=False)
        print('[journey] prep done', round(time.time() - t0, 1), flush=True)
        return
    stage('light')
    if o['view_name'] or o['view_at']:
        o['cam'] = view_position(o['view_name'], o['view_at'])
        if o['cam'] is None:
            print('[journey] view missing', flush=True)
            sys.exit(3)
    lo, hi = scene_bounds()
    cam_pos = Vector(o['cam']) if o['cam'] else Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, lo.z + 1.5))
    cam_pos, cam_moved = safe_camera(cam_pos)
    if o['cam']:
        lo, hi = room_extent(cam_pos)  # 整屋档：灯和窗只看这个房间
    nwin = add_lights(lo, hi, cam_pos)
    glows = light_up_fixtures()
    win_dir = window_direction(cam_pos)
    sun = add_sun(win_dir)
    setup_world()
    scene = bpy.context.scene
    size, samples = (384, 32) if o['quick'] else (o['face'], o['samples'])
    if o['ids_only']:
        # 美图已经算好：照 render.json 的相机和大小，只重算分区图 / 法线图 + materials.json
        with open(os.path.join(o['out'], 'render.json')) as f:
            prev = json.load(f)
        cam = make_camera(Vector(prev['cam']), prev['fov'])
        set_cycles(scene, prev['face'], 1)
        render_ids(scene, cam, o['out'], mats)
        with open(os.path.join(o['out'], 'materials.json'), 'w') as f:
            json.dump(mats, f, ensure_ascii=False, indent=1)
        print('[journey] ids done', flush=True)
        return
    cam = make_camera(cam_pos, o['fov'])
    set_cycles(scene, size, samples)
    stage('exposure')
    ev, med = (o['exposure'], None) if o['exposure'] is not None else auto_exposure(scene, cam, o['out'])
    scene.view_settings.exposure = ev
    t1 = time.time()
    times = {}
    stage('faces')
    for face in FACES:
        aim(cam, face)
        scene.render.filepath = os.path.join(o['out'], f'face_{face}.png')
        s = time.time()
        bpy.ops.render.render(write_still=True)
        times[face] = round(time.time() - s, 1)
        print(f'[journey] {face} {times[face]}s', flush=True)
    t2 = time.time()
    stage('ids')
    render_ids(scene, cam, o['out'], mats)
    info = {
        'view': o['view_name'] or None, 'cam': list(cam_pos), 'bounds': [list(lo), list(hi)],
        'face': size, 'fov': o['fov'], 'samples': samples, 'exposure': ev, 'probe_median': med,
        'windows': nwin, 'normals_cleared': nfix, 'cam_moved_m': cam_moved, 'proxies_hidden': proxies, 'board_tinted': tinted, 'fixtures_lit': glows, 'window_dir': list(win_dir) if win_dir else None, 'sun': sun, 'seconds': {'import_setup': round(t1 - t0, 1), 'faces': times, 'total_faces': round(t2 - t1, 1), 'ids': round(time.time() - t2, 1)},
        'threads': scene.render.threads, 'blender': bpy.app.version_string,
    }
    with open(os.path.join(o['out'], 'materials.json'), 'w') as f:
        json.dump(mats, f, ensure_ascii=False, indent=1)
    with open(os.path.join(o['out'], 'render.json'), 'w') as f:
        json.dump(info, f, ensure_ascii=False, indent=1)
    print('[journey] done', json.dumps(info['seconds']), flush=True)


main()
