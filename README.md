# Campus Delivery Matching · 校园外卖撮合与接力配送

一个用于工程学导论课程的 Python 原型。基础引擎处理持续到达的订单和骑手位置更新，校园仿真进一步检查分拣、通行、取送顺序和承诺时间。两者分别回答“多久能分到人”和“餐能否按时放到楼下”。

## 先看一次派单

下载并完整解压仓库，在浏览器中打开 [骑手工作台](demos/骑手工作台.html)。选“路线插入与时限检查”，点击“从头开始”，再点两次“下一笔派单”。订单 01 交给骑手 02，订单 04 交给骑手 01。切换到基础规则，可查看订单 04 在资格校验时受阻的记录。

| 离线入口 | 可以观察什么 |
|---|---|
| [骑手工作台](demos/骑手工作台.html) | 同一批 40 单在不同策略、骑手和时刻的分配结果 |
| [校园接力仿真](demos/校园接力仿真演示.html) | 逐个事件查看出餐、分拣、取餐、放餐及策略对照 |
| [闵行校园路线](demos/闵行校园路线.html) | 两个候选站到东24、东25的四次独立试跑 |
| [实时撮合压测](demos/实时撮合压测.html) | 25、50、100、300 单/秒的历史输入与积压曲线 |

这些页面可离线回放。希望更改订单量、场景或随机种子时，用下面的本地仿真程序重新计算。

## 运行

使用 Python 3.9 或更新版本，只依赖标准库。在仓库根目录执行，Windows 可把 python3 换成 py -3。

```bash
python3 visual_run.py
```

浏览器会打开本机页面，按 Ctrl+C 结束服务。也可以直接运行以下命令，选择需要的实验。

```bash
# 运行校园三策略对照和六场景实验，输出到 results/
python3 main.py demo --orders 40 --seed 42
python3 main.py compare --input examples/demo_config.json
python3 main.py experiment --orders 80 --seeds 11,22,33,44,55

# 闵行单次路线，替换 A/B 与 D24/D25 即可切换起终点
python3 main.py run --input maps/B-D24.json --mode improved

# 基础撮合、批量回放、限时实时压测
python3 legacy/main.py --input legacy/demo.jsonl --batch-ms 20
python3 legacy/stream_demo.py --orders 10000 --riders 2000
python3 legacy/realtime_load.py --rate 100 --seconds 20 --output result.json

# 测试
python3 -m unittest discover -s legacy
python3 -m unittest test_campus
```

## 三种分配方式

- **baseline** 以取餐距离加每张在手单 500 米的等效负荷排序。执行时拦截无法通行的提议。
- **qualified_distance** 先排除资格或路线不合格的候选，按原评分追加任务。
- **improved** 尝试将取餐和放餐插入剩余行程，检查新旧订单时限，选择新增时间最短的可行方案。

基础撮合逻辑在 [legacy/engine.py](legacy/engine.py)。校园版 [campus.py](campus.py) 复用网格索引，按事件推进模拟时钟。校外段采用输入耗时，校内段计算骑手分配和路线。终点是楼栋柜架放餐，学生实际取餐和真实平台接单仍待接入。

## 如何解读结果

[校园实验记录](reports/实验结果.md) 使用六个合成场景，每场景五个随机种子，每次 80 单。准时完成率以所有非取消订单为分母。常规场景从仅筛资格的 7.2% 上升到路线策略的 41.0%。出餐延误时，平均未服务订单却由 51.6 单增至 55.0 单。评估时需要同时考虑时限和覆盖率。

[基础压测记录](reports/realtime-300.json) 中，60 秒内输入并分配了 18,000 单。每单在计划到达 1 秒后撤回以释放容量。此结果只描述该次测试的分配性能。[测试口径](legacy/实时压测说明.md)

## 地图数据

maps/ 下为从公开路网提取的教学配置，可直接交给 main.py。使用近似交付点和候选站点，假设速度为 3 米/秒。右圈 B 为演示起点。分拣站址、楼栋入口与实际骑行限制仍需核实。

路网数据 © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)，依据 [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/) 提供。地图配置包含选取、投影及简化后的节点与边。
