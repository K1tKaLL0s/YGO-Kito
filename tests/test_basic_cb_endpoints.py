from copy import deepcopy
from collections import Counter
from types import SimpleNamespace
import random
import time
import unittest
from unittest.mock import patch

from ygo_kito.basic_cb_endpoints import (
    BEAST, KAL, KIT, MERRLI, REINO, RULK, SCHEIREN, Trial, confirmed_supply, estimate_endpoints, estimate_supply_window,
)
from ygo_kito.cb_effect_points import (
    RESOURCE_SCORE, average_resource_score, opening_hand_probability, resource_bundle, resource_points, select_verified_route,
)


def supply_receipt():
    events = [
        dict(kind=50, player=0, public_card=code, from_zone=origin, to_zone=destination, reason=64)
        for code, origin, destination in ((MERRLI, 1, 16), (REINO, 4, 1), (MERRLI, 16, 1), (MERRLI, 1, 16))
    ]
    events.extend([
        dict(kind=32, player=0),
        dict(kind=70, player=0, public_card=KIT, description=KIT * 16 + 2, link=1),
        dict(kind=70, player=0, public_card=MERRLI, description=MERRLI * 16, link=2),
    ])
    for link, count in ((2, 3), (1, 5)):
        events.append(dict(kind=72, link=link))
        events.extend(dict(kind=50, player=0, public_card=100 + i, from_zone=1, to_zone=16, reason=64)
                      for i in range(count))
        events.append(dict(kind=73, link=link))
    events.insert(0, dict(kind=90, player=0, count=1))
    return {
        'starting_condition': {'requires_opening_hand': [REINO]},
        'route_evidence': {
            'basic_cb_scope': {'known_outputs': [
                dict(zone='monster', card_id=MERRLI, quantity=1),
                dict(zone='graveyard', card_id=KIT, quantity=1),
            ]},
            'core_event_audit_not_policy_input': events,
        },
    }


