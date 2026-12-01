from copy import deepcopy
from dataclasses import replace
import unittest

from tests.test_autonomous_construction import fixture, deck_for
from ygo_kito.autonomous_construction import AutonomousConstructionKernel
from ygo_kito.build_contracts import BuildTask, digest
from ygo_kito.construction_play_constraints import play_constraint_receipt
from ygo_kito.construction_progress import construction_gate, feedback_hard_check
from ygo_kito.coordinator_model import CoordinatorTrainer
from ygo_kito.validation import ContractError


class ConstructionPlayConstraintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, cls.assets, builder, coordinator = fixture()
        cls.assets.period_id = "2022-07"
        cls.assets.rows[1]["race"] = 0x400
        cls.assets.rows[2]["race"] = 0x2000
        cls.kernel = AutonomousConstructionKernel(builder, coordinator, assets=cls.assets,
            host_available_ids=cls.assets.rows, source_binding={"kind": "synthetic_host_availability"})

    def task(self, wording, aliases=None):
        request = CoordinatorTrainer.parse_construction_request(wording, expected_period="2022-07", card_aliases=aliases)
        candidate = self.kernel.select_task(construction_request=request)
        session, _ = self.kernel._session(candidate)
        self.assertEqual(session.task.goal["play_constraints"], request["play_constraints"])
        return session.task

    def response(self, deck, code, *, hand=None, cost=None, board=None, needed=()):
        opening = list(hand or [code])
        return dict(receipt=digest([code, opening, board]), query=dict(card=code, opening=opening, seat=0, setup="response"),
            status="settled", resolved=True, deck_sha256=digest(deck.to_dict()),
            stock_prefix=dict(opening=opening, prepared_moves=[{"card": c} for c in needed]),
            payments=[] if cost is None else [dict(kind=50, player=0, from_zone=2, public_card=cost)],
            chain=dict(turn=2, opened=24), field_moves=[dict(kind="negate", reason="effect"),
                                                       dict(kind="destroy", reason="effect")],
            opening_board=[dict(card_id=c, zone="monster", disabled=False) for c in (board or [code])])

    def evidence(self, task, deck, receipts, **extras):
        return dict(task_sha256=task.sha256, deck_sha256=digest(deck.to_dict()), **extras,
                    native_rule_evidence=dict(authority="locked_period_core", receipts=receipts))

    def test_two_races_keep_target_in_solver_and_require_bound_route_at_gate(self):
        for race, card in (("Plant", 1), ("Dragon", 2)):
            with self.subTest(race=race):
                task = self.task(f"Build a {race} deck for 2207. One-card starter. "
                                 "The end board must include Sample and at least one interruption total.", {"Sample":card})
                self.assertEqual(task.goal["constraints"][-1]["predicate"]["value"], self.assets.rows[card]["race"])
                self.assertEqual(task.goal["constraints"][0]["predicate"]["value"], [card])
                deck = deck_for(task, self.assets)
                gate = construction_gate(task, deck, self.assets, None)
                self.assertEqual(gate["play_constraints"]["status"], "pending")
                self.assertFalse(feedback_hard_check(task, deck, self.assets)["passed"])
                trace = self.response(deck, card)
                q = self.evidence(task, deck, [trace])
                self.assertEqual(construction_gate(task, deck, self.assets, None, quality=q)["play_constraints"]["status"], "passed")
                # Counts and required card must hold on the same reached board.
                other = deepcopy(trace)
                other["opening_board"] = [dict(card_id=3, zone="monster", disabled=False)]
                trace["field_moves"] = []
                verdict = play_constraint_receipt(task, deck, self.assets.rows, self.evidence(task, deck, [other,trace]))
                self.assertEqual(verdict["status"], "pending")
                q["deck_sha256"] = "0" * 64
                self.assertEqual(play_constraint_receipt(task,deck,self.assets.rows,q)["status"], "pending")

    def test_dependency_needs_disjoint_evidence_and_preserves_preferences(self):
        task = self.task("Build a Plant deck for 2207. One-card starter. Must not depend on any one specific card.")
        deck = deck_for(task, self.assets)
        codes = sorted(set(deck.main))
        receipts = [self.response(deck, c, needed=[codes[2]]) for c in codes[:2]]
        verdict = lambda: play_constraint_receipt(task, deck, self.assets.rows, self.evidence(task, deck, receipts))
        self.assertEqual(verdict()["reasons"], ["independent_route_witnesses_missing"])
        receipts[1] = self.response(deck, codes[1])
        self.assertEqual(verdict()["status"], "passed")
        soft = deepcopy(task.goal)
        soft["play_constraints"]["single_card_dependency"]["strength"] = "preference"
        self.assertEqual(play_constraint_receipt(replace(task, goal=soft), deck, self.assets.rows,
            self.evidence(replace(task, goal=soft), deck, receipts[:1]))["status"], "passed")

    def test_pseudo_starter_requires_interchangeable_actual_payment(self):
        task = self.task("Build a Plant deck for 2207. Only pseudo-one-card starters.")
        deck = deck_for(task, self.assets)
        codes = sorted(set(deck.main))
        starter = codes[0]
        fillers = [c for c in codes if deck.main.count(c) > int(c == starter)]
        def verdict(probes):
            return play_constraint_receipt(task, deck, self.assets.rows, self.evidence(task, deck, probes))["status"]
        probes = [self.response(deck, starter, hand=[starter, c], cost=c) for c in fillers]
        self.assertEqual(verdict(probes), "passed")
        self.assertEqual(verdict(probes[:-1]), "pending")
        probes[0]["payments"] = []
        self.assertEqual(verdict(probes), "pending")

    def test_exact_and_additional_counts_do_not_follow_from_one_resolved_chain(self):
        base = "Build a Dragon deck for 2207. One-card starter. The end board must include Sample and "
        for condition in ("exactly one interruption total.", "at least one other interruption.",
                          "at least two interruptions total."):
            task = self.task(base+condition, {"Sample":2})
            deck = deck_for(task, self.assets)
            receipt = self.response(deck, 2)
            result = play_constraint_receipt(task, deck, self.assets.rows, self.evidence(task, deck, [receipt]))
            self.assertEqual(result["status"], "pending", condition)

    def test_plain_passive_board_has_an_exact_count_and_unknown_registration_opens_upper_bound(self):
        task = self.task("用2207构筑植物均卡组，单卡动，终场阻抗总数恰好一个。")
        deck = deck_for(task, self.assets)
        card = 1
        probe = self.response(deck, card)
        probe.update(status="opening_board_observed", resolved=False, chain=None, stock_prefix=None)
        probe["query"]["setup"] = "opening_board"
        kind = "prevent_special_summon"
        rec = dict(effect_key="e", trigger=dict(event="continuous", zone="field", opposing_player_range=1),
                   operations=[dict(kind=kind, owner="opponent", phase="continuous")])
        rules = {str(c):dict(diagnostics=[], registrations=[]) for c in deck.main}
        rules[str(card)]["registrations"].append(dict(status="function", effect="e",
            rule=dict(callbacks={}, property=0x20000)))
        quality = self.evidence(task,deck,[probe], static_rules=rules,
                                coverage_details={"main:1":dict(effects=[dict(record=rec)])})
        self.assertEqual(play_constraint_receipt(task,deck,self.assets.rows,quality)["status"], "passed")
        rules[str(card)]["registrations"].append(dict(status="unknown", rule={}))
        self.assertEqual(play_constraint_receipt(task,deck,self.assets.rows,quality)["status"], "pending")
        probe["opening_board"][0]["disabled"] = True
        self.assertEqual(play_constraint_receipt(task,deck,self.assets.rows,quality)["status"], "pending")

    def test_malformed_or_unresolved_conditions_fail_at_boundaries(self):
        with self.assertRaisesRegex(ContractError, "unresolved"):
            self.task("Build a Plant deck for 2207. The end board must include Missing.")
        task = self.task("Build a Plant deck for 2207. One-card starter.")
        raw = task.to_dict()
        raw["goal"]["play_constraints"]["opening"]["relation"] = "unspecified"
        with self.assertRaises(ContractError):
            BuildTask.from_dict(raw)
