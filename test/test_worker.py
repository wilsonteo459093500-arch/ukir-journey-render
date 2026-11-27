"""worker.py 和 render_room.py 的规则（假房间，不是客户的东西）。python3 -m unittest discover -s test -v"""
import json, os, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import worker  # noqa: E402


class Rules(unittest.TestCase):
    def test_only_reports_to_journey(self):
        """只回报给 riccionereka-journey 的网站（正式版、预览版）"""
        ok = ['https://riccionereka-journey.vercel.app', 'https://riccionereka-journey-preview.vercel.app']
        bad = ['https://evil.example', 'http://riccionereka-journey.vercel.app', 'https://riccionereka-journey.vercel.app.evil.com', 'https://x-riccionereka-journey.vercel.app']
        for u in ok:
            self.assertTrue(worker.API_RE.match(u), u)
        for u in bad:
            self.assertFalse(worker.API_RE.match(u), u)

    def test_error_codes(self):
        """结束码 → 网站认得的原因（journey/api/_lib/render.js 的 ERRORS）"""
        self.assertEqual(worker.error_of(2), 'glb_unreadable')
        self.assertEqual(worker.error_of(3), 'scene_missing')
        self.assertEqual(worker.error_of(4), 'empty_scene')
        self.assertEqual(worker.error_of('timeout'), 'timeout')
        self.assertEqual(worker.error_of(1), 'crash')
        self.assertEqual(worker.error_of(-9), 'crash')

    def test_faces_table(self):
        """面的方向表跟 UKIR 的 src/journey/cube.js 一样（那边的测试锁同一张表）"""
        src = open(os.path.join(ROOT, 'render_room.py')).read()
        for line in ("'px': ((1, 0, 0), (0, 0, 1)),", "'nx': ((-1, 0, 0), (0, 0, 1)),", "'py': ((0, 1, 0), (0, 0, 1)),",
                     "'ny': ((0, -1, 0), (0, 0, 1)),", "'pz': ((0, 0, 1), (0, -1, 0)),", "'nz': ((0, 0, -1), (0, 1, 0)),"):
            self.assertIn(line, src)

    def test_no_client_names(self):
        """公开仓库：程序里不能有客户的名字"""
        for f in ('render_room.py', 'worker.py', 'README.md'):
            text = open(os.path.join(ROOT, f)).read()
            for bad in ('Choong', 'Setia', 'Mr ', 'Mrs ', 'Ms '):
                self.assertNotIn(bad, text, f'{f} 有 {bad}')


@unittest.skipUnless(os.environ.get('CI') or os.environ.get('WITH_BLENDER'), '要 Blender（CI 上跑）')
class RenderFakeRoom(unittest.TestCase):
    def test_prep_then_view(self):
        """假房间：读档存一次 → 照视角名字算 6 个面；找不到视角 → 结束码 3；不是 .glb → 2"""
        with tempfile.TemporaryDirectory() as d:
            glb = os.path.join(d, 'room.glb')
            subprocess.run([sys.executable, os.path.join(HERE, 'make_room.py'), glb], check=True, capture_output=True)
            blend = os.path.join(d, 'scene.blend')
            r = subprocess.run([sys.executable, os.path.join(ROOT, 'render_room.py'), '--', glb, '--prep', blend], capture_output=True)
            self.assertEqual(r.returncode, 0)
            out = os.path.join(d, 'out')
            r = subprocess.run([sys.executable, os.path.join(ROOT, 'render_room.py'), '--', blend, out, '--view-name', 'Scene 2', '--quick'], capture_output=True)
            self.assertEqual(r.returncode, 0)
            for f in worker.FACES:
                self.assertTrue(os.path.exists(os.path.join(out, f'face_{f}.png')), f)
            info = json.load(open(os.path.join(out, 'render.json')))
            self.assertEqual(info['view'], 'Scene 2')
            # Scene 2 在 Blender 是 (0.8, -0.6, 1.5)
            self.assertAlmostEqual(info['cam'][0], 0.8, places=3)
            self.assertAlmostEqual(info['cam'][1], -0.6, places=3)
            # 只给位置（glTF 坐标 Y 朝上）也一样
            out2 = os.path.join(d, 'out2')
            r = subprocess.run([sys.executable, os.path.join(ROOT, 'render_room.py'), '--', blend, out2, '--view-name', 'Scene 99', '--view-at', '0.8,1.5,0.6', '--quick'], capture_output=True)
            self.assertEqual(r.returncode, 0)
            self.assertAlmostEqual(json.load(open(os.path.join(out2, 'render.json')))['cam'][1], -0.6, places=3)
            r = subprocess.run([sys.executable, os.path.join(ROOT, 'render_room.py'), '--', blend, os.path.join(d, 'o3'), '--view-name', 'Scene 99', '--quick'], capture_output=True)
            self.assertEqual(r.returncode, 3)
            bad = os.path.join(d, 'bad.glb')
            open(bad, 'w').write('not a glb')
            r = subprocess.run([sys.executable, os.path.join(ROOT, 'render_room.py'), '--', bad, os.path.join(d, 'o4'), '--quick'], capture_output=True)
            self.assertEqual(r.returncode, 2)


if __name__ == '__main__':
    unittest.main()
