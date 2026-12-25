"""Campus relay simulation. Standard library only; times are integer milliseconds.

The original engine is preserved under legacy/. Its Grid is reused as an exact
spatial candidate prefilter. No external API or real campus policy is assumed.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import copy
import heapq
import math
import time

from legacy.engine import Grid


def percentile(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, math.ceil(len(values) * q) - 1)] if values else None


@dataclass(frozen=True)
class Stop:
    kind: str
    order: int
    node: str


@dataclass
class Rider:
    id: int
    node: str
    capacity: int
    speed_mps: float
    campuses: set
    gates: set
    vehicle: str
    permit_until: int
    online: bool = True
    orders: set = field(default_factory=set)
    carried: set = field(default_factory=set)
    route: list = field(default_factory=list)
    next_at: int | None = None
    generation: int = 0
    distance_m: float = 0.0
    first_leg_m: float = 0.0


class RoadGraph:
    def __init__(self, config):
        self.nodes = config['nodes']
        self.edges = defaultdict(list)
        self.cache = {}
        for e in config['edges']:
            self.edges[e['a']].append((e['b'], e))
            if not e.get('one_way', False):
                self.edges[e['b']].append((e['a'], e))

    def travel(self, a, b, rider):
        """Fastest legal path; return (milliseconds, metres), or None.

        Static edge permissions are cached; permit expiry is checked separately
        against every projected stop time by the dispatcher.
        """
        key = (a, b, rider.speed_mps, rider.vehicle,
               tuple(sorted(rider.campuses)), tuple(sorted(rider.gates)))
        if key in self.cache:
            return self.cache[key]
        if a not in self.nodes or b not in self.nodes:
            return None
        if any(self.nodes[n]['campus'] not in rider.campuses for n in (a, b)):
            return None
        heap, best = [(0, 0.0, a)], {a: (0, 0.0)}
        while heap:
            elapsed, metres, node = heapq.heappop(heap)
            if (elapsed, metres) != best[node]:
                continue
            if node == b:
                self.cache[key] = (elapsed, metres)
                return elapsed, metres
            for nxt, edge in self.edges[node]:
                if self.nodes[nxt]['campus'] not in rider.campuses:
                    continue
                if rider.vehicle not in edge.get('vehicles', ['bike', 'walk']):
                    continue
                if edge.get('gate') and edge['gate'] not in rider.gates:
                    continue
                speed = min(rider.speed_mps, edge.get('speed_limit_mps', rider.speed_mps))
                dt = math.ceil(edge['metres'] / speed * 1000) + edge.get('delay_ms', 0)
                candidate = elapsed + dt, metres + edge['metres']
                if candidate < best.get(nxt, (math.inf, math.inf)):
                    best[nxt] = candidate
                    heapq.heappush(heap, (*candidate, nxt))
        self.cache[key] = None
        return None


def validate_config(c):
    def integer(v, name, minimum=0):
        if type(v) is not int or v < minimum:
            raise ValueError(f'{name}: expected integer >= {minimum}')

    def positive(v, name, allow_zero=False):
        if type(v) not in (int, float) or not math.isfinite(v) or (v < 0 if allow_zero else v <= 0):
            raise ValueError(f'{name}: invalid finite number')

    if not isinstance(c.get('nodes'), dict) or not c['nodes']:
        raise ValueError('nodes must be a nonempty object')
    for node, value in c['nodes'].items():
        if not isinstance(node, str) or not isinstance(value.get('campus'), str):
            raise ValueError('node id and campus must be strings')
        for coord in ('x', 'y'):
            positive(value[coord], coord, allow_zero=True) if value[coord] >= 0 else positive(-value[coord], coord)
    for e in c['edges']:
        if e['a'] not in c['nodes'] or e['b'] not in c['nodes']:
            raise ValueError('unknown edge node')
        positive(e['metres'], 'metres')
        positive(e.get('speed_limit_mps', 1), 'speed_limit_mps')
        integer(e.get('delay_ms', 0), 'delay_ms')
    for sid, station in c['stations'].items():
        if sid not in c['nodes']:
            raise ValueError('unknown station node')
        integer(station.get('servers', 1), 'servers', 1)
        integer(station.get('sort_ms', 10000), 'sort_ms')
    ids = set()
    for r in c['riders']:
        integer(r['id'], 'rider id')
        if r['id'] in ids or r['node'] not in c['nodes']:
            raise ValueError('duplicate rider or unknown node')
        ids.add(r['id'])
        integer(r.get('capacity', 3), 'capacity', 1)
        positive(r.get('speed_mps', 4), 'speed_mps')
        integer(r.get('permit_until', 10**15), 'permit_until')
        if not isinstance(r.get('campuses', []), list) or not isinstance(r.get('gates', []), list):
            raise ValueError('campuses/gates must be lists')
        if type(r.get('online', True)) is not bool:
            raise ValueError('online must be boolean')
    ids = set()
    for o in c['orders']:
        integer(o['id'], 'order id')
        if o['id'] in ids or o['station'] not in c['stations'] or o['destination'] not in c['nodes']:
            raise ValueError('duplicate order or unknown station/destination')
        ids.add(o['id'])
        for k in ('created_ms', 'cook_ms', 'external_ms', 'deadline_ms'):
            integer(o[k], k)
        if o['deadline_ms'] <= o['created_ms']:
            raise ValueError('deadline must follow creation')
    integer(c.get('batch_ms', 1000), 'batch_ms')
    for key in ('pickup_service_ms', 'drop_service_ms'):
        integer(c.get(key, 5000), key)
    for key, default in (('radius_m', 1500), ('cell_size_m', 1000)):
        positive(c.get(key, default), key)
    positive(c.get('load_penalty_m', 500), 'load_penalty_m', allow_zero=True)
    for e in c.get('events', []):
        integer(e['t'], 'event t')
        if e['type'] == 'cancel':
            if e['id'] not in ids:
                raise ValueError('cancel references unknown order')
        elif e['type'] == 'rider_online':
            if e['id'] not in {r['id'] for r in c['riders']} or type(e['online']) is not bool:
                raise ValueError('invalid rider_online event')
        else:
            raise ValueError('unsupported external event')
    if 'horizon_ms' in c:
        integer(c['horizon_ms'], 'horizon_ms')
        if c['orders'] and c['horizon_ms'] < max(o['created_ms'] for o in c['orders']):
            raise ValueError('horizon must include all order creations')


class RelaySimulation:
    """One writer, deterministic event queue, graph execution and route insertion.

    baseline: original distance + 500m/load scoring and online/capacity filter.
    improved: legal pickup/drop insertion, deadlines for ALL affected orders.
    Both execute against the same physical graph; illegal baseline proposals
    are recorded as failed at execution, never as successful illegal trips.
    """
    def __init__(self, config, mode='improved', profile=False):
        self.config = copy.deepcopy(config)
        validate_config(self.config)
        if mode not in ('baseline', 'qualified_distance', 'improved'):
            raise ValueError('unknown mode')
        self.mode = mode
        self.profile = profile
        self.dispatch_wall_us = []
        self.graph = RoadGraph(self.config)
        self.now = 0
        self.events, self.counter = [], 0
        self.dispatch_times = set()
        self.orders = {o['id']: dict(o, status='not_created', rider=None) for o in self.config['orders']}
        self.riders = {}
        self.grid = Grid(self.config.get('cell_size_m', 1000))
        self.station_servers = {s: [0] * v.get('servers', 1) for s, v in self.config['stations'].items()}
        self.station_wait_heap = {s: [] for s in self.station_servers}
        self.station_waiting = {s: set() for s in self.station_servers}
        self.log, self.matches = [], []
        self.pending = set()
        self.stats = Counter()
        for value in self.config['riders']:
            r = Rider(value['id'], value['node'], value.get('capacity', 3),
                      value.get('speed_mps', 4), set(value.get('campuses', [])),
                      set(value.get('gates', [])), value.get('vehicle', 'bike'),
                      value.get('permit_until', 10**15), value.get('online', True))
            self.riders[r.id] = r
            self.index(r)
        for o in self.orders.values():
            self.push(o['created_ms'], 0, 'created', o['id'])
            self.push(o['deadline_ms'], 8, 'deadline', o['id'])
        for e in self.config.get('events', []):
            self.push(e['t'], 0, e['type'], e)

    def push(self, t, priority, kind, data):
        if t < self.now:
            raise AssertionError('clock cannot go backwards')
        self.counter += 1
        heapq.heappush(self.events, (t, priority, self.counter, kind, data))

    def record(self, kind, **values):
        self.log.append(dict(seq=len(self.log) + 1, t=self.now, type=kind, **values))

    def index(self, r):
        if r.online and len(r.orders) < r.capacity:
            n = self.graph.nodes[r.node]
            self.grid.put(r.id, n['x'], n['y'])
        else:
            self.grid.remove(r.id)

    def request_dispatch(self):
        batch = self.config.get('batch_ms', 1000)
        t = ((self.now + batch - 1) // batch) * batch if batch else self.now
        if t not in self.dispatch_times:
            self.dispatch_times.add(t)
            self.push(t, 9, 'dispatch', None)

    def service(self, stop):
        return self.config.get('pickup_service_ms' if stop.kind == 'pickup' else 'drop_service_ms', 5000)

    def project(self, r, route, check_deadlines):
        """Return stop completion times, route end; preserve the in-flight leg.

        For a moving rider, route[0] and next_at are immutable until arrival.
        Thus dispatch never teleports a rider or restarts an unfinished edge.
        """
        node, t = r.node, self.now
        carried = set(r.carried)
        times = []
        for i, stop in enumerate(route):
            if i == 0 and r.next_at is not None:
                if not r.route or stop != r.route[0]:
                    return None
                t = r.next_at
            else:
                leg = self.graph.travel(node, stop.node, r)
                if leg is None:
                    return None
                t += leg[0] + self.service(stop)
            node = stop.node
            if t > r.permit_until:
                return None
            o = self.orders[stop.order]
            if o['status'] in ('cancelled', 'expired', 'failed'):
                times.append(t)
                continue
            if stop.kind == 'pickup':
                carried.add(stop.order)
            else:
                if stop.order not in carried:
                    return None
                carried.remove(stop.order)
                if check_deadlines and t > o['deadline_ms']:
                    return None
            if len(carried) > r.capacity:
                return None
            times.append(t)
        return times, t

    def plan(self, r, o, check_deadlines=True):
        if self.graph.nodes[o['station']]['campus'] not in r.campuses:
            return None, 'campus_or_permit'
        if self.now >= r.permit_until:
            return None, 'campus_or_permit'
        pickup = Stop('pickup', o['id'], o['station'])
        drop = Stop('drop', o['id'], o['destination'])
        # Baseline gets a conservative append-only route adapter, not an
        # improvement to its historical distance/load ranking.
        positions = range(1 if r.next_at is not None else 0, len(r.route) + 1)
        if not check_deadlines:
            positions = [len(r.route)]
        old = self.project(r, r.route, False)
        old_end = old[1] if old else self.now
        best, legal_exists = None, False
        for i in positions:
            with_pickup = r.route[:i] + [pickup] + r.route[i:]
            drop_positions = range(i + 1, len(with_pickup) + 1) if check_deadlines else [len(with_pickup)]
            for j in drop_positions:
                route = with_pickup[:j] + [drop] + with_pickup[j:]
                projection = self.project(r, route, False)
                if projection is None:
                    continue
                legal_exists = True
                if check_deadlines and self.project(r, route, True) is None:
                    continue
                times, end = projection
                score = (end - old_end, times[j], i, j)
                if best is None or score < best[0]:
                    best = score, route, times
        if best:
            return best, None
        return None, 'deadline_infeasible' if legal_exists else 'no_legal_route_or_permit'

    def start_leg(self, r):
        if r.next_at is not None or not r.route:
            return
        stop = r.route[0]
        leg = self.graph.travel(r.node, stop.node, r)
        assert leg is not None
        r.next_at = self.now + leg[0] + self.service(stop)
        r.first_leg_m = leg[1]
        r.generation += 1
        self.push(r.next_at, 3, 'stop', (r.id, r.generation))

    def decision(self, oid, candidates, reasons):
        """Optional observer for per-order explanations before selection."""

    def dispatch(self):
        self.stats['dispatches'] += 1
        for oid in sorted(self.pending, key=lambda i: (self.orders[i]['deadline_ms'], self.orders[i]['created_ms'], i)):
            o = self.orders[oid]
            station = self.graph.nodes[o['station']]
            radius = self.config.get('radius_m', 1500)
            candidates = []
            reasons = Counter()
            for rid in sorted(self.grid.near(station['x'], station['y'], radius)):
                r = self.riders[rid]
                n = self.graph.nodes[r.node]
                dist = math.hypot(n['x'] - station['x'], n['y'] - station['y'])
                if dist > radius or not r.online or len(r.orders) >= r.capacity:
                    continue
                self.stats['candidate_checks'] += 1
                if self.mode == 'baseline':
                    candidates.append((dist + self.config.get('load_penalty_m', 500) * len(r.orders), rid, None))
                else:
                    plan, reason = self.plan(r, o, check_deadlines=self.mode == 'improved')
                    if plan is None:
                        reasons[reason] += 1
                    else:
                        score = plan[0][0] if self.mode == 'improved' else dist + self.config.get('load_penalty_m', 500) * len(r.orders)
                        candidates.append((score, rid, plan))
            self.decision(oid, candidates, reasons)
            if not candidates:
                o['last_no_candidate_reason'] = ','.join(sorted(reasons)) if reasons else 'radius_online_or_capacity'
                continue
            score, rid, plan = min(candidates, key=lambda x: (x[0], x[1]))
            r = self.riders[rid]
            if self.mode == 'baseline':
                plan, reason = self.plan(r, o, check_deadlines=False)
                if plan is None:
                    o.update(status='failed', failure_reason=reason, proposed_rider=rid)
                    self.pending.remove(oid)
                    self.stats['invalid_proposals'] += 1
                    self.record('execution_blocked', order=oid, rider=rid, reason=reason)
                    continue
            o.update(status='assigned', rider=rid, assigned_ms=self.now)
            self.pending.remove(oid)
            r.orders.add(oid)
            r.route = plan[1]
            self.matches.append(dict(order=oid, rider=rid, t=self.now, score=score,
                                     score_unit='incremental_ms' if self.mode == 'improved' else 'metre_equivalent',
                                     predicted_delivery_ms=plan[2][next(i for i, s in enumerate(r.route) if s.order == oid and s.kind == 'drop')]))
            self.record('assigned', order=oid, rider=rid)
            self.index(r)
            self.start_leg(r)

    def handle(self, kind, value):
        if kind == 'dispatch':
            self.dispatch_times.remove(self.now)
            start = time.perf_counter_ns() if self.profile else 0
            self.dispatch()
            if self.profile:
                self.dispatch_wall_us.append((time.perf_counter_ns() - start) / 1000)
            return
        if kind == 'rider_online':
            r = self.riders[value['id']]
            r.online = value['online']
            self.index(r)
            self.record(kind, rider=r.id, online=r.online)
            self.request_dispatch()
            return
        if kind == 'stop':
            rid, generation = value
            r = self.riders[rid]
            if generation != r.generation:
                return
            stop = r.route.pop(0)
            r.node, r.next_at = stop.node, None
            r.distance_m += r.first_leg_m
            o = self.orders[stop.order]
            if o['status'] not in ('cancelled', 'expired', 'failed'):
                if stop.kind == 'pickup':
                    assert o['status'] == 'assigned'
                    o.update(status='picked_up', picked_up_ms=self.now)
                    r.carried.add(o['id'])
                else:
                    assert o['status'] == 'picked_up' and o['id'] in r.carried
                    o.update(status='delivered', delivered_ms=self.now)
                    r.carried.remove(o['id'])
                    r.orders.remove(o['id'])
                self.record(stop.kind, order=o['id'], rider=rid, node=stop.node)
            self.index(r)
            self.start_leg(r)
            self.request_dispatch()
            return
        oid = value['id'] if kind == 'cancel' else value
        o = self.orders[oid]
        if kind == 'cancel':
            if o['status'] == 'not_created':
                self.record('cancel_rejected', order=oid, reason='not_created')
            elif o['status'] == 'picked_up':
                self.record('cancel_rejected', order=oid, reason='manual_handover_required')
            elif o['status'] not in ('delivered', 'cancelled', 'expired', 'failed'):
                if o['rider'] is not None:
                    r = self.riders[o['rider']]
                    r.orders.remove(oid)
                    # Keep the locked stop; delete all other cancelled stops.
                    keep = 1 if r.next_at is not None else 0
                    r.route = r.route[:keep] + [s for s in r.route[keep:] if s.order != oid]
                    self.index(r)
                self.station_waiting[o['station']].discard(oid)
                o.update(status='cancelled', cancelled_ms=self.now)
                self.pending.discard(oid)
                self.record('cancelled', order=oid)
                self.request_dispatch()
            return
        if kind == 'deadline':
            if o['status'] in ('awaiting_food', 'external', 'sorting', 'ready'):
                self.station_waiting[o['station']].discard(oid)
                o.update(status='expired', expired_ms=self.now)
                self.pending.discard(oid)
                self.record('expired', order=oid)
            return
        if kind == 'created':
            o['status'] = 'awaiting_food'
            self.record('created', order=oid)
            self.push(self.now + o['cook_ms'], 1, 'food_ready', oid)
        elif kind == 'food_ready' and o['status'] == 'awaiting_food':
            o.update(status='external', food_ready_ms=self.now)
            self.record('food_ready', order=oid)
            self.push(self.now + o['external_ms'], 1, 'external_arrival', oid)
        elif kind == 'external_arrival' and o['status'] == 'external':
            o.update(status='sorting', station_arrival_ms=self.now)
            slots = self.station_servers[o['station']]
            server = min(range(len(slots)), key=lambda i: (slots[i], i))
            start = max(self.now, slots[server])
            finish = start + self.config['stations'][o['station']].get('sort_ms', 10000)
            slots[server] = finish
            o['sort_start_ms'] = start
            heap = self.station_wait_heap[o['station']]
            waiting = self.station_waiting[o['station']]
            while heap and heap[0][0] <= self.now:
                _, started_id = heapq.heappop(heap)
                waiting.discard(started_id)
            if start > self.now:
                heapq.heappush(heap, (start, oid))
                waiting.add(oid)
            queued = len(waiting)
            self.stats['station_queue_peak'] = max(self.stats['station_queue_peak'], queued)
            self.record('external_arrival', order=oid, station=o['station'], sort_start_ms=start)
            self.push(finish, 2, 'station_ready', oid)
        elif kind == 'station_ready' and o['status'] == 'sorting':
            o.update(status='ready', station_ready_ms=self.now)
            self.pending.add(oid)
            self.record('handover_confirmed', order=oid, station=o['station'])
            self.request_dispatch()

    def check(self):
        seen = set()
        for r in self.riders.values():
            assert len(r.orders) <= r.capacity
            assert not (seen & r.orders)
            seen |= r.orders
            assert r.carried <= r.orders
            assert (r.id in self.grid.locations) == (r.online and len(r.orders) < r.capacity)
            assert bool(r.route) == (r.next_at is not None)
            for oid in r.orders:
                assert self.orders[oid]['rider'] == r.id
                assert self.orders[oid]['status'] in ('assigned', 'picked_up')
        assert seen == {o['id'] for o in self.orders.values() if o['status'] in ('assigned', 'picked_up')}
        assert self.pending == {o['id'] for o in self.orders.values() if o['status'] == 'ready'}
        assert len({m['order'] for m in self.matches}) == len(self.matches)

    def run(self, check_each=False):
        horizon = self.config.get('horizon_ms', max((o['deadline_ms'] for o in self.orders.values()), default=0) + 600000)
        while self.events and self.events[0][0] <= horizon:
            self.now, _, _, kind, value = heapq.heappop(self.events)
            self.handle(kind, value)
            if check_each:
                self.check()
        self.check()
        return dict(mode=self.mode, summary=self.summary(),
                    orders=[self.orders[k] for k in sorted(self.orders)],
                    riders=[dict(id=r.id, node=r.node, distance_m=r.distance_m,
                                 outstanding=sorted(r.orders), carried=sorted(r.carried))
                            for r in sorted(self.riders.values(), key=lambda r: r.id)],
                    matches=self.matches, events=self.log, stats=dict(self.stats))

    def summary(self):
        orders = list(self.orders.values())
        delivered = [o for o in orders if o['status'] == 'delivered']
        cancelled = sum(o['status'] == 'cancelled' for o in orders)
        denominator = len(orders) - cancelled
        ontime = sum(o['delivered_ms'] <= o['deadline_ms'] for o in delivered)
        durations = [o['delivered_ms'] - o['created_ms'] for o in delivered]
        campus = [o['delivered_ms'] - o['station_arrival_ms'] for o in delivered]
        ready = [o for o in orders if 'station_ready_ms' in o]
        waits = [o['assigned_ms'] - o['station_ready_ms'] for o in orders if 'assigned_ms' in o]
        distance = sum(r.distance_m for r in self.riders.values())
        return dict(total_orders=len(orders), cancelled=cancelled, non_cancelled_orders=denominator,
                    statuses=dict(sorted(Counter(o['status'] for o in orders).items())),
                    assigned=len(self.matches), delivered=len(delivered), ontime=ontime,
                    completion_rate=len(delivered) / denominator if denominator else None,
                    ontime_completion_rate=ontime / denominator if denominator else None,
                    late_delivered=len(delivered) - ontime,
                    unserved=denominator - len(delivered),
                    invalid_proposals=self.stats['invalid_proposals'],
                    total_delivery_p95_ms=percentile(durations, .95),
                    campus_delivery_p95_ms=percentile(campus, .95),
                    assigned_wait_p95_ms=percentile(waits, .95),
                    station_sort_queue_p95_ms=percentile([o['sort_start_ms'] - o['station_arrival_ms'] for o in orders if 'sort_start_ms' in o], .95),
                    station_dwell_p95_ms=percentile([o['picked_up_ms'] - o['station_arrival_ms'] for o in orders if 'picked_up_ms' in o], .95),
                    station_queue_peak=self.stats['station_queue_peak'],
                    total_distance_m=round(distance, 3),
                    metres_per_delivered=round(distance / len(delivered), 3) if delivered else None,
                    ready_orders=len(ready),
                    no_candidate_reasons=dict(Counter(o.get('last_no_candidate_reason', 'upstream_or_execution') for o in orders if o['status'] in ('expired', 'failed', 'ready'))))


def compare(config, check_each=False):
    return {mode: RelaySimulation(config, mode).run(check_each)
            for mode in ('baseline', 'qualified_distance', 'improved')}
