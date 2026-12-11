"""python main.py --input demo.jsonl --batch-ms 20 --output result.json"""
import argparse
import json
from engine import Engine, Runner


def main():
    p = argparse.ArgumentParser(description='事件驱动外卖撮合教学原型')
    p.add_argument('--input', default='demo.jsonl')
    p.add_argument('--output', default='result.json')
    p.add_argument('--batch-ms', type=int, default=0)
    p.add_argument('--radius', type=float, default=1500)
    p.add_argument('--cell-size', type=float, default=1000)
    p.add_argument('--load-penalty', type=float, default=500)
    p.add_argument('--scan', action='store_true')
    args = p.parse_args()
    engine = Engine(args.radius, args.cell_size, args.load_penalty, args.scan)
    runner = Runner(engine, args.batch_ms)
    with open(args.input, encoding='utf-8-sig') as f:
        for line_number, line in enumerate(f, 1):
            if line.strip():
                try:
                    runner.feed(json.loads(line))
                except (ValueError, KeyError, TypeError) as exc:
                    raise SystemExit(f'输入第 {line_number} 行错误：{exc}') from exc
    runner.finish()
    engine.check()
    with open(args.output, 'w', encoding='utf-8') as f:
        json.dump(dict(engine.snapshot(), stats=dict(engine.stats)), f, ensure_ascii=False, indent=2)
    print(f'处理 {engine.seq} 个事件，分配 {len(engine.matches)} 单；结果：{args.output}')


if __name__ == '__main__':
    main()
