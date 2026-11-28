from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import torch

from tests.test_duel_planning import event, planner, window
from ygo_kito.build_contracts import DeckParts, digest
from ygo_kito.duel_choice import AsyncDuelSearch
from ygo_kito.duel_inference import SeatInference
from ygo_kito.duel_model import DuelActorCritic, DuelModelConfig, PlayerEncoder, score_outcomes, terminal_class
from ygo_kito.duel_usage import construction_card_use, game_card_use, REASON_COST, REASON_MATERIAL
from ygo_kito.hierarchical_policy import score_requests
from ygo_kito.scenario_course import ScenarioCourse
from ygo_kito.validation import ContractError


class LiveDecisionTests(unittest.TestCase):
    def test_async_changes_require_fresh_version_entities_commitments_counts_and_menu(self):
        current = window()
        root_logits = torch.tensor([2., 1., -3.])
        with AsyncDuelSearch(planner(), "current-model") as search:
            proposal, status = search.search(current, root_logits, leaf_evaluator=lambda rows: [(0.2, 0.5, 0.3)]*len(rows))
            self.assertEqual(status, "prepared")
            self.assertIsNotNone(proposal)
            _, receipt = search.apply(proposal, current, root_logits)
            self.assertEqual(receipt["baseline_loss_draw_win"], (0.2, 0.5, 0.3))
            cards = (replace(current.observation.cards[0], ref="shifted-entity"), *current.observation.cards[1:])
            changed_action = replace(current.actions[0], card_refs=("shifted-entity",))
            moved = replace(current, observation=replace(current.observation, cards=cards),
                            actions=(changed_action, *current.actions[1:]))
            paid = window(history=(event("settled-cost", "move", 50, (1,), reason=REASON_COST),))
            variants = (replace(current, decision_id="window-2"), moved, paid,
                        replace(current, actions=tuple(reversed(current.actions))))
            for live in variants:
                with self.subTest(live=live):
                    current_direct = torch.tensor([0., 4., -2.])
                    logits, result = search.apply(proposal, live, current_direct)
                    self.assertIsNone(result)
                    self.assertEqual(live.actions[int(logits.argmax())].kind, "summon")
            search.planner.memory.selected.append(2)
            self.assertIsNone(search.apply(proposal, current, root_logits)[1])

    def test_terminal_logits_keep_all_paged_actions_and_three_clean_categories(self):
        config = DuelModelConfig(max_actions=2)
        encoder = PlayerEncoder([1, 2, 3, 9], config)
        model = DuelActorCritic(config, 4, terminal_outcomes=True)
        logits, value, probabilities = score_requests(model, encoder, [window()], terminal_outcomes=True)
        self.assertEqual((logits.shape, value.shape, probabilities.shape), ((1, 3), (1,), (1, 3)))
        self.assertAlmostEqual(float(probabilities.softmax(-1).sum().detach()), 1., places=6)
        baseline, = score_outcomes(model, encoder, [window().observation])
        torch.testing.assert_close(torch.tensor(baseline), probabilities[0].softmax(0).detach())
        self.assertEqual([terminal_class(r) for r in (-1., 0., 1.)], [0, 1, 2])

    def test_leaf_outcomes_distinguish_reached_boards_and_fold_response_probabilities(self):
        req = window()
        observed = []

        def evaluate(rows):
            observed.extend(rows)
            outcomes = []
            for view in rows:
                monsters = {c.card_id for c in view.cards if c.zone == "monster"}
                outcomes.append((.1, .05, .85) if 3 in monsters else
                                (.6, .1, .3) if monsters - {2} else (.3, .3, .4))
            return outcomes

        logits = torch.zeros(3)
        projected, receipt = planner(fixed_response_probability=.25).evaluate(req, logits, leaf_evaluator=evaluate)
        short = next(row for row in receipt["branches"] if row["action_index"] == 1)
        self.assertEqual(int(projected.argmax()), 1)
        self.assertGreater(receipt["outcome_observations"], 2)
        self.assertEqual(receipt["baseline_loss_draw_win"], (.3, .3, .4))
        self.assertAlmostEqual(short["outcome_loss_draw_win"][2], .75*.85+.25*.4)
        self.assertTrue(any(c.card_id == 3 and c.zone == "graveyard" for view in observed for c in view.cards))
        self.assertTrue(all(view.observer == req.observation.observer for view in observed))

    def test_process_matches_policy_and_value_head_and_rejects_another_seat(self):
        req = window()
        config = DuelModelConfig()
        vocab = [1, 2, 3, 9]
        encoder = PlayerEncoder(vocab, config)
        model = DuelActorCritic(config, len(vocab), terminal_outcomes=True).eval()
        logits, values, outcome_logits = score_requests(model, encoder, [req], terminal_outcomes=True)
        with SeatInference(model, encoder, 0, "cpu") as worker:
            child = worker.process
            self.assertNotEqual(child.pid, os.getpid())
            for actual, expected in zip(worker.score(req), (logits, values, outcome_logits), strict=True):
                torch.testing.assert_close(actual, expected.detach())
            outcome, = worker.outcomes((req.observation,))
            torch.testing.assert_close(torch.tensor(outcome), outcome_logits[0].softmax(0).detach())
            other = replace(req.observation, observer=1, cards=())
            other_request = replace(req, observation=other, actions=(req.actions[-1],))
            with self.assertRaisesRegex(ContractError, "bound seat"):
                worker.outcomes((other,))
            with self.assertRaisesRegex(ContractError, "bound seat"):
                worker.score(other_request)
            with torch.no_grad():
                model.terminal_outcome_head.bias[2] += 1.
            worker.rebind(model, 1)
            self.assertIs(worker.process, child)
            actual = worker.score(other_request)[2]
            expected = score_requests(model, encoder, [other_request], terminal_outcomes=True)[2]
            torch.testing.assert_close(actual, expected.detach())
            with self.assertRaisesRegex(ContractError, "bound seat"):
                worker.score(req)
        self.assertIsNotNone(child.poll())


