# ukir-journey-render · 算 360 的机器

RICCIONE REKA 的 UKIR STUDIO「Dream House Journey」用的：设计师在 UKIR 拖进 SketchUp 导出的 `.glb`、选好视角，
journey 网站（`riccionereka-journey.vercel.app`）排队，然后叫这个仓库的 GitHub Actions 用 Blender 光线追踪算一个房间的 360（6 个面）。

**这个仓库是公开的**（公开仓库的 GitHub Actions 不限分钟、4 核）。所以：

- 这里**只有程序**，没有任何客户的档案、图、名字（`test/test_worker.py` 会查）
- 客户的 SketchUp 档只在算的那台机器的暂存资料夹里，用一次性网址下载，读完就删；算好的图用一次性网址直接传回公司的私有仓库
- GitHub 的纪录谁都看得到 → `worker.py` 只印「第几个房间、第几个面、几秒」，Blender 自己印的东西（物件名、材料名）不进纪录
- **没有钥匙**：回报给 journey 网站时带 GitHub 当场发的证件（OIDC），网站只认这个仓库 `main` 分支的 `render.yml`；别人 fork 去跑，证件上是 fork 的名字，网站不认

## 档案

| 档案 | 做什么 |
|---|---|
| `render_room.py` | 一个房间的 `.glb` → 光线追踪 360 的 6 个面（加窗光、筒灯、下午阳光；曝光自动；修 SketchUp 导出常见的问题） |
| `worker.py` | 跟 journey 网站领工作 → 下载 → 读档一次 → 每个视角算一次 → 传回去 → 报好了 / 失败原因 |
| `.github/workflows/render.yml` | journey 网站叫的流程（同一时间只跑一台） |
| `.github/workflows/test.yml` | 改程序就跑：规则 + 用假房间真的算一次 |
| `test/make_room.py` | 做测试用的假房间（不是客户的东西） |

## 开发

```bash
pip install bpy==5.3.0
python3 test/make_room.py /tmp/room.glb
python3 render_room.py -- /tmp/room.glb /tmp/out --view-name "Scene 2" --quick
WITH_BLENDER=1 python3 -m unittest discover -s test -v
```

跟 UKIR 那边（私有仓库）一起改的地方：
- 面的方向表（`FACES`）跟 UKIR `blueprint/src/journey/cube.js` 一样，两边的测试锁同一张表
- 失败的原因（结束码 2 / 3 / 4）跟 journey `api/_lib/render.js` 的 `ERRORS` 一样
- 算法改了要重算旧房间：journey `api/_lib/render.js` 的 `RENDER_VERSION` 加 1

计划和决定写在私有仓库的 `blueprint/PLAN.md`「开工 2026-11-25：Dream House Journey」。
