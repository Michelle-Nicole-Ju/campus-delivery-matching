import copy
import random
import unittest
from engine import Engine, Runner, Grid


class FullReference(Engine):
    def flush(self):
        # 独立的重算调度：每次全量枚举待单，再全量枚举骑手。
        self.dirty = {i for i, o in self.orders.items() if o.status == 'pending'}
        super().flush()


class Tests(unittest.TestCase):
    def setUp(self):
        self.e = Engine(radius=100, cell_size=60)
        self.r = Runner(self.e)

    def send(self, kind, t=None, **kw):
        e = dict(seq=self.e.seq+1, t=self.e.now if t is None else t, type=kind, **kw)
        self.r.feed(e)
        self.e.check()
        return e

    def rider(self, id=1, x=0, **kw):
        return self.send('rider', id=id, x=x, y=0, **kw)

    def order(self, id=1, x=0, deadline=1000):
        return self.send('order', id=id, x=x, y=0, customer_x=10, customer_y=10, deadline=deadline)

    def test_capacity_release_and_completion(self):
        self.rider(capacity=1)
        self.order(1)
        self.order(2)
        self.assertEqual(self.e.orders[2].status, 'pending')
        self.send('complete', id=1)
        self.assertEqual(self.e.orders[2].status, 'assigned')
        self.send('complete', id=1)  # 新序号重复业务完成是 no-op
        self.assertEqual(self.e.riders[1].orders, {2})

    def test_cancel_and_late_capacity(self):
        self.order()
        self.send('cancel', id=1)
        self.rider()
        self.assertFalse(self.e.matches)
        self.order(2)
        self.send('cancel', id=2)
        self.assertFalse(self.e.riders[1].orders)

    def test_offline_and_move(self):
        self.rider(x=500)
        self.order()
        self.rider(x=0, online=False)
        self.assertFalse(self.e.matches)
        self.rider(online=True)
        self.assertEqual(self.e.orders[1].rider, 1)
        self.rider(online=False)  # 已接订单保留，新单不派给离线骑手
        self.order(2)
        self.assertEqual(self.e.orders[2].status, 'pending')

    def test_deadline(self):
        self.order(deadline=10)
        self.send('tick', t=10)
        self.rider()
        self.assertEqual(self.e.orders[1].status, 'expired')

    def test_tie_and_load(self):
        self.rider(2, x=0)
        self.rider(1, x=0)
        self.order(1)
        self.order(2)
        self.assertEqual([m['rider'] for m in self.e.matches], [1, 2])

    def test_radius_boundary_negative_coordinates(self):
        self.rider(x=-100)
        self.order(x=0)
        self.order(2, x=0.01)
        self.assertEqual(self.e.orders[1].status, 'assigned')
        self.assertEqual(self.e.orders[2].status, 'pending')

    def test_invalid_is_atomic(self):
        event = self.rider(capacity=1)
        self.order()
        bad = [event,
               dict(seq=3, t=0, type='rider', id=1, x=0, y=0, capacity=0),
               dict(seq=3, t=0, type='order', id=1, x=0, y=0, customer_x=0, customer_y=0, deadline=10),
               dict(seq=3, t=0, type='rider', id=1, x=float('nan'), y=0),
               dict(seq=4, t=0, type='tick'), dict(seq=3, t=-1, type='tick'),
               dict(seq=3, t=0, type='complete', id=999)]
        before = copy.deepcopy(self.e.snapshot())
        for e in bad:
            with self.assertRaises(ValueError):
                self.r.feed(e)
            self.assertEqual(self.e.snapshot(), before)

    def test_microbatch_cancel_and_timer(self):
        self.r = Runner(self.e, 20)
        self.rider()
        self.order()
        self.send('cancel', id=1, t=5)
        self.order(2)
        self.assertFalse(self.e.matches)
        self.send('tick', t=20)
        self.assertEqual([(m['order'], m['t']) for m in self.e.matches], [(2, 20)])

    def test_microbatch_deadline_and_priority(self):
        self.r = Runner(self.e, 20)
        self.rider(capacity=1)
        self.order(1, deadline=100)
        self.order(2, deadline=80)
        self.order(3, deadline=10)
        self.r.finish()
        self.assertEqual(self.e.orders[3].status, 'expired')
        self.assertEqual(self.e.matches[0]['order'], 2)

    def test_random_grid_matches_bruteforce(self):
        rng = random.Random(19)
        grid = Grid(70)
        points = {i: (rng.uniform(-1000, 1000), rng.uniform(-1000, 1000)) for i in range(200)}
        for i, (x, y) in points.items():
            grid.put(i, x, y)
        for _ in range(100):
            x, y = rng.uniform(-1000, 1000), rng.uniform(-1000, 1000)
            expected = {i for i, (a, b) in points.items() if (a-x)**2+(b-y)**2 <= 100**2}
            candidates = grid.near(x, y, 100)
            actual = {i for i in candidates if (points[i][0]-x)**2+(points[i][1]-y)**2 <= 100**2}
            self.assertEqual(actual, expected)

    def test_random_differential_and_replay(self):
        for batch in (0, 20):
            rng = random.Random(42)
            engines = [Engine(radius=100, cell_size=70), FullReference(radius=100, cell_size=70, scan=True), Engine(radius=100, cell_size=70)]
            runners = [Runner(e, batch) for e in engines]
            oid = 0
            for seq in range(1, 801):
                t = seq*2
                if seq < 31 or rng.random() < .5:
                    event = dict(type='rider', id=rng.randrange(20), x=rng.uniform(-400, 400), y=rng.uniform(-400, 400), online=rng.random()>.15)
                elif oid and rng.random() < .3:
                    event = dict(type='cancel', id=rng.randint(1, oid))
                else:
                    oid += 1
                    event = dict(type='order', id=oid, x=rng.uniform(-400, 400), y=rng.uniform(-400, 400), customer_x=0, customer_y=0, deadline=t+rng.randint(20, 500))
                event.update(seq=seq, t=t)
                for runner in runners:
                    runner.feed(event)
                    runner.engine.check()
                self.assertEqual(engines[0].snapshot(), engines[1].snapshot())
                self.assertEqual(engines[0].snapshot(), engines[2].snapshot())
            for runner in runners:
                runner.finish()
                runner.engine.check()
            self.assertEqual(engines[0].snapshot(), engines[1].snapshot())

    def test_greedy_is_not_global_optimum(self):
        self.r = Runner(self.e, 20)
        self.rider(1, x=0, capacity=1)
        self.rider(2, x=100, capacity=1)
        self.order(1, x=40)
        self.order(2, x=-60)
        self.r.finish()
        # o1->r2, o2->r1 本可分配两单；本算法按序贪心只分配一单。
        self.assertEqual(len(self.e.matches), 1)

    def test_empty_and_invalid_microbatch(self):
        self.r = Runner(self.e, 20)
        self.rider()
        self.order()
        before = copy.deepcopy(self.e.snapshot())
        with self.assertRaises(ValueError):
            self.r.feed(dict(seq=9, t=200, type='tick'))
        self.assertEqual(before, self.e.snapshot())
        empty = Engine()
        Runner(empty, 20).finish()
        empty.check()
        self.assertFalse(empty.matches)


if __name__ == '__main__':
    unittest.main(verbosity=2)