class ActualCardUseTests(unittest.TestCase):
    def test_material_cost_repeated_use_side_inclusion_and_foreign_non_use(self):
        dragon, magician, other = 89631139, 46986414, 70095154
        owned = dict(controller=0, zone="monster", sequence=1)
        hidden = dict(controller=0, zone="hand")
        foreign = dict(controller=1, zone="monster", sequence=4)
        grave = dict(controller=0, zone="graveyard", sequence=0)
        history = (event("a", "move", 50, (dragon,), locations=[owned, grave], reason=REASON_MATERIAL),
                   event("b", "move", 50, (dragon,), locations=[owned, grave], reason=REASON_MATERIAL),
                   event("c", "move", 50, (magician,), locations=[hidden, grave], reason=REASON_COST),
                   event("d", "move", 50, (other,), locations=[foreign, owned], reason=0),
                   event("e", "move", 50, (other,), locations=[owned, grave], reason=REASON_MATERIAL))
        obs = window(history=history).observation
        original = DeckParts((dragon, other), side=(magician,))
        sided = DeckParts((dragon, magician), side=(other,))
        game1 = game_card_use(original, obs, ())
        game2 = game_card_use(sided, obs, ())
        self.assertNotIn(magician, game1["listed"])
        self.assertNotIn(str(other), game1["used"])
        self.assertEqual(game2["used"][str(magician)][0]["kind"], "cost")
        version = digest(original.to_dict())
        first = {"match_id": "bo3", "game_number": 1, "status": "completed",
                 "card_use": dict(game1, construction_sha256=version)}
        second = dict(first, game_number=2, card_use=dict(game2, construction_sha256=version))
        stats = construction_card_use([first, second, second], version)
        counts = {row["card_id"]: (row["listed_games"], row["used_games"]) for row in stats["cards"]}
        self.assertEqual(counts, {dragon: (2, 2), magician: (1, 1), other: (1, 0)})
        self.assertEqual(stats["completed_games"], 2)

    def test_repeated_confirmed_opportunities_are_required_for_low_use_feedback(self):
        version = "build-a"
        card_use = {"construction_sha256": version, "listed": [1, 2], "used": {}, "opportunities": {"1": "win-1"}}
        rows = [dict(match_id=str(i), game_number=1, status="completed", card_use=card_use) for i in range(20)]
        summary = construction_card_use(rows, version)
        low = summary["severely_low_cards"]
        self.assertEqual([row["card_id"] for row in low], [1])
        self.assertEqual(low[0]["known_opportunity_games"], 20)

    def test_existing_optimizer_feedback_attaches_observed_card_games(self):
        deck = DeckParts((89631139,))
        version = digest(deck.to_dict())
        usage = {"construction_sha256": version, "listed": [89631139], "used": {}, "opportunities": {"89631139": "window-1"}}
        receipts = [dict(match_id=str(i), game_number=1, status="completed", card_use=usage) for i in range(20)]
        invoked = []
        with TemporaryDirectory() as tmp:
            course = SimpleNamespace(root=Path(tmp), pending=None, frozen_evaluation=None, deck=deck,
                                     records=[{"receipts": receipts}], active_seconds=0., events=[], save=lambda: None,
                                     feedback=SimpleNamespace(apply_construction=lambda *args, **kwargs:
                                                              invoked.append(kwargs["roles"]) or {"status": "applied"}))
            task = object()
            result = ScenarioCourse.apply_feedback(course, "feedback-1", "artifact-1", kind="construction", task=task,
                                                   roles=("build_optimizer",))
            self.assertEqual(invoked, [("build_optimizer",)])
            self.assertEqual(result["duel_card_use"]["severely_low_cards"][0]["used_games"], 0)
            self.assertEqual(course.events[-1]["duel_card_use"]["completed_games"], 20)
