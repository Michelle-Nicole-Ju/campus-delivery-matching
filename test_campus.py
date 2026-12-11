import copy
import unittest

from campus import RelaySimulation, RoadGraph, Stop, compare
from scenarios import scenario


def tiny():
    return dict(nodes={'S': dict(x=0, y=0, campus='A'),
                       'D': dict(x=10, y=0, campus='A')},
                edges=[dict(a='S', b='D', metres=100, gate='g')],
                stations={'S': dict(servers=1, sort_ms=1000)},
                riders=[dict(id=1, node='S', capacity=3, speed_mps=1,
                             campuses=['A'], gates=['g'], vehicle='bike')],
                orders=[dict(id=1, station='S', destination='D', created_ms=0,
                             cook_ms=1000, external_ms=1000, deadline_ms=200000)],
                batch_ms=0, pickup_service_ms=0, drop_service_ms=0)


class CampusTests(unittest.TestCase):
    def test_full_chain_uses_road_not_straight_line(self):
        result = RelaySimulation(tiny()).run(True)
        o = result['orders'][0]
        self.assertEqual(o['station_arrival_ms'], 2000)
        self.assertEqual(o['station_ready_ms'], 3000)
        self.assertEqual(o['delivered_ms'], 103000)
        self.assertEqual(result['summary']['total_distance_m'], 100)
        self.assertEqual(result['summary']['ontime_completion_rate'], 1)

    def test_qualification_filters_before_selection(self):
        c = tiny()
        c['riders'].insert(0, dict(id=0, node='S', campuses=['B'], gates=[], speed_mps=1))
        results = compare(c, True)
        self.assertEqual(results['baseline']['summary']['invalid_proposals'], 1)
        self.assertEqual(results['improved']['matches'][0]['rider'], 1)

    def test_gate_permission_required(self):
        c = tiny()
        c['riders'][0]['gates'] = []
        result = RelaySimulation(c).run(True)
        self.assertEqual(result['orders'][0]['status'], 'expired')
        self.assertFalse(result['matches'])

    def test_expired_permit_and_vehicle_restriction(self):
        for change in ('permit', 'vehicle'):
            c = tiny()
            if change == 'permit':
                c['riders'][0]['permit_until'] = 50000
            else:
                c['edges'][0]['vehicles'] = ['walk']
            self.assertEqual(RelaySimulation(c).run(True)['summary']['delivered'], 0)

    def test_deadline_checks_delivery_not_assignment(self):
        c = tiny()
        c['orders'][0]['deadline_ms'] = 50000
        results = compare(c, True)
        self.assertEqual(results['baseline']['summary']['late_delivered'], 1)
        self.assertEqual(results['improved']['summary']['assigned'], 0)
        self.assertEqual(results['improved']['summary']['unserved'], 1)

    def test_deadline_exactly_equal_delivery_is_ontime(self):
        c = tiny()
        c['orders'][0]['deadline_ms'] = 103000
        self.assertEqual(RelaySimulation(c).run(True)['summary']['ontime'], 1)

    def test_sort_queue_serial_and_parallel(self):
        c = tiny()
        c['orders'].append(dict(c['orders'][0], id=2))
        a = RelaySimulation(c).run(True)
        self.assertEqual([o['station_ready_ms'] for o in a['orders']], [3000, 4000])
        c['stations']['S']['servers'] = 2
        b = RelaySimulation(c).run(True)
        self.assertEqual([o['station_ready_ms'] for o in b['orders']], [3000, 3000])

    def test_no_dispatch_before_handover(self):
        c = tiny()
        c['orders'][0]['cook_ms'] = 90000
        r = RelaySimulation(c).run(True)
        o = r['orders'][0]
        self.assertGreaterEqual(o['assigned_ms'], o['station_ready_ms'])
        self.assertEqual(o['delivered_ms'] - o['created_ms'], 192000)

    def test_upstream_expiry_remains_in_denominator(self):
        c = tiny()
        c['orders'][0]['cook_ms'] = 300000
        s = RelaySimulation(c).run(True)['summary']
        self.assertEqual(s['statuses'], {'expired': 1})
        self.assertEqual(s['ontime_completion_rate'], 0)
        self.assertIsNone(s['total_delivery_p95_ms'])

    def test_route_does_not_teleport_or_restart_current_leg(self):
        c = tiny()
        c['orders'][0]['deadline_ms'] = 150000
        c['orders'].append(dict(c['orders'][0], id=2, created_ms=10000, deadline_ms=400000))
        result = RelaySimulation(c).run(True)
        self.assertEqual(result['orders'][0]['delivered_ms'], 103000)
        self.assertEqual(result['orders'][1]['delivered_ms'], 303000)
        self.assertEqual(result['summary']['total_distance_m'], 300)

    def test_new_order_must_preserve_old_deadline(self):
        c = tiny()
        c['nodes']['X'] = dict(x=0, y=1, campus='A')
        c['edges'].append(dict(a='S', b='X', metres=100))
        c['orders'][0]['deadline_ms'] = 103000
        sim = RelaySimulation(c)
        r = sim.riders[1]
        o = sim.orders[1]
        o.update(status='assigned', rider=1)
        r.orders.add(1)
        r.route = [Stop('pickup', 1, 'S'), Stop('drop', 1, 'D')]
        sim.now = 3000
        new = dict(id=2, station='S', destination='X', created_ms=0,
                   cook_ms=0, external_ms=0, deadline_ms=203000, status='ready')
        sim.orders[2] = new
        plan, reason = sim.plan(r, new)
        self.assertIsNone(plan)
        self.assertEqual(reason, 'deadline_infeasible')

    def test_capacity_one_waits_for_delivery(self):
        c = tiny()
        c['riders'][0]['capacity'] = 1
        c['orders'].append(dict(c['orders'][0], id=2, deadline_ms=400000))
        r = RelaySimulation(c).run(True)
        self.assertGreaterEqual(r['orders'][1]['assigned_ms'], r['orders'][0]['delivered_ms'])

    def test_pickup_insertion_bundles_same_station_orders(self):
        c = tiny()
        c.update(pickup_service_ms=5000, drop_service_ms=8000)
        c['orders'].append(dict(c['orders'][0], id=2))
        results = compare(c, True)
        self.assertEqual(results['improved']['summary']['ontime'], 2)
        self.assertEqual(results['qualified_distance']['summary']['ontime'], 1)
        self.assertEqual(results['improved']['summary']['total_distance_m'], 100)
        self.assertEqual(results['qualified_distance']['summary']['total_distance_m'], 300)
        self.assertEqual(sorted(o['delivered_ms'] for o in results['improved']['orders']), [121000, 129000])

    def test_qualified_distance_control_does_not_select_illegal_rider(self):
        c = tiny()
        c['riders'].insert(0, dict(id=0, node='S', campuses=['B'], gates=[]))
        result = RelaySimulation(c, 'qualified_distance').run(True)
        self.assertEqual(result['matches'][0]['rider'], 1)
        self.assertEqual(result['summary']['invalid_proposals'], 0)

    def test_cancel_a_reserved_second_order_preserves_first_trip(self):
        c = tiny()
        c['orders'].append(dict(c['orders'][0], id=2, created_ms=10000, deadline_ms=400000))
        c['events'] = [dict(type='cancel', id=2, t=20000)]
        result = RelaySimulation(c).run(True)
        self.assertEqual(result['orders'][0]['delivered_ms'], 103000)
        self.assertEqual(result['orders'][1]['status'], 'cancelled')
        self.assertEqual(result['summary']['total_distance_m'], 100)
        self.assertFalse(result['riders'][0]['outstanding'])

    def test_offline_stops_new_assignments_but_finishes_carried_work(self):
        c = tiny()
        c['events'] = [dict(type='rider_online', id=1, online=False, t=4000),
                       dict(type='rider_online', id=1, online=True, t=150000)]
        c['orders'].append(dict(c['orders'][0], id=2, created_ms=10000, deadline_ms=400000))
        r = RelaySimulation(c).run(True)
        self.assertEqual(r['orders'][0]['delivered_ms'], 103000)
        self.assertGreaterEqual(r['orders'][1]['assigned_ms'], 150000)

    def test_cancel_before_creation_rejected(self):
        c = tiny()
        c['orders'][0]['created_ms'] = 1000
        c['events'] = [dict(type='cancel', id=1, t=0)]
        r = RelaySimulation(c).run(True)
        self.assertEqual(r['summary']['delivered'], 1)
        self.assertEqual(r['events'][0]['type'], 'cancel_rejected')

    def test_cancel_before_pickup_releases_capacity(self):
        c = tiny()
        c['pickup_service_ms'] = 10000
        c['events'] = [dict(type='cancel', id=1, t=5000)]
        r = RelaySimulation(c).run(True)
        self.assertEqual(r['summary']['cancelled'], 1)
        self.assertIsNone(r['summary']['completion_rate'])
        self.assertFalse(r['riders'][0]['outstanding'])

    def test_cancellation_after_pickup_requires_handover(self):
        c = tiny()
        c['events'] = [dict(type='cancel', id=1, t=5000)]
        r = RelaySimulation(c).run(True)
        self.assertEqual(r['summary']['delivered'], 1)
        self.assertTrue(any(e['type'] == 'cancel_rejected' for e in r['events']))

    def test_one_way_and_speed_limit(self):
        c = tiny()
        c['edges'][0].update(one_way=True, speed_limit_mps=.5, delay_ms=1000)
        sim = RelaySimulation(c)
        self.assertEqual(sim.graph.travel('S', 'D', sim.riders[1]), (201000, 100))
        self.assertIsNone(sim.graph.travel('D', 'S', sim.riders[1]))

    def test_batch_boundary_expiry(self):
        c = tiny()
        c['batch_ms'] = 10000
        c['orders'][0]['deadline_ms'] = 10000
        r = RelaySimulation(c).run(True)
        self.assertEqual(r['summary']['assigned'], 0)
        self.assertEqual(r['summary']['statuses'], {'expired': 1})

    def test_empty_and_invalid_inputs(self):
        c = tiny()
        c['orders'] = []
        self.assertIsNone(RelaySimulation(c).run(True)['summary']['completion_rate'])
        for key, val in [('batch_ms', -1), ('radius_m', 0), ('load_penalty_m', float('nan'))]:
            bad = tiny()
            bad[key] = val
            with self.assertRaises(ValueError):
                RelaySimulation(bad)
        bad = tiny()
        bad['orders'].append(copy.deepcopy(bad['orders'][0]))
        with self.assertRaises(ValueError):
            RelaySimulation(bad)

    def test_deterministic_replay_and_invariants_across_scenarios(self):
        for kind in ('normal', 'peak', 'cook_delay', 'arrival_burst', 'gate_restricted', 'offline'):
            for seed in (1, 2, 3):
                c = scenario(seed, kind, 15)
                original = copy.deepcopy(c)
                for mode in ('baseline', 'qualified_distance', 'improved'):
                    a = RelaySimulation(c, mode).run(True)
                    b = RelaySimulation(c, mode).run(True)
                    self.assertEqual(a, b)
                    self.assertEqual(c, original)
                    self.assertEqual(sum(a['summary']['statuses'].values()), 15)
                    if mode == 'improved':
                        self.assertEqual(a['summary']['invalid_proposals'], 0)
                        self.assertEqual(a['summary']['late_delivered'], 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
