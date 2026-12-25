"""Offline regression tests for rider reports, reassignment and recovery."""
import subprocess
import unittest
from unittest.mock import patch

from campus import compare
from incident import HORIZON_MS, OutageSimulation, parse_report, simulate
from scenarios import scenario
from test_campus import tiny


class ReportTests(unittest.TestCase):
    def setUp(self):
        ready = patch('incident.model_ready', return_value=False)
        self.ready = ready.start()
        self.addCleanup(ready.stop)

    def test_rule_inputs_and_default_duration(self):
        for text, selected, rider, minutes, reason, default in [
            ('骑手０３ 爆胎，停二十分钟', None, 3, 20, '车辆故障', False),
            ('骑手03爆胎，半小时后恢复配送', None, 3, 30, '车辆故障', False),
            ('骑手03爆胎了，20分钟内无法配送', None, 3, 20, '车辆故障', False),
            ('骑手02电动车没电了，需要停运20分钟', None, 2, 20, '电量耗尽', False),
            ('骑手01头晕，暂停配送20分钟', None, 1, 20, '身体不适', False),
            ('骑手3，20分钟内不能配送', None, 3, 20, '其他停运', False),
            ('骑手3，30分钟内不能正常配送', None, 3, 30, '其他停运', False),
            ('骑手03没电，无法正常配送，预计十分钟后恢复正常', 3, 3, 10, '电量耗尽', False),
            ('3号爆胎，预计一百分钟后恢复', None, 3, 100, '车辆故障', False),
            ('三号爆胎，停一百零五分钟', None, 3, 105, '车辆故障', False),
            ('骑手3爆胎，停一百二十分钟', None, 3, 120, '车辆故障', False),
            ('五号骑手没电了，停两个小时', 5, 5, 120, '电量耗尽', False),
            ('头晕，无法继续配送', 8, 8, 20, '身体不适', True),
        ]:
            with self.subTest(text=text):
                report = parse_report(text, selected)
                self.assertEqual((report['rider'], report['minutes'], report['reason'],
                                  report['default_time']), (rider, minutes, reason, default))
                self.assertIn('规则', report['source'])

    def test_reject_ambiguous_or_invalid_reports(self):
        for text in ('', '爆胎', '骑手3和骑手5爆胎', '3号和5号骑手爆胎', '骑手3、5爆胎',
                     '骑手03和04爆胎，停20分钟', '3号爆胎，4号没电', '骑手3未爆胎', '骑手3并未爆胎',
                     '骑手03爆胎，停一天', '骑手3没电，停半天', '骑手3停运一百二十一分钟',
                     '骑手3没电，停一千二十分钟', '骑手3停运一刻钟', '骑手3爆胎，已恢复配送',
                     '骑手3不是没电', '骑手3没出故障', '骑手4已修好', '骑手2停运吗？',
                     '骑手0没电', '骑手09不能配送', '骑手3停运三天', '骑手3停运十到二十分钟',
                     '骑手3停运0分钟', '骑手3停运121分钟', '骑手3停运1.5小时', '骑手3今天送了五单'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_report(text)
        with self.assertRaises(ValueError):
            parse_report('骑手02车坏了', selected=3)
        with self.assertRaises(ValueError):
            parse_report('3号爆胎', selected=1)

    def test_model_labels_only_the_reason(self):
        self.ready.return_value = True
        with patch('incident.classify', return_value='身体不适') as classify:
            report = parse_report('骑手06发烧，休息45分钟')
        classify.assert_called_once()
        self.assertEqual((report['rider'], report['minutes'], report['reason']), (6, 45, '身体不适'))
        with patch('incident.classify', return_value='正常'):
            self.assertEqual(parse_report('骑手01漏气')['reason'], '车辆故障')
            with self.assertRaises(ValueError):
                parse_report('骑手01今天送了几单')

    def test_model_timeout_falls_back_to_rules(self):
        self.ready.return_value = True
        with patch('incident.classify', side_effect=subprocess.TimeoutExpired('llama-completion', 25)):
            report = parse_report('骑手07没电，停10分钟')
        self.assertEqual(report['reason'], '电量耗尽')
        self.assertIn('规则', report['source'])

    @patch('astra.extract')
    def test_astra_is_opt_in_and_validated(self, extract):
        text = '骑手03爆胎，停20分钟'
        parse_report(text)
        extract.assert_not_called()
        valid = dict(rider=3, minutes=20, reason='车辆故障')
        extract.return_value = valid
        report = parse_report(text, provider='astra')
        extract.assert_called_once_with(text, None)
        self.assertIn('Astra', report['source'])
        self.assertFalse(report['default_time'])
        for field, value in [('rider', 7), ('minutes', 30), ('minutes', None),
                             ('reason', '正常'), ('reason', '直接转给骑手05')]:
            extract.return_value = dict(valid, **{field: value})
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                parse_report(text, provider='astra')
        extract.return_value = dict(valid, minutes=None)
        report = parse_report('车胎扎了钉子', selected=3, provider='astra')
        self.assertEqual((report['rider'], report['minutes'], report['default_time']), (3, 20, True))
        extract.side_effect = ValueError('Astra 调用失败')
        with self.assertRaises(ValueError):
            parse_report(text, provider='astra')


class OutageTests(unittest.TestCase):
    def test_repair_after_window_does_not_extend_comparison(self):
        runs = compare(scenario(42, count=40), check_each=True)
        self.assertEqual(HORIZON_MS, 2040899)
        for mode, original in runs.items():
            with self.subTest(mode=mode):
                result = simulate(dict(rider=1, minutes=120), HORIZON_MS, mode)
                self.assertEqual(result['horizon'], HORIZON_MS)
                self.assertEqual(result['incident']['until'], HORIZON_MS + 120 * 60000)
                log = result['run']['events']
                self.assertTrue(all(e['t'] <= HORIZON_MS for e in log))
                self.assertFalse(any(e['type'] == 'repair' for e in log))
                self.assertEqual(result['run']['summary']['delivered'], original['summary']['delivered'])
        with self.assertRaises(ValueError):
            simulate(dict(rider=1, minutes=1), HORIZON_MS + 1, 'improved')

    def test_unchanged_original_demo(self):
        # Original 40-order demo at its original horizon, without an outage.
        runs = compare(scenario(42, count=40), check_each=True)
        fields = ('assigned', 'delivered', 'ontime', 'invalid_proposals', 'total_distance_m')
        self.assertEqual({mode: tuple(run['summary'][key] for key in fields)
                          for mode, run in runs.items()}, {
            'baseline': (14, 13, 6, 26, 15750),
            'qualified_distance': (40, 27, 12, 0, 32800),
            'improved': (26, 26, 26, 0, 13600),
        })

    def test_reassign_at_current_or_next_batch(self):
        # Order 2 is first assigned at 219 s. Faults follow events at the same instant.
        for when, dispatch in [(219000, 219000), (219100, 220000)]:
            with self.subTest(when=when):
                result = simulate(dict(rider=3, minutes=20), when, 'improved')
                info, run = result['incident'], result['run']
                log = [(e['type'], e['t'], e['rider']) for e in run['events']
                       if e.get('order') == 2 and e['type'] in ('assigned', 'requeued')]
                self.assertEqual(log, [('assigned', 219000, 3), ('requeued', when, 3),
                                       ('assigned', dispatch, 5)])
                self.assertEqual(info['released'], [2])
                decision = info['decisions'][2]
                self.assertEqual(decision['t'], dispatch)
                self.assertEqual(decision['candidates'], [(273000, 5), (273000, 7), (433000, 2)])
                self.assertEqual(decision['rejected'], {'campus_or_permit': 1, 'deadline_infeasible': 4})
                match, = [m for m in run['matches'] if m['order'] == 2]
                self.assertEqual((match['score'], match['rider']), decision['candidates'][0])
                self.assertEqual(match['predicted_delivery_ms'], dispatch + 273000)
                self.assertLessEqual(match['predicted_delivery_ms'], run['orders'][1]['deadline_ms'])

    def test_each_released_order_uses_updated_route(self):
        result = simulate(dict(rider=2, minutes=20), 450000, 'improved')
        self.assertEqual(result['incident']['released'], [11, 12])
        matches = [m for m in result['run']['matches'] if m['order'] in (11, 12)]
        self.assertEqual([(m['order'], m['rider'], m['score']) for m in matches],
                         [(11, 6, 383000), (12, 6, 13000)])
        for order in result['run']['orders'][10:12]:
            self.assertLessEqual(order['delivered_ms'], order['deadline_ms'])

    def test_fault_at_pickup_or_mid_leg_preserves_progress(self):
        for when in (3000, 53000):
            with self.subTest(when=when):
                sim = OutageSimulation(tiny(), 'improved', when, 1, 2)
                run = sim.run(check_each=True)
                self.assertEqual(sim.incident['held'], [1])
                self.assertEqual(sim.incident['released'], [])
                self.assertEqual([(e['type'], e['t']) for e in run['events']
                                  if e['type'] in ('pickup', 'repair', 'drop')],
                                 [('pickup', 3000), ('repair', when + 120000), ('drop', 223000)])
                self.assertEqual(run['summary']['late_delivered'], 1)
                self.assertEqual(run['summary']['total_distance_m'], 100)

    def test_interrupted_second_pickup_keeps_first_meal(self):
        config = tiny()
        config.update(pickup_service_ms=5000, drop_service_ms=8000)
        config['orders'].append(dict(config['orders'][0], id=2))
        config['riders'].append(dict(config['riders'][0], id=2))
        sim = OutageSimulation(config, 'improved', 9000, 1, 1)
        run = sim.run(check_each=True)
        self.assertEqual((sim.incident['held'], sim.incident['released']), ([1], [2]))
        self.assertEqual([(o['rider'], o['picked_up_ms'], o['delivered_ms']) for o in run['orders']],
                         [(1, 8000, 177000), (2, 14000, 122000)])
        self.assertFalse(any(r['outstanding'] for r in run['riders']))

    def test_no_feasible_replacement_expires_once(self):
        result = simulate(dict(rider=2, minutes=20), 500000, 'improved')
        run = result['run']
        decision = result['incident']['decisions'][11]
        self.assertEqual(decision['candidates'], [])
        self.assertGreater(decision['rejected']['deadline_infeasible'], 0)
        order = run['orders'][10]
        self.assertEqual((order['status'], order['rider']), ('expired', None))
        self.assertNotIn('assigned_ms', order)
        self.assertFalse(any(m['order'] == 11 for m in run['matches']))
        self.assertEqual([e['t'] for e in run['events'] if e['type'] == 'expired' and e['order'] == 11],
                         [order['deadline_ms']])

    def test_fault_after_deadline_does_not_reopen_order(self):
        config = tiny()
        config['pickup_service_ms'] = 10000
        config['orders'][0]['deadline_ms'] = 5000
        sim = OutageSimulation(config, 'baseline', 6000, 1, 1)
        run = sim.run(check_each=True)
        self.assertEqual(run['orders'][0]['expired_ms'], 6000)
        self.assertEqual(run['matches'], [])
        self.assertFalse(any(e['type'] in ('pickup', 'drop', 'requeued') for e in run['events']))

    def test_repair_can_recover_unclaimed_order(self):
        config = tiny()
        config['pickup_service_ms'] = 5000
        sim = OutageSimulation(config, 'qualified_distance', 4000, 1, 1)
        run = sim.run(check_each=True)
        self.assertEqual(sim.incident['decisions'][1]['t'], 64000)
        self.assertEqual(sim.incident['decisions'][1]['initial']['t'], 4000)
        self.assertEqual(sim.incident['decisions'][1]['initial']['candidates'], [])
        self.assertEqual(run['orders'][0]['picked_up_ms'], 69000)
        self.assertEqual(run['orders'][0]['delivered_ms'], 169000)

    def test_invalid_clock(self):
        for when in (-1, 1.2, True, 999999999):
            with self.subTest(when=when), self.assertRaises(ValueError):
                simulate(dict(rider=1, minutes=1), when, 'improved')


if __name__ == '__main__':
    unittest.main()
