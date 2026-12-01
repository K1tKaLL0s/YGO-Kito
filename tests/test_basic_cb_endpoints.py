from copy import deepcopy
from collections import Counter
from types import SimpleNamespace
import random
import time
import unittest
from unittest.mock import patch

from ygo_kito.basic_cb_endpoints import (
    KAL, KIT, MERRLI, REINO, RULK, SCHEIREN, Trial, confirmed_supply, estimate_endpoints, estimate_supply_window,
)
from ygo_kito.cb_effect_points import RESOURCE_SCORE, average_resource_score, select_verified_route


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
                    self.assertEqual(good['resource_score']['score'],.5*payoff['hits']/64)
                    evidence['core_event_audit_not_policy_input'][2]['public_card'] = 55555
                    self.assertEqual(estimate(),good)
                    grave_draw['costs'] = [dict(kind='discard')]
                    self.assertEqual(estimate()['resource_score']['score'],0.)
                    evidence['core_event_audit_not_policy_input'][2]['reason'] = 128
                    self.assertEqual(estimate()['reason'],'random_supply_unconfirmed')
                    evidence['core_event_audit_not_policy_input'][2]['reason'] = 64
                    evidence['final_observation']['deck_counts'][0] = 1
                    self.assertEqual(estimate()['reason'],'remaining_stock_unconfirmed')

    def test_a_terminal_cannot_count_possible_hand_material_as_retained(self):
        sim = Trial([], Counter((KIT, KAL, RULK)), MERRLI, random.Random(7), {})
        sim.hand[REINO] = 2
        sim.log_field({KAL}, False, False)
        self.assertEqual(sim.best_resources, (0, 2, 1))
        sim.log_field({RULK}, False, False)
        self.assertEqual(sim.best_resources, (1, 2, 1))

    def test_expected_score_uses_all_outcomes_and_changes_the_common_fork_choice(self):
        mixed = average_resource_score({(1, 0, 0): 1, (0, 0, 1): 1})
        start = dict(player=0, turn=1, requires_opening_hand=[REINO])
        def row(kind, card_id, score, minimum):
            return dict(score_method=RESOURCE_SCORE, score=score, score_minimum=minimum,
                        task=dict(goal=dict(route_goal=dict(kind=kind, card_id=card_id, starting_conditions=start))))
        fixed = row('fusion_summon', RULK, 1., 1.)
        blind = row('effect_resolution', MERRLI, mixed['score'], mixed['minimum'])
        self.assertEqual((mixed['score'], mixed['below_one_terminal']), (.625, .5))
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
