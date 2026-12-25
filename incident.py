"""Local language classification and deterministic replay of a rider outage."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import unicodedata

from campus import RelaySimulation
from scenarios import scenario

# Match RelaySimulation.run and the 40-order workbench's observation window.
HORIZON_MS = max(o['deadline_ms'] for o in scenario(42, count=40)['orders']) + 600000
MODEL = Path(__file__).parent / 'models' / 'qwen2.5-0.5b-instruct-q4_k_m.gguf'
CATEGORIES = ('车辆故障', '电量耗尽', '身体不适', '其他停运', '正常')
RULES = {
    '电量耗尽': r'没电|电量不足|电量耗尽|电池耗尽|电用完',
    '车辆故障': r'坏了|故障|爆胎|扎胎|漏气|抛锚|掉链|链条断|坏掉|趴窝|刹车失灵|车坏',
    '身体不适': r'不舒服|身体不适|头晕|生病|受伤|摔倒|肚子疼',
    '其他停运': r'停运|停工|暂停接单|暂停配送|(?:无法|不能)(?:继续)?(?:正常)?(?:送|配送|接单|骑行)|送不了|接不了'
}


def model_ready():
    return MODEL.is_file() and bool(shutil.which('llama-completion'))


def classify(message):
    """Only the incident category comes from the model. No executable output."""
    examples = [
        ('骑手12电瓶车坏了，无法接单', '车辆故障'),
        ('骑手05要换电池，电量不够', '电量耗尽'),
        ('骑手02送完几单？', '正常'),
        ('骑手01发烧，要休息', '身体不适'),
        ('骑手08家里有事要停工', '其他停运'),
        ('骑手06车胎漏气，停20分钟', '车辆故障'),
    ]
    prompt = '<|im_start|>system\n判断骑手停止配送的原因。只输出类别。<|im_end|>\n'
    for example, category in examples:
        prompt += f'<|im_start|>user\n{example}<|im_end|>\n<|im_start|>assistant\n{category}<|im_end|>\n'
    prompt += f'<|im_start|>user\n{message}<|im_end|>\n<|im_start|>assistant\n'
    grammar = 'root ::= ' + ' | '.join(json.dumps(c, ensure_ascii=False) for c in CATEGORIES)
    proc = subprocess.run(
        ['llama-completion', '-m', str(MODEL), '--device', 'none', '-t', '3',
         '--no-conversation', '--no-display-prompt', '--no-warmup', '--temp', '0',
         '-c', '1024', '-n', '16', '--grammar', grammar, '-p', prompt],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        timeout=25, check=True, encoding='utf-8', errors='replace')
    for line in proc.stdout.splitlines():
        label = line.split('[end of text]')[0].strip()
        if label in CATEGORIES:
            return label
    raise ValueError('模型输出无法识别')


def number(s):
    if s.isdecimal():
        return int(s)
    digits = '零一二三四五六七八九'
    s = s.replace('两', '二').replace('〇', '零')
    if all(c in digits for c in s):
        return int(''.join(str(digits.index(c)) for c in s))
    # Parse the whole duration so 一百分钟 cannot silently become a default
    # or 一百二十一分钟 a truncated 21 minutes.
    digit = '[一二三四五六七八九]'
    match = re.fullmatch(rf'(?:({digit})百)?(?:({digit}?)十({digit}?)|零({digit}))?', s)
    if not match:
        raise ValueError('无法识别的中文数字。')
    hundreds, tens, ones, after_zero = match.groups()
    return (100 * digits.index(hundreds or '零')
            + 10 * (digits.index(tens or '一') if tens is not None else 0)
            + digits.index(ones or after_zero or '零'))


TOKEN = r'[0-9零〇一二三四五六七八九十百千万两]+'
TIME_UNIT = r'小时|分钟|分|钟头'
TIME = rf'({TOKEN}|半)({TIME_UNIT})'
ROLE = r'(?:骑手|配送员|小哥)'
ID_PATTERN = rf'{ROLE}(?:编号)?#?({TOKEN})|({TOKEN})(?:号?{ROLE}|号(?!订单|单|餐|楼))'


def validate_message(msg):
    # A future repair estimate is different from an already completed repair.
    current = re.sub(rf'(?:{TIME_UNIT})(?:以?后|内)(?:才能|才|能|可以|可|会|预计)?(?:恢复|修好)(?:正常)?', '', msg)
    current = re.sub(r'(无法|不能)(继续)?正常', r'\1\2', current)
    negative = (r'[<>\x00?？]|不是|(?:未|并未|没(?:有)?)(?:发生|出|出现|任何)?(?:故障|坏|爆胎|漏气|停运|停工|出问题|没电)'
                r'|没事|已好|不用停|取消停运|没问题|正常|恢复|修好|假如|如果|是否|吗|不需要|无需|不要|未发生|无故障')
    if re.search(negative, current):
        raise ValueError('请描述当前已发生、需要暂停配送的故障。')
    # Check the unit *after* consuming the complete number. A negative
    # lookahead inside a greedy match would backtrack from "20分钟" to "2".
    for pair in re.finditer(rf'{TOKEN}号?(?:和|、|与|及|,|还有|或|以及){TOKEN}', msg):
        if not re.match(TIME_UNIT, msg[pair.end():]):
            raise ValueError('每次仅模拟一名骑手。')
    if re.search(rf'[-.～~至到]{TOKEN}(?:{TIME_UNIT})|秒|小时半|个半|(?:{TOKEN}|半)(?:天|日|周|刻钟|min|h)', msg, re.I):
        raise ValueError('请提供单一停运时长，例如“20分钟”。')


def local_reason(msg):
    source = '本地规则'
    reason = None
    if model_ready():
        try:
            reason = classify(msg)
            source = '本地 Qwen2.5 · 0.5B'
        except (OSError, subprocess.SubprocessError, ValueError):
            source = '本地规则（模型调用失败）'
    explicit = next((k for k, pattern in RULES.items() if re.search(pattern, msg)), None)
    if reason is None:
        reason = explicit or '正常'
    elif explicit and reason != explicit and (explicit != '其他停运' or reason == '正常'):
        reason = explicit
        source += ' · 规则校正'
    return reason, source


def parse_report(message, selected=None, provider='local'):
    if not isinstance(message, str) or not 1 <= len(message.strip()) <= 180:
        raise ValueError('请用 1–180 个字描述故障。')
    if selected is not None and type(selected) is not int:
        raise ValueError('请选择有效的骑手编号。')
    msg = re.sub(r'\s+', '', unicodedata.normalize('NFKC', message))
    msg = msg.replace('个小时', '小时').replace('个钟头', '钟头')
    validate_message(msg)
    ids = re.findall(ID_PATTERN, msg)
    times = re.findall(TIME, msg)
    if len(times) > 1:
        raise ValueError('请只提供一个停运时长。')
    minutes = None
    try:
        riders = {number(a or b) for a, b in ids}
        if times:
            raw, unit = times[0]
            if raw == '半' and unit not in ('小时', '钟头'):
                raise ValueError
            minutes = 30 if raw == '半' else number(raw) * (60 if unit in ('小时', '钟头') else 1)
    except ValueError as exc:
        raise ValueError('请用数字说明骑手编号和分钟数。') from exc
    if len(riders) > 1:
        raise ValueError('每次仅模拟一名骑手。')
    rid = next(iter(riders), selected)
    if selected is not None and rid != selected:
        raise ValueError('描述中的编号与当前骑手不一致，请切回全队或修改编号。')
    if provider == 'astra':
        import astra
        intent = astra.extract(message, selected)
        if (rid is not None and rid != intent['rider']) or (times and minutes != intent['minutes']):
            raise ValueError('模型与原文中的编号或时长不一致，请明确骑手编号和分钟数。')
        rid, minutes, reason = intent['rider'], intent['minutes'], intent['reason']
        source = 'GPT-6.3 Astra'
    elif provider == 'local':
        if rid is None:
            raise ValueError('请注明一名骑手，如“骑手03爆胎，停运20分钟”。也可先选择骑手。')
        reason, source = local_reason(msg)
    else:
        raise ValueError('请选择有效的解析方式。')
    if reason not in CATEGORIES or reason == '正常':
        raise ValueError('未识别到停运故障，请说明故障和预计停运时间。')
    if type(rid) is not int or rid not in range(1, 9):
        raise ValueError('请选择本校区骑手 01–08。')
    if minutes is not None and (type(minutes) is not int or not 1 <= minutes <= 120):
        raise ValueError('本演示支持 1–120 分钟。')
    return dict(rider=rid, minutes=minutes or 20, reason=reason, source=source, default_time=minutes is None)


class OutageSimulation(RelaySimulation):
    """One independent fault per replay, after all normal events at that instant."""
    def __init__(self, config, mode, when, rider, minutes):
        super().__init__(config, mode)
        self.incident = dict(t=when, rider=rider, until=when+minutes*60000,
                             released=[], held=[], decisions={})
        self.push(when, 10, 'outage', rider)
        self.push(self.incident['until'], 0, 'repair', rider)

    def handle(self, kind, value):
        if kind not in ('outage', 'repair'):
            return super().handle(kind, value)
        r = self.riders[value]
        info = self.incident
        r.online = kind == 'repair'
        if r.online:
            if self.parked:
                r.route = self.parked
            self.start_leg(r)
        else:
            # A meal in the bag stays with its owner until repair. Invalidate
            # the original stop so that no pickup can fire during the outage.
            r.generation += 1
            info['held'] = sorted(r.carried)
            info['released'] = sorted(r.orders - r.carried)
            if r.route and r.route[0].order in r.carried:
                r.next_at += info['until'] - self.now
                self.push(r.next_at, 3, 'stop', (r.id, r.generation))
            else:
                r.next_at = None
            r.route = [s for s in r.route if s.order in r.carried]
            self.parked = []
            if r.next_at is None:
                # An aborted pickup leg leaves us at the last confirmed node.
                self.parked, r.route = r.route, []
            for oid in info['released']:
                o = self.orders[oid]
                r.orders.remove(oid)
                o.pop('assigned_ms')
                o.update(status='ready', rider=None)
                if o['deadline_ms'] <= self.now:
                    o.update(status='expired', expired_ms=self.now)
                    self.record('expired', order=oid)
                else:
                    self.pending.add(oid)
                    self.record('requeued', order=oid, rider=r.id)
            # Keep historical allocations in the event log, one current
            # allocation per order in matches (as required by check()).
            self.matches = [m for m in self.matches if m['order'] not in info['released']]
        self.index(r)
        self.record(kind, rider=r.id)
        self.request_dispatch()

    def decision(self, oid, candidates, reasons):
        info = self.incident
        if oid not in info['released']:
            return
        entry = info['decisions'].setdefault(oid, {})
        if not candidates and entry:
            return
        ranked = sorted((score, rid) for score, rid, _ in candidates)
        if entry and not entry['candidates']:
            # Keep the first unsuccessful batch visible until a later retry succeeds.
            entry['initial'] = dict(entry)
        entry.update(t=self.now, candidates=ranked, rejected=dict(reasons))


def simulate(report, when, mode):
    if type(when) is not int or not 0 <= when <= HORIZON_MS:
        raise ValueError('仿真时刻超出范围。')
    config = scenario(42, count=40)
    # A repair beyond the observation window remains scheduled in "until".
    # Extending the window would give this run extra time to complete orders.
    config['horizon_ms'] = HORIZON_MS
    sim = OutageSimulation(config, mode, when, report['rider'], report['minutes'])
    result = sim.run(check_each=True)
    return dict(report=report, incident=sim.incident, run=result, horizon=HORIZON_MS)