class BasicCBEndpointTest(unittest.TestCase):
    def test_generic_random_supply_uses_physical_stock_and_resolved_effect_only(self):
        for starter, engine_card in ((11111,22222),(33333,44444)):
            with self.subTest(starter=starter):
                deck = SimpleNamespace(main=(starter,engine_card,engine_card,77))
                operation = dict(kind='mill', phase='resolution', reason='effect', owner='self',
                                 from_zones=['deck'], to_zone='grave', random=True, quantity=1)
                evidence = dict(basic_cb_scope=dict(
                    known_outputs=[dict(zone='graveyard',card_id=starter,quantity=1)],
                    steps=[dict(order=1,card_ids=[starter],random_outputs=[operation],operations=[operation])]),
                    basic_cb_resource_effects=[dict(order=1,effect_index=1,restrictions=[])],
                    core_event_audit_not_policy_input=[dict(kind=70,player=0,public_card=starter,link=1,description=starter*16),
                        dict(kind=72,link=1),dict(kind=50,player=0,public_card=987,from_zone=1,to_zone=16,reason=64),
                        dict(kind=73,link=1)],
                    final_observation=dict(observer=0,deck_counts=[2,40],hand_counts=[0,0]))
                grave_draw = dict(trigger=dict(event='sent_to_grave',zone='grave',reason='effect',
                                  additional_conditions='none_in_recognized_activation_clause'),
                    conditions=dict(status='recognized'), operations=[dict(kind='draw',quantity=1,owner='self',
                                    reason='effect',from_zones=['deck'])], count_limits=[])
                records = SimpleNamespace(effect_records=lambda card:[grave_draw] if card == engine_card else [])
                def estimate():
                    return estimate_supply_window(deck,dict(kind='effect_resolution',card_id=starter),
                        dict(route_evidence=evidence),deadline=time.monotonic()+10,samples=64,assets=object())
                with patch('ygo_kito.effect_mechanisms.MechanismCatalog',return_value=records):
                    good = estimate()
                    self.assertEqual((good['status'],good['samples']),('estimated',64))
                    self.assertNotIn(987,[row['card_id'] for row in good['endpoints']])
                    payoff = good['continuation_endpoints'][0]
                    self.assertTrue(0 < payoff['hits'] < 64)
                    self.assertAlmostEqual(good['resource_score']['expected_score'], .25 * payoff['hits'] / 64)
                    self.assertAlmostEqual(good['resource_score']['score'], .25 * payoff['hits'] / 64 - .25)
                    evidence['core_event_audit_not_policy_input'][2]['public_card'] = 55555
                    self.assertEqual(estimate(),good)
                    grave_draw['costs'] = [dict(kind='discard')]
                    zero_res = estimate()['resource_score']
                    self.assertEqual((zero_res['expected_score'], zero_res['score']), (0., -.25))
                    evidence['core_event_audit_not_policy_input'][2]['reason'] = 128
                    self.assertEqual(estimate()['reason'],'random_supply_unconfirmed')
                    evidence['core_event_audit_not_policy_input'][2]['reason'] = 64
                    evidence['final_observation']['deck_counts'][0] = 1
                    self.assertEqual(estimate()['reason'],'remaining_stock_unconfirmed')

    def test_a_terminal_cannot_count_possible_hand_material_as_retained(self):
        sim = Trial([], Counter((KIT, KAL, RULK)), MERRLI, random.Random(7), {})
        sim.hand[REINO] = 2
        sim.log_field({KAL}, False, False)
        self.assertEqual(sim.final_resources, (0, 0, 2, 1))
        sim.log_field({RULK}, False, False)
        self.assertEqual(sim.final_resources, (1, 0, 2, 1))

    def test_v2_diminishing_returns_risk_penalty_hand_deduction_and_opening_probability(self):
        # 1. Blind draw 2 (0.50) strictly below 1 terminal (1.0), and 2 terminals (1.60) strictly above 1 terminal (1.0).
        blind_two = average_resource_score({resource_bundle(0, 0, 2, 0): 1})
        one_term = average_resource_score({resource_bundle(1, 0, 0, 0): 1})
        two_term = average_resource_score({resource_bundle(2, 0, 0, 0): 1})
        self.assertAlmostEqual(blind_two['expected_score'], 0.50)
        self.assertAlmostEqual(blind_two['score'], 0.25)
        self.assertAlmostEqual(one_term['score'], 1.00)
        self.assertAlmostEqual(two_term['score'], 1.60)
        self.assertLess(blind_two['score'], one_term['score'])
        self.assertGreater(two_term['score'], one_term['score'])

        # 2. High-variance 45% brick line (0.55*1.50 + 0.45*0 - 0.25*0.45 = 0.7125) loses to steady 1 terminal (1.0).
        high_var = average_resource_score({resource_bundle(1, 0, 2, 0): 55, resource_bundle(0, 0, 0, 0): 45})
        self.assertAlmostEqual(high_var['below_one_terminal'], 0.45)
        self.assertLess(high_var['score'], one_term['score'])
        start = dict(player=0, turn=1, requires_opening_hand=[REINO])
        def row(kind, card_id, res, opening_prob=1.0):
            return dict(score_method=RESOURCE_SCORE, score=res['score'], expected_score=res['expected_score'],
                        risk_penalty=res['risk_penalty'], below_one_terminal=res['below_one_terminal'],
                        score_minimum=res['minimum'], opening_probability=opening_prob,
                        task=dict(goal=dict(route_goal=dict(kind=kind, card_id=card_id, starting_conditions=start))))
        self.assertEqual(select_verified_route([row('effect_resolution', MERRLI, high_var),
                                                row('fusion_summon', RULK, one_term)])[0]['task']['goal']['route_goal']['card_id'], RULK)

        # 3. Exact multivariate hypergeometric opening hand probabilities.
        deck_40 = [REINO] * 3 + [SCHEIREN] * 3 + list(range(100, 134))
        self.assertAlmostEqual(opening_hand_probability(deck_40, [REINO]), 1 - (37 * 36 * 35 * 34 * 33) / (40 * 39 * 38 * 37 * 36), places=10)
        self.assertAlmostEqual(opening_hand_probability(deck_40, [REINO]), 222111 / 658008, places=10)
        self.assertGreater(opening_hand_probability(deck_40, [REINO]), opening_hand_probability(deck_40, [REINO, SCHEIREN]))
        self.assertEqual(opening_hand_probability(deck_40, [999999]), 0.0)

        # 4. Trial deducts hand fusion material (Winda via hand Beast) and tracks final state rather than stale peak.
        from ygo_kito.basic_cb_endpoints import WINDA
        sim = Trial([], Counter((KIT, WINDA)), MERRLI, random.Random(7), {})
        sim._add_hand(BEAST, known=False)
        sim.made_fusions.add(WINDA)
        sim.log_field({WINDA}, False, False)
        self.assertEqual(sim.final_resources, (1, 0, 0, 1))
        sim._spend_hand(BEAST)
        sim.log_field(set(), False, False)
        self.assertEqual(sim.final_resources[0], 1)

    def test_expected_score_uses_all_outcomes_and_changes_the_common_fork_choice(self):
        mixed = average_resource_score({(1, 0, 0): 1, (0, 0, 1): 1})
        start = dict(player=0, turn=1, requires_opening_hand=[REINO])
        def row(kind, card_id, score, minimum, below_one=0.0):
            return dict(score_method=RESOURCE_SCORE, score=score, score_minimum=minimum,
                        below_one_terminal=below_one,
                        task=dict(goal=dict(route_goal=dict(kind=kind, card_id=card_id, starting_conditions=start))))
        fixed = row('fusion_summon', RULK, 1., 1., 0.0)
        blind = row('effect_resolution', MERRLI, mixed['score'], mixed['minimum'], mixed['below_one_terminal'])
        self.assertAlmostEqual(mixed['expected_score'], .60)
        self.assertAlmostEqual(mixed['risk_penalty'], .125)
        self.assertAlmostEqual(mixed['score'], .475)
        self.assertEqual(mixed['below_one_terminal'], .5)
        self.assertEqual(select_verified_route([blind, fixed]), (fixed, 'common_fork_resource_score'))
        blind['score'] = 1.
        self.assertIs(select_verified_route([blind, fixed])[0], fixed)
        blind['score'] = 1.1
        self.assertIs(select_verified_route([blind, fixed])[0], blind)

    def test_higher_verified_score_changes_selection_within_the_same_objective(self):
        def row(score, target=RULK, opening=(REINO,)):
            return dict(score=score, task=dict(goal=dict(route_goal=dict(kind='fusion_summon',
                card_id=target, starting_conditions=dict(player=0, turn=1, requires_opening_hand=list(opening))))))

        first, better = row(2), row(3)
        higher_but_different_goal, higher_but_extra_hand = row(5, KIT), row(9, opening=(REINO, MERRLI))
        selection, rule = select_verified_route([first, higher_but_different_goal, higher_but_extra_hand, better])
        self.assertIs(selection, better)
        self.assertEqual(rule, 'verified_effect_points_same_objective')

    def test_same_chain_and_uniform_inventory_are_required(self):
        receipt = supply_receipt()
        self.assertEqual([r['quantity'] for r in confirmed_supply(receipt)], [3, 5])
        for corrupt in ('separate', 'no_shuffle', 'actor_cost', 'additional_draw'):
            bad = deepcopy(receipt)
            events = bad['route_evidence']['core_event_audit_not_policy_input']
            if corrupt == 'separate':
                events.insert(next(i for i, e in enumerate(events) if e['kind'] == 73) + 1, dict(kind=74))
            elif corrupt == 'no_shuffle':
                events.pop(next(i for i, e in enumerate(events) if e['kind'] == 32))
            elif corrupt == 'actor_cost':
                next(e for e in events[8:] if e['kind'] == 50)['reason'] = 0x80
            else:
                events.insert(4, dict(kind=90, player=0, count=1))
            with self.subTest(corrupt=corrupt):
                self.assertIsNone(confirmed_supply(bad))

    def test_samples_depend_on_constructed_stock_not_the_probe_hits(self):
        deck = SimpleNamespace(main=(MERRLI, REINO, SCHEIREN, *range(101, 138)), extra=(KIT, RULK, 999))
        receipt = supply_receipt()
        different_probe = deepcopy(receipt)
        for event in different_probe['route_evidence']['core_event_audit_not_policy_input'][8:]:
            if event['kind'] == 50:
                event['public_card'] = SCHEIREN
        result = estimate_endpoints(deck, {}, receipt, deadline=float('inf'), samples=256)
        self.assertEqual(result, estimate_endpoints(deck, {}, different_probe, deadline=float('inf'), samples=256))
        self.assertEqual((result['deck_cards_before_mill'], result['samples']), (39, 256))
        self.assertEqual(Counter(e.get('status') for e in result['endpoints'])['uncovered'], 1)
        rulk = next(e for e in result['endpoints'] if e.get('card_id') == RULK)
        self.assertGreater(rulk['first_window']['hits'], 0)
        self.assertLess(rulk['first_window']['hits'], 256)
