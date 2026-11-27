"""Dream House Journey · 算图机器（2026-11-27，第 2b 阶段）

GitHub Actions（.github/workflows/render.yml）叫起来以后：
  1. 跟 journey 网站领工作（同一个 SketchUp 档的几个房间一起领）
  2. 用一次性网址下载那个档（客户的家：只放在这台机器的暂存资料夹，做完就删）
  3. 读档一次（render_room.py --prep）→ 每个房间算 6 个面（render_room.py --view-name）
  4. 每个算好的档跟网站要一次性网址传回去 → 报「好了」或失败的原因
  5. 再领，领不到就收工
没有钥匙：每次叫网站都带 GitHub 当场发的证件（OIDC），网站认得是这个仓库 main 分支的 render.yml。

这个仓库是公开的，GitHub 的纪录谁都看得到 → 纪录里只印「第几个房间、第几个面、几秒」：
  - Blender 自己印的东西（物件名、材料名、档案路径）全部关进暂存资料夹，不印
  - 一次性网址不印（拿到就能下载客户的档）
  - 出错只印错误的种类，不印内容

    python3 worker.py https://riccionereka-journey.vercel.app
只用 Python 标准库 + bpy（Blender）。
"""
import json, os, re, shutil, subprocess, sys, tempfile, time, urllib.request, urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
RENDER = os.path.join(HERE, 'render_room.py')
AUDIENCE = 'ukir-journey'
API_RE = re.compile(r'^https://riccionereka-journey(-[a-z0-9-]+)?\.vercel\.app$')
FACES = ['px', 'nx', 'py', 'ny', 'pz', 'nz']
OUT_NAMES = [f'{k}_{f}.png' for f in FACES for k in ('face', 'id', 'nrm')] + ['materials.json', 'render.json']
PREP_TIMEOUT = 25 * 60
ROOM_TIMEOUT = 60 * 60
# render_room.py 的结束码 → 网站认得的原因（journey/api/_lib/render.js 的 ERRORS）
EXIT_ERRORS = {2: 'glb_unreadable', 3: 'scene_missing', 4: 'empty_scene'}


def log(*a):
    print('[worker]', *a, flush=True)


class Api:
    def __init__(self, base, token_fn):
        self.base = base.rstrip('/')
        self.token_fn = token_fn

    def post(self, op, body):
        data = json.dumps(body).encode()
        req = urllib.request.Request(f'{self.base}/api/render?do={op}', data=data, method='POST', headers={
            'Content-Type': 'application/json', 'Authorization': 'Bearer ' + self.token_fn(), 'User-Agent': 'ukir-journey-render'})
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return json.loads(r.read() or b'{}')
            except urllib.error.HTTPError as e:
                if e.code < 500 or attempt == 3:
                    raise RuntimeError(f'api {op} {e.code}') from None
            except (urllib.error.URLError, TimeoutError):
                if attempt == 3:
                    raise RuntimeError(f'api {op} network') from None
            time.sleep(5 * (attempt + 1))


def github_token():
    """GitHub Actions 当场发的证件（要 workflow 的 permissions: id-token: write）"""
    url, tok = os.environ.get('ACTIONS_ID_TOKEN_REQUEST_URL'), os.environ.get('ACTIONS_ID_TOKEN_REQUEST_TOKEN')
    if not url or not tok:
        raise RuntimeError('no oidc')
    req = urllib.request.Request(url + '&audience=' + AUDIENCE, headers={'Authorization': 'Bearer ' + tok})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())['value']


def download(url, path):
    with urllib.request.urlopen(url, timeout=120) as r, open(path, 'wb') as f:
        shutil.copyfileobj(r, f, 4 * 1024 * 1024)
    with open(path, 'rb') as f:
        return f.read(4) == b'glTF'


def upload(url, path, ctype):
    with open(path, 'rb') as f:
        data = f.read()
    req = urllib.request.Request(url, data=data, method='PUT', headers={'Content-Type': ctype})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=120):
                return
        except (urllib.error.URLError, TimeoutError):
            if attempt == 2:
                raise RuntimeError('upload') from None
            time.sleep(5)


def run_blender(args, logfile, timeout, on_line=None):
    """跑 render_room.py：Blender 印的全部写进 logfile（不进 GitHub 纪录）；回 (结束码 | 'timeout')"""
    cmd = [sys.executable, RENDER, '--'] + args
    with open(logfile, 'a') as lf:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
        start = time.time()
        try:
            for line in p.stdout:
                lf.write(line)
                if on_line and line.startswith('[journey] '):
                    on_line(line[10:].strip())
                if time.time() - start > timeout:
                    p.kill()
                    return 'timeout'
            return p.wait(timeout=max(1, timeout - (time.time() - start)))
        except subprocess.TimeoutExpired:
            p.kill()
            return 'timeout'


