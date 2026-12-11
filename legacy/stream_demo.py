"""Replay the original benchmark with live matched-order counters."""
import argparse
import time
from benchmark import workload
from engine import Engine, Runner


def main():
    parser = argparse.ArgumentParser(description="初版撮合器 · 大流量回放")
    parser.add_argument("--orders", type=int, default=100_000)
    parser.add_argument("--riders", type=int, default=2_000)
    parser.add_argument("--report-every", type=int, default=10_000)
    parser.add_argument("--scan", action="store_true", help="改用全骑手扫描")
    args = parser.parse_args()
    if min(args.orders, args.riders, args.report_every) < 1:
        parser.error("单数、骑手数和报告间隔必须为正")
    print(f"准备 {args.orders:,} 笔订单 / {args.riders:,} 名骑手 / "
          f"{'全扫描' if args.scan else '网格索引'} / 20 ms 逻辑批次", flush=True)
    init, events = workload(args.riders, args.orders, 20261009, 20000)
    engine = Engine(scan=args.scan)
    runner = Runner(engine, 20)
    for event in init:
        runner.feed(event)
    start = time.perf_counter()
    submitted = 0
    for event in events:
        runner.feed(event)
        if event["type"] == "order":
            submitted += 1
            if submitted % args.report_every == 0:
                matched = len(engine.matches)
                elapsed = time.perf_counter() - start
                print(f"已输入 {submitted:>9,} 单  |  已撮合 {matched:>9,} 单  |  "
                      f"{elapsed:6.2f} 秒  |  {matched/elapsed:>9,.0f} 单/秒", flush=True)
    runner.finish()
    elapsed = time.perf_counter() - start
    engine.check()
    matched = len(engine.matches)
    print(f"完成：{matched:,}/{submitted:,} 单完成撮合；{elapsed:.3f} 秒，"
          f"平均 {matched/elapsed:,.0f} 单/秒。另处理 {len(events)-submitted:,} 条非订单事件。")
    print("合成内存回放：耗时含进度打印，不含数据生成、骑手初始化和末尾校验。")
    print("撮合指曾分到骑手；旧单取消用于释放容量，不代表送达。")


if __name__ == "__main__":
    main()
