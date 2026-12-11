"""python main.py demo | compare --input config.json | experiment"""
import argparse
import json
from pathlib import Path
import statistics
import time

from campus import RelaySimulation, compare, percentile
from scenarios import scenario


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def experiments(seeds, count):
    rows = []
    for kind in ('normal', 'peak', 'cook_delay', 'arrival_burst', 'gate_restricted', 'offline'):
        for seed in seeds:
            c = scenario(seed, kind, count)
            for mode in ('baseline', 'qualified_distance', 'improved'):
                start = time.perf_counter_ns()
                sim = RelaySimulation(c, mode, profile=True)
                result = sim.run()
                elapsed_ms = (time.perf_counter_ns() - start) / 1e6
                rows.append(dict(scenario=kind, seed=seed, mode=mode,
                                 simulation_wall_ms=round(elapsed_ms, 3),
                                 dispatch_p99_us=percentile(sim.dispatch_wall_us, .99),
                                 **result['summary']))
    return dict(notice='Synthetic simulation; no real-campus improvement or performance SLA is established.',
                seeds=seeds, orders_per_run=count, rows=rows)


def report(data):
    lines = ['# 校门接力配送：合成场景对照结果', '',
             '这是教学仿真，不是交大现场试验。全部预设场景和种子均报告，没有挑选优胜结果。', '',
             f"每次 {data['orders_per_run']} 单，种子 {data['seeds']}；下表比例为各次运行算术均值。", '',
             'baseline：原评分规则＋追加式执行路线。qualified_distance：先过滤不可执行候选，仍按原评分和追加路线。',
             'improved：资格过滤＋全路线时限检查＋取送插入。',
             '三组到站、分拣、路网、骑手初态一致；不合法的基线派单记为执行失败，不会模拟违规通行。',
             '因此同时报告 qualified_distance，避免把过滤不合格骑手的效果都归因于路线算法。', '',
             '| 场景 | 模式 | 完成率 | 准时完成率 | 未服务单/次 | 不可执行提议/次 | 完成单总时长P95均值(秒) |',
             '|---|---|---:|---:|---:|---:|---:|']
    names = dict(normal='常规', peak='高峰', cook_delay='出餐延误', arrival_burst='集中到站',
                 gate_restricted='部分通道权限受限', offline='停止接新单/恢复')
    for kind, name in names.items():
        for mode in ('baseline', 'qualified_distance', 'improved'):
            rows = [r for r in data['rows'] if r['scenario'] == kind and r['mode'] == mode]
            mean = lambda k: statistics.mean(r[k] for r in rows)
            p95s = [r['total_delivery_p95_ms'] / 1000 for r in rows if r['total_delivery_p95_ms'] is not None]
            p95 = f'{statistics.mean(p95s):.1f}' if p95s else '—'
            lines.append(f"| {name} | {mode} | {mean('completion_rate'):.1%} | {mean('ontime_completion_rate'):.1%} | {mean('unserved'):.1f} | {mean('invalid_proposals'):.1f} | {p95} |")
    lines += ['', '## 指标解释', '',
              '- 准时完成率＝承诺时间内完成的订单数÷非取消订单数。上游延误和未服务订单都保留在分母。',
              '- 完成率＝送至楼栋柜/架的订单数÷非取消订单数。此处没有模拟学生领取，不能称为已由学生签收。',
              '- 未服务包含过期、执行失败和观察截止时未完成的订单；终态明细见 JSON。',
              '- 时长P95只统计已完成订单，必须连同未服务数阅读。各次P95均值不是把全部订单合并后计算的P95。',
              '- 不可执行提议指基线已选中骑手，但执行适配器发现资格/合法路网/证件时效不允许履约。它不是实测事故数。',
              '- 距离、排队时长、分配等待、逐次结果及失败原因见 experiment.json。',
              '- qualified_distance 控制了合法资格/路网过滤；与 improved 的差异仍同时涉及路线插入和时限检查，未完全分离两者贡献。',
              '- 新策略可能牺牲晚到订单的完成数量来满足硬时限；未证明所有负载下都更好。',
              '- 合成路网故意包含绕路、资格差异和供需压力，不能据此估算现实收益百分比。',
              '- simulation_wall_ms 是整个离线仿真的墙钟耗时；dispatch_p99_us 是 flush/dispatch 整批计算P99，均不是订单端到端延迟或生产SLA。',
              '- offline 场景只模拟停止接新单，已经承接的任务仍执行，不代表骑手物理失联后的恢复。', '']
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description='校园校门接力配送教学原型（Python 3.9+，仅标准库）')
    sub = parser.add_subparsers(dest='command', required=True)
    demo = sub.add_parser('demo', help='生成示例并运行三组对照')
    demo.add_argument('--output-dir', default='results')
    demo.add_argument('--seed', type=int, default=42)
    demo.add_argument('--orders', type=int, default=40)
    run = sub.add_parser('run', help='运行自定义配置')
    run.add_argument('--input', required=True)
    run.add_argument('--mode', choices=['baseline', 'qualified_distance', 'improved'], default='improved')
    run.add_argument('--output', default='results/run.json')
    comp = sub.add_parser('compare', help='同配置三组对照')
    comp.add_argument('--input', required=True)
    comp.add_argument('--output', default='results/comparison.json')
    exp = sub.add_parser('experiment', help='六类场景、多随机种子对照')
    exp.add_argument('--seeds', default='11,22,33,44,55')
    exp.add_argument('--orders', type=int, default=80)
    exp.add_argument('--output-dir', default='results')
    args = parser.parse_args()
    try:
        if args.command in ('demo', 'experiment') and args.orders < 1:
            parser.error('--orders must be positive')
        if args.command == 'demo':
            c = scenario(args.seed, count=args.orders)
            write(Path(args.output_dir) / 'demo_config.json', c)
            result = compare(c, check_each=True)
            write(Path(args.output_dir) / 'demo_comparison.json', result)
            print(json.dumps({k: v['summary'] for k, v in result.items()}, ensure_ascii=False, indent=2))
        elif args.command == 'experiment':
            seeds = [int(s) for s in args.seeds.split(',')]
            data = experiments(seeds, args.orders)
            write(Path(args.output_dir) / 'experiment.json', data)
            target = Path(args.output_dir) / '实验结果.md'
            target.write_text(report(data), encoding='utf-8')
            print(target)
        else:
            c = json.loads(Path(args.input).read_text(encoding='utf-8-sig'))
            result = compare(c, check_each=True) if args.command == 'compare' else RelaySimulation(c, args.mode).run(check_each=True)
            write(args.output, result)
            print(args.output)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
