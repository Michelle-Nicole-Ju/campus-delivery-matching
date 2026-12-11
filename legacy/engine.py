"""确定性、单写者、增量外卖分配核心。单位：米、毫秒。仅使用标准库。"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from collections import defaultdict
import heapq
import math


@dataclass
class Rider:
    id: int
    x: float
    y: float
    capacity: int = 3
    online: bool = True
    orders: set = field(default_factory=set)


@dataclass
class Order:
    id: int
    x: float
    y: float
    customer_x: float
    customer_y: float
    created: int
    deadline: int
    status: str = 'pending'
    rider: int | None = None


class Grid:
    def __init__(self, size):
        self.size = size
        self.cells = defaultdict(set)
        self.locations = {}

    def cell(self, x, y):
        return math.floor(x / self.size), math.floor(y / self.size)

    def remove(self, key):
        old = self.locations.pop(key, None)
        if old is not None:
            self.cells[old].remove(key)
            if not self.cells[old]:
                del self.cells[old]

    def put(self, key, x, y):
        cell = self.cell(x, y)
        if self.locations.get(key) != cell:
            self.remove(key)
            self.locations[key] = cell
            self.cells[cell].add(key)

    def near(self, x, y, radius):
        # 包围方格内候选；调用者再做精确圆形距离筛选。
        lo = self.cell(x-radius, y-radius)
        hi = self.cell(x+radius, y+radius)
        result = set()
        for a in range(lo[0], hi[0]+1):
            for b in range(lo[1], hi[1]+1):
                result.update(self.cells.get((a, b), ()))
        return result


class Engine:
    def __init__(self, radius=1500.0, cell_size=1000.0, load_penalty=500.0,
                 scan=False):
        if not all(math.isfinite(v) for v in (radius, cell_size, load_penalty)):
            raise ValueError('配置必须有限')
        if radius <= 0 or cell_size <= 0 or load_penalty < 0:
            raise ValueError('半径/网格必须为正，负荷惩罚不得为负')
        self.radius, self.load_penalty, self.scan = radius, load_penalty, scan
        self.riders, self.orders = {}, {}
        self.rgrid, self.ogrid = Grid(cell_size), Grid(cell_size)
        self.dirty, self.expiry = set(), []
        self.now, self.seq = 0, 0
        self.matches = []
        self.stats = defaultdict(int)

    def touch(self, x, y):
        self.dirty.update(self.ogrid.near(x, y, self.radius))

    def index_rider(self, r):
        if r.online and len(r.orders) < r.capacity:
            self.rgrid.put(r.id, r.x, r.y)
        else:
            self.rgrid.remove(r.id)

    def validate(self, e):
        """先校验再修改；入口要求统一排序后的连续序号与非递减时间。"""
        if type(e.get('seq')) is not int or e['seq'] != self.seq+1:
            raise ValueError('seq 必须连续递增；重复/乱序事件拒绝')
        if type(e.get('t')) is not int or e['t'] < self.now:
            raise ValueError('t 必须为非递减整数毫秒')
        kind = e.get('type')
        if kind not in ('rider', 'order', 'cancel', 'complete', 'tick'):
            raise ValueError('未知事件类型')
        if kind != 'tick' and (type(e.get('id')) is not int or e['id'] < 0):
            raise ValueError('id 必须为非负整数')
        coords = ('x', 'y', 'customer_x', 'customer_y') if kind == 'order' else ('x', 'y') if kind == 'rider' else ()
        for key in coords:
            v = e.get(key)
            if type(v) not in (float, int) or not math.isfinite(v) or abs(v) > 1e7:
                raise ValueError('坐标必须有限且绝对值不大于 1e7 米')
        if kind == 'rider':
            old = self.riders.get(e['id'])
            cap = e.get('capacity', old.capacity if old else 3)
            if type(cap) is not int or cap < 1 or (old and cap < len(old.orders)):
                raise ValueError('capacity 必须为正整数且不少于当前负荷')
            if 'online' in e and type(e['online']) is not bool:
                raise ValueError('online 必须为布尔值')
        if kind == 'order':
            if e['id'] in self.orders:
                raise ValueError('订单 ID 不允许复用')
            if type(e.get('deadline')) is not int or e['deadline'] <= e['t']:
                raise ValueError('deadline 必须晚于创建时间')
        if kind in ('cancel', 'complete'):
            if e['id'] not in self.orders:
                raise ValueError('订单不存在')
            if kind == 'complete' and self.orders[e['id']].status not in ('assigned', 'completed'):
                raise ValueError('只能完成已分配订单')

    def advance(self, t):
        if t < self.now:
            raise ValueError('时钟不可倒退')
        self.now = t
        while self.expiry and self.expiry[0][0] <= t:
            _, oid = heapq.heappop(self.expiry)
            o = self.orders[oid]
            if o.status == 'pending':
                o.status = 'expired'
                self.ogrid.remove(oid)
                self.dirty.discard(oid)

    def apply(self, e):
        self.validate(e)
        self.advance(e['t'])
        self.seq = e['seq']
        kind = e['type']
        if kind == 'rider':
            r = self.riders.get(e['id'])
            if r is None:
                r = Rider(e['id'], e['x'], e['y'])
                self.riders[r.id] = r
            else:
                self.touch(r.x, r.y)
            r.x, r.y = e['x'], e['y']
            r.capacity = e.get('capacity', r.capacity)
            r.online = e.get('online', r.online)
            self.index_rider(r)
            self.touch(r.x, r.y)
        elif kind == 'order':
            o = Order(e['id'], e['x'], e['y'], e['customer_x'], e['customer_y'], e['t'], e['deadline'])
            self.orders[o.id] = o
            self.ogrid.put(o.id, o.x, o.y)
            heapq.heappush(self.expiry, (o.deadline, o.id))
            self.dirty.add(o.id)
        elif kind in ('cancel', 'complete'):
            o = self.orders[e['id']]
            if o.status in ('pending', 'assigned'):
                if o.status == 'assigned':
                    r = self.riders[o.rider]
                    r.orders.remove(o.id)
                    self.index_rider(r)
                    self.touch(r.x, r.y)
                self.ogrid.remove(o.id)
                self.dirty.discard(o.id)
                o.status = 'cancelled' if kind == 'cancel' else 'completed'
        self.stats['events'] += 1

    def flush(self):
        # 按订单截止时间、创建时间、ID 排序；这是局部贪心，不是全局优化。
        todo = sorted(self.dirty, key=lambda i: (self.orders[i].deadline, self.orders[i].created, i))
        self.dirty.clear()
        self.stats['flushes'] += 1
        for oid in todo:
            o = self.orders[oid]
            if o.status != 'pending':
                continue
            self.stats['order_attempts'] += 1
            ids = self.riders.keys() if self.scan else self.rgrid.near(o.x, o.y, self.radius)
            best = None
            for rid in ids:
                self.stats['candidate_checks'] += 1
                r = self.riders[rid]
                if not r.online or len(r.orders) >= r.capacity:
                    continue
                dist = math.hypot(r.x-o.x, r.y-o.y)
                if dist > self.radius:
                    continue
                score = dist + self.load_penalty * len(r.orders)
                choice = (score, rid, dist)
                if best is None or choice < best:
                    best = choice
            if best is None:
                continue  # 保留在待单索引；周边骑手变化时再次激活。
            score, rid, dist = best
            r = self.riders[rid]
            # 单写者内立即提交，后续订单看到更新后的负荷。
            r.orders.add(oid)
            o.rider, o.status = rid, 'assigned'
            self.ogrid.remove(oid)
            self.index_rider(r)
            self.matches.append(dict(order=oid, rider=rid, t=self.now,
                                     wait_ms=self.now-o.created, pickup_m=dist, score=score))

    def check(self):
        """测试/调试全量不变量检查；不在性能热路径内调用。"""
        seen = set()
        for rid, r in self.riders.items():
            assert len(r.orders) <= r.capacity
            assert (rid in self.rgrid.locations) == (r.online and len(r.orders) < r.capacity)
            if rid in self.rgrid.locations:
                assert self.rgrid.locations[rid] == self.rgrid.cell(r.x, r.y)
            for oid in r.orders:
                assert oid not in seen
                seen.add(oid)
                assert self.orders[oid].status == 'assigned' and self.orders[oid].rider == rid
        for oid, o in self.orders.items():
            assert (oid in self.ogrid.locations) == (o.status == 'pending')
            assert (oid in seen) == (o.status == 'assigned')
        assert len({m['order'] for m in self.matches}) == len(self.matches)
        for grid in (self.rgrid, self.ogrid):
            assert set(grid.locations) == set().union(set(), *grid.cells.values())

    def snapshot(self):
        return dict(now=self.now, seq=self.seq,
                    riders=[dict(asdict(r), orders=sorted(r.orders)) for _, r in sorted(self.riders.items())],
                    orders=[asdict(o) for _, o in sorted(self.orders.items())], matches=self.matches)


class Runner:
    """逻辑时钟微批：事件在批边界时，先处理边界撮合，再处理该事件。"""
    def __init__(self, engine, batch_ms=0):
        if type(batch_ms) is not int or batch_ms < 0:
            raise ValueError('batch_ms 必须为非负整数')
        self.engine, self.batch_ms = engine, batch_ms
        self.next_flush = batch_ms if batch_ms else None

    def feed(self, e):
        self.engine.validate(e)  # 非法事件不能推动时钟或触发撮合
        if self.batch_ms and e['t'] >= self.next_flush:
            self.engine.advance(self.next_flush)
            self.engine.flush()
            # 没有输入的中间批次不会产生新的匹配；过期在 apply 中推进。
            self.next_flush = (e['t']//self.batch_ms+1)*self.batch_ms
        self.engine.apply(e)
        if not self.batch_ms:
            self.engine.flush()

    def finish(self):
        if self.batch_ms:
            self.engine.advance(self.next_flush)
            self.next_flush += self.batch_ms
        self.engine.flush()
