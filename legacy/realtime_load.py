"""Bounded wall-clock replay of the original matcher, with an independent arrival schedule."""
import argparse
from bisect import bisect_right
from collections import Counter
import json
from pathlib import Path
import random
import time

from engine import Engine, Runner


def run(rate, duration, pool, online):
    rng = random.Random(20261009)
    engine = Engine()
    runner = Runner(engine, 20)
    seq = 0
    def feed(t, kind, **fields):
        nonlocal seq
        seq += 1
        runner.feed(dict(seq=seq, t=t, type=kind, **fields))

    def xy():
        return dict(x=rng.random()*20000, y=rng.random()*20000)

    for i in range(pool):
        feed(0, 'rider', id=i, online=i < online, **xy())
    horizon = duration*1000
    scheduled = [(t, 'tick', {}) for t in range(20, horizon+2040, 20)]
    for i in range(rate*duration):
        t = i*1000//rate
        scheduled.extend(((t, 'order', dict(id=i, deadline=t+2000,
                                          customer_x=0, customer_y=0, **xy())),
                          (t+1000, 'cancel', dict(id=i))))
    for i in range(online*duration//5):
        scheduled.append((i*5000//online, 'rider', dict(id=i % online, **xy())))
    scheduled.sort(key=lambda e:e[0])
    due = [e[0] for e in scheduled]
    created, delays, samples = {}, [], []
    seen = peak = processed = received = closed = 0
    sample_at = 1000
    start = time.monotonic()
    for t, kind, fields in scheduled:
        remaining = start+t/1000-time.monotonic()
        if remaining > 0:
            time.sleep(remaining)
        peak = max(peak, bisect_right(due,(time.monotonic()-start)*1000)-processed)
        feed(t,kind,**fields)
        processed += 1
        if kind == 'order':
            created[fields['id']] = t
            received += 1
        elif kind == 'cancel' and engine.orders[fields['id']].rider is None:
            closed += 1
        elapsed = (time.monotonic()-start)*1000
        for match in engine.matches[seen:]:
            delays.append(elapsed-created[match['order']])
        seen = len(engine.matches)
        if elapsed >= sample_at:
            samples.append(dict(wall_ms=round(elapsed), backlog=max(0,bisect_right(due,elapsed)-processed),
                                pending=received-seen-closed, assigned=seen))
            sample_at = (int(elapsed)//1000+1)*1000
        if elapsed > horizon+10000:
            raise TimeoutError('replay exceeded the bounded drain budget')
    engine.check()
    delays.sort()
    return dict(orders_per_second=rate, seconds=duration, rider_pool=pool,
                online_riders=online, position_updates_per_second=online/5,
                orders=received, assigned=seen, assignment_rate=seen/received,
                dispatch_p95_ms=round(delays[(len(delays)*95+99)//100-1],3) if delays else None,
                peak_due_event_backlog=peak, peak_sampled_pending=max((s['pending'] for s in samples),default=0),
                final_orders=dict(Counter(o.status for o in engine.orders.values())),
                samples=samples)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--rate',type=int,default=100)
    p.add_argument('--seconds',type=int,default=20)
    p.add_argument('--pool',type=int,default=50000)
    p.add_argument('--online',type=int,default=10000)
    p.add_argument('--output',type=Path)
    a=p.parse_args()
    if not (1<=a.rate<=1000 and 1<=a.seconds<=60 and 1<=a.online<=a.pool<=50000):
        p.error('bounded limits: 1–1000 orders/s, 1–60 seconds, up to 50,000 riders')
    result=run(a.rate,a.seconds,a.pool,a.online)
    if a.output:
        a.output.write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k!='samples'},ensure_ascii=False),flush=True)


if __name__=='__main__':
    main()
