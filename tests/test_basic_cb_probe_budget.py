"""Probe scheduling fixtures only; no native execution or model inference."""
from tests.fixtures import synthetic_cb_authorization
from contextlib import contextmanager
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ygo_kito.basic_cb_inference import infer_basic_cb
from ygo_kito.route_search import discover_goal, shared_probe_seeds


class BasicCbProbeBudgetTests(unittest.TestCase):
    def test_finite_resource_window_preserves_complete_hash_and_stops_an_expired_scan(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import time
        from ygo_kito.native_assets import ResourceDeadlineExceeded, resource_time_window, scripts_digest
        with TemporaryDirectory() as location:
            root=Path(location)
            (root/'sub').mkdir()
            for name in ('z.lua','sub/a.lua','A.lua'):
                (root/name).write_text(name)
            expected=scripts_digest(root)
            with resource_time_window(time.monotonic()+5):
                self.assertEqual(scripts_digest(root), expected)
            with resource_time_window(time.monotonic()-1):
                with self.assertRaises(ResourceDeadlineExceeded):
                    scripts_digest(root)
            self.assertEqual(scripts_digest(root), expected)

    def test_generic_common_hand_scores_distinct_goals_and_excludes_another_opening(self):
        from tests.fixtures import synthetic_cb_mainline
        from tests.test_basic_cb_scope import SymbolicObjectiveTests
        from ygo_kito.basic_cb_inference import derived_candidate
        from ygo_kito.build_contracts import digest
        task, deck, assets = SymbolicObjectiveTests().fixture()
        filtered = dict(player=0,turn=1,requires_opening_hand=[5])
        fixed = derived_candidate(task,deck,dict(kind='link_summon',card_id=101,starting_conditions=filtered))
        draw = dict(kind='effect_resolution',card_id=4,effect_objective=dict(kind='draw',effect_index=1,minimum=2))
        random = derived_candidate(task,deck,dict(draw,starting_conditions=filtered))
        other = derived_candidate(task,deck,dict(draw,starting_conditions=dict(filtered,requires_opening_hand=[4])))
        calls = []
        def verify(candidate,*args,**kwargs):
            calls.append(candidate.sha256)
            mainline = synthetic_cb_mainline([])
            if candidate == fixed:
                mainline['known_outputs'] = [dict(zone='monster',card_id=101,quantity=1)]
            native = dict(exploration=dict(nodes_expanded=1),route_evidence=dict(basic_cb_scope=mainline))
            return dict(status='constraints_and_route_verified',task_sha256=candidate.sha256,
                        deck_sha256=digest(deck.to_dict()),native_route=native)
        from ygo_kito.basic_cb_endpoints import estimate_supply_window
        from ygo_kito.cb_effect_points import average_resource_score
        def payoff(deck,goal,native,**kwargs):
            if goal['kind'] == 'link_summon':
                return estimate_supply_window(deck,goal,native,**kwargs)
            return dict(profile='fixture',status='estimated',samples=2,
                        resource_score=average_resource_score({(2,1,0,0):1,(1,0,0,0):1}))
        with patch('ygo_kito.basic_cb_inference.proposals',return_value=[fixed,random,other]), \
                patch('ygo_kito.basic_cb_endpoints.estimate_supply_window',side_effect=payoff):
            result=infer_basic_cb(task,deck,assets,verifier=verify,**synthetic_cb_authorization(task,deck))
        self.assertEqual(calls,[fixed.sha256,random.sha256])
        self.assertEqual(result['route_selection']['rule'],'common_fork_resource_score')
        self.assertEqual(result['route_selection']['selected_task_sha256'],random.sha256)
        self.assertAlmostEqual(result['routes'][0]['score'],1.475)

    def test_preparation_consumes_total_budget_without_starting_a_route(self):
        from tests.test_basic_cb_scope import SymbolicObjectiveTests
        task, deck, assets = SymbolicObjectiveTests().fixture()
        clock = [0.]
        def prepare(*args,**kwargs):
            clock[0] = 2.
            return []
        with patch('ygo_kito.basic_cb_inference.time.monotonic',side_effect=lambda:clock[0]), \
                patch('ygo_kito.basic_cb_inference.proposals',side_effect=prepare):
            result = infer_basic_cb(task,deck,assets,**synthetic_cb_authorization(task,deck),seconds=1,
                                    verifier=lambda *a,**kw:self.fail('expired verification'))
        self.assertEqual(result['stop_reason'],'inference_budget_exhausted')
        self.assertEqual(result['preparation_seconds'],2.)
        self.assertFalse(result['failure_count_eligible'])

    def test_verified_mainline_with_unpriced_random_window_remains_unknown(self):
        from tests.test_basic_cb_scope import SymbolicObjectiveTests
        from tests.fixtures import synthetic_cb_mainline
        from ygo_kito.basic_cb_inference import proposals
        from ygo_kito.build_contracts import digest
        task,deck,assets = SymbolicObjectiveTests().fixture()
        candidate = proposals(task,deck,assets)[0]
        def verified(*args,**kwargs):
            return dict(status='constraints_and_route_verified',task_sha256=candidate.sha256,deck_sha256=digest(deck.to_dict()),
                        native_route=dict(normal_completion=True,exploration=dict(nodes_expanded=1),
                                          route_evidence=dict(basic_cb_scope=synthetic_cb_mainline([]))))
        with patch('ygo_kito.basic_cb_inference.proposals',return_value=[candidate]), \
                patch('ygo_kito.basic_cb_endpoints.estimate_supply_window',return_value=dict(
                    status='unestimated',reason='remaining_stock_unconfirmed')):
            result=infer_basic_cb(task,deck,assets,verifier=verified,**synthetic_cb_authorization(task,deck))
        self.assertEqual(result['stop_reason'],'random_payoff_unestimated')
        self.assertFalse(result['failure_count_eligible'])
        self.assertTrue(result['random_endpoint_estimates'][0]['native_mainline_verified'])

    def test_shared_cursor_is_lazy_and_scope_restores_after_exit_or_failure(self):
        clock = [0.]
        task = SimpleNamespace(schema_version=3, pool=(1, 9), goal={
            'kind': 'xyz_summon', 'card_id': 9,
            'starting_conditions': {'requires_opening_hand': [1]}})
        assets = SimpleNamespace(rows={9: {'type': 0x800000}}, validate=lambda *args: None)
        deck = object()

        @contextmanager
        def fake_engine(assets, deck, seed, **kwargs):
            # One missing-hand probe outlasts this candidate's wall allowance.
            clock[0] += 2.
            yield SimpleNamespace(next_decision=lambda: None,
                                  _observation=lambda player: SimpleNamespace(cards=()))

        def probe(*, seconds=1., attempts=16):
            result = discover_goal(task, deck, assets, seconds=seconds, attempts=attempts)
            self.assertEqual(result['status'], 'not_run')
            self.assertEqual(result['exploration']['nodes_expanded'], 0)
            return [trial['seed_audit_only'] for trial in result['core_attempts']]

        with patch('ygo_kito.route_search.time.monotonic', side_effect=lambda: clock[0]), \
                patch('ygo_kito.extra_routes.goal_profile_for', return_value={}), \
                patch('ygo_kito.extra_routes.engine_for_goal', side_effect=fake_engine):
            with shared_probe_seeds():
                self.assertEqual(probe(), [7])
                self.assertEqual(probe(), [24])
            self.assertEqual(probe(seconds=10., attempts=3), [7, 24, 1724])
            with self.assertRaisesRegex(RuntimeError, 'fixture failure'):
                with shared_probe_seeds():
                    self.assertEqual(probe(), [7])
                    raise RuntimeError('fixture failure')
            self.assertEqual(probe(), [7])

    def test_infer_keeps_ten_second_slice_deadline_family_order_and_not_run(self):
        task = SimpleNamespace(sha256='construction')
        deck = SimpleNamespace(main=(1,)*40,extra=(),side=(),
                               to_dict=lambda: {'main': [1] * 40, 'extra': [], 'side': []})
        assets = SimpleNamespace(rows={},validate=lambda *args: None)
        candidates = []
        for i in range(8):
            goal = {'route_goal': {'kind': 'fusion_summon' if i < 4 else 'xyz_summon',
                                   'card_id':1 if i<4 else 2}}
            candidates.append(SimpleNamespace(sha256=str(i), goal=goal,
                                             to_dict=lambda i=i, goal=goal: {'id': i, 'goal': goal}))

        # Exercise the inference's own 20-second cap and a shorter shared budget.
        for deadline in (100., 13.):
            with self.subTest(cycle_deadline=deadline):
                clock, calls, checks = [0.], [], []

                def check(stage):
                    checks.append(stage)
                    return max(0., deadline - clock[0])

                budget = SimpleNamespace(check=check)

                def verifier(candidate, deck, assets, **limits):
                    remaining = min(20. - clock[0], deadline - clock[0])
                    self.assertEqual(limits['seconds'], min(10., remaining))
                    self.assertEqual((limits['attempts'], limits['decision_budget']), (16, 100))
                    calls.append((candidate.sha256, limits['seconds']))
                    clock[0] += 6. if limits['seconds'] >= 6. else limits['seconds'] / 2.
                    return {'status': 'not_run', 'native_route': {
                        'status': 'not_run', 'search_started': False,
                        'exploration': {'nodes_expanded': 0}}}

                with patch('ygo_kito.basic_cb_inference.proposals', return_value=candidates), \
                        patch('ygo_kito.basic_cb_inference.time.monotonic', side_effect=lambda: clock[0]):
                    result = infer_basic_cb(task, deck, assets, **synthetic_cb_authorization(task,deck), seconds=20., verifier=verifier, budget=budget)

                self.assertEqual(calls[0][1], 10.)
                self.assertEqual([ident for ident, _ in calls], ['0', '4', '1', '5', '2', '6', '3', '7'])
                self.assertLess(clock[0], min(20., deadline))
                self.assertEqual(checks.count('basic_cb_inference_start'), 1)
                self.assertEqual(checks.count('before_basic_cb_route'), len(calls))
                self.assertEqual(checks.count('after_basic_cb_route'), len(calls))
                self.assertEqual((result['status'], result['stop_reason']), ('not_run', 'no_action_expansion'))
                self.assertFalse(result['inference_completed'])
                self.assertEqual(result['routes'], [])


if __name__ == '__main__':
    unittest.main()
