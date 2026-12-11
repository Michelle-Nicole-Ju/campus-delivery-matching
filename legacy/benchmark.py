"""相同事件、半径、评分、批规则，对比网格与全骑手扫描。"""
import argparse
import json
import os
import platform
import random
import statistics
import time
from collections import Counter
from engine import Engine, Runner


def percentile(values, q):
    a = sorted(values)
    return a[min(len(a)-1, int((len(a)-1)*q))] if a else 0


def workload(nr, cycles, seed, side):
    rng = random.Random(seed)
    init = [dict(seq=i+1, t=0, type='rider', id=i, x=rng.random()*side,
                 y=rng.random()*side, capacity=3) for i in range(nr)]
    events = []
    for i in range(cycles):
        t = i*5+1
        events.append(dict(type='order', id=i, t=t, x=rng.random()*side,
                           y=rng.random()*side, customer_x=rng.random()*side,
                           customer_y=rng.random()*side, deadline=t+2000))
        events.append(dict(type='rider', id=rng.randrange(nr), t=t+1,
                           x=rng.random()*side, y=rng.random()*side, online=rng.random()>.02))
        if i >= 200:
            events.append(dict(type='cancel', id=i-200, t=t+2))
    for seq, e in enumerate(events, nr+1):
        e['seq'] = seq
    return init, events


def run_once(init, events, batch, scan):
    engine = Engine(scan=scan)
    runner = Runner(engine, batch)
    for e in init:
        runner.feed(e)
    engine.stats.clear()
    latency = []
    start = time.perf_counter_ns()
    for e in events:
        t = time.perf_counter_ns()
        runner.feed(e)
        latency.append((time.perf_counter_ns()-t)/1000)
    t = time.perf_counter_ns()
    runner.finish()
    finish_us = (time.perf_counter_ns()-t)/1000
    elapsed = (time.perf_counter_ns()-start)/1e9
    engine.check()  # 不变量检查不计入热路径
    waits = [m['wait_ms'] for m in engine.matches]
    result = dict(mode='scan' if scan else 'grid', batch_ms=batch, events=len(events),
                  seconds=elapsed, events_per_second=len(events)/elapsed,
                  feed_p50_us=percentile(latency, .5), feed_p95_us=percentile(latency, .95),
                  feed_p99_us=percentile(latency, .99), finish_us=finish_us,
                  assigned=len(engine.matches), assignment_rate=len(engine.matches)/len(engine.orders),
                  wait_p99_ms=percentile(waits, .99),
                  pickup_mean_m=statistics.mean(m['pickup_m'] for m in engine.matches) if engine.matches else 0,
                  final_status=dict(Counter(o.status for o in engine.orders.values())),
                  stats=dict(engine.stats))
    return result, engine.snapshot()


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--riders', type=int, default=2000)
    p.add_argument('--cycles', type=int, default=10000)
    p.add_argument('--repeat', type=int, default=3)
    p.add_argument('--side', type=float, default=20000)
    p.add_argument('--output', default='benchmark_results.json')
    args = p.parse_args()
    if args.riders < 1 or args.cycles < 1 or args.repeat < 1 or args.side <= 0:
        p.error('所有规模参数必须为正')
    init, events = workload(args.riders, args.cycles, 20261009, args.side)
    # 独立小规模预热，不污染正式状态。
    wi, we = workload(50, 100, 1, args.side)
    run_once(wi, we, 0, False)
    results = []
    for batch in (0, 20):
        for rep in range(args.repeat):
            reference = None
            # 交替顺序，减轻总是先跑某实现的偏差。
            for scan in ((False, True) if rep % 2 == 0 else (True, False)):
                result, snapshot = run_once(init, events, batch, scan)
                if reference is not None:
                    assert snapshot == reference, '优化版与全扫描版结果不一致'
                reference = snapshot
                result['repeat'] = rep+1
                results.append(result)
                print(f"{result['mode']:4} batch={batch:2} repeat={rep+1} events/s={result['events_per_second']:.0f} p99={result['feed_p99_us']:.1f}us assigned={result['assigned']}")
    data = dict(environment=dict(python=platform.python_version(), os=platform.platform(),
                                 processor=platform.processor(), logical_cpus=os.cpu_count()),
                workload=dict(riders=args.riders, cycles=args.cycles, side_m=args.side,
                              seed=20261009, repeat=args.repeat), results=results)
    with open(args.output, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


if __name__ == '__main__':
    main()