def error_of(code):
    if code == 'timeout':
        return 'timeout'
    return EXIT_ERRORS.get(code, 'crash')


def render_room(api, job, blend, work, n, total):
    jid = job['id']
    out = os.path.join(work, f'room{n}')
    os.makedirs(out, exist_ok=True)
    state = {'done': 0, 'last': 0}

    def on_line(text):
        m = re.match(r'^stage (\w+)$', text)
        if m:
            api.post('progress', {'id': jid, 'stage': m.group(1), 'done': state['done']})
            log(f'房间 {n}/{total}：{m.group(1)}')
            return
        m = re.match(r'^(px|nx|py|ny|pz|nz) ([\d.]+)s$', text)
        if m:
            state['done'] += 1
            api.post('progress', {'id': jid, 'stage': 'faces', 'done': state['done']})
            log(f'房间 {n}/{total}：第 {state["done"]}/6 面 {m.group(2)} 秒')

    view = job.get('view') or {}
    args = [blend, out]
    if os.environ.get('JOURNEY_RENDER_QUICK') == '1' and os.environ.get('JOURNEY_LOCAL_TEST') == '1':
        args.append('--quick')  # 本机测试：小面、快
    if view.get('name'):
        args += ['--view-name', view['name']]
    if view.get('at'):
        args += ['--view-at', ','.join(str(v) for v in view['at'])]
    t0 = time.time()
    code = run_blender(args, os.path.join(work, 'blender.log'), ROOM_TIMEOUT, on_line)
    secs = round(time.time() - t0)
    if code != 0:
        log(f'房间 {n}/{total}：失败 {error_of(code)}（{secs} 秒）')
        api.post('finish', {'id': jid, 'ok': False, 'error': error_of(code), 'seconds': secs})
        return
    try:
        for name in OUT_NAMES:
            path = os.path.join(out, name)
            if not os.path.exists(path):
                continue
            got = api.post('output', {'id': jid, 'name': name, 'bytes': os.path.getsize(path)})
            upload(got['url'], path, got['type'])
    except RuntimeError:
        log(f'房间 {n}/{total}：传不回去')
        api.post('finish', {'id': jid, 'ok': False, 'error': 'upload', 'seconds': secs})
        return
    api.post('finish', {'id': jid, 'ok': True, 'seconds': secs})
    log(f'房间 {n}/{total}：好了（{secs} 秒）')


def one_batch(api, work):
    """领一批、做完；回 False = 没工作了"""
    c = api.post('claim', {'run': os.environ.get('GITHUB_RUN_ID', '')})
    jobs = c.get('jobs') or []
    if not jobs:
        return False
    log(f'领到 {len(jobs)} 个房间，档案 {round(c["bytes"] / 1e6)} MB')
    glb = os.path.join(work, 'in.glb')
    blend = os.path.join(work, 'scene.blend')

    def fail_all(error):
        for j in jobs:
            api.post('finish', {'id': j['id'], 'ok': False, 'error': error})

    t0 = time.time()
    try:
        ok = download(c['glb'], glb)
    except Exception:
        log('下载失败')
        return fail_all('glb_gone') or True
    if not ok:
        log('不是 .glb 档')
        return fail_all('glb_unreadable') or True
    log(f'下载好了（{round(time.time() - t0)} 秒），读档中')
    for j in jobs:
        api.post('progress', {'id': j['id'], 'stage': 'load', 'done': 0})
    t0 = time.time()
    code = run_blender([glb, '--prep', blend], os.path.join(work, 'blender.log'), PREP_TIMEOUT)
    os.remove(glb)  # 读完就删：客户的档不留在机器上
    if code != 0:
        log(f'读档失败 {error_of(code)}')
        return fail_all(error_of(code)) or True
    log(f'读档好了（{round(time.time() - t0)} 秒）')
    for n, j in enumerate(jobs, 1):
        render_room(api, j, blend, work, n, len(jobs))
    return True


def main():
    base = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get('JOURNEY_API', '')).rstrip('/')
    local = os.environ.get('JOURNEY_LOCAL_TEST') == '1' and re.match(r'^http://127\.0\.0\.1:\d+$', base)
    if not API_RE.match(base) and not local:
        sys.exit('网址不对：只回报给 riccionereka-journey 的网站')
    token_fn = (lambda: os.environ['JOURNEY_TEST_TOKEN']) if local else github_token
    api = Api(base, token_fn)
    batches = 0
    while batches < 20:
        work = tempfile.mkdtemp(prefix='journey-')
        try:
            if not one_batch(api, work):
                break
        except RuntimeError as e:
            log('出错：', str(e))  # 只有「哪个步骤、几号错误」，没有内容
            break
        finally:
            shutil.rmtree(work, ignore_errors=True)
        batches += 1
    log(f'收工（做了 {batches} 批）')


if __name__ == '__main__':
    main()
