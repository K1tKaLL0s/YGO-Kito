import unittest

import torch

from tests.test_duel_planning import card, event, window
from ygo_kito.duel_cb import LiveComboBinding
from ygo_kito.duel_planning import ComboPlan, DuelPlanner, PlanningBudget
from ygo_kito.duel_usage import REASON_COST


def act(ref, description):
    return dict(action_id="activate", kind="activate", card_refs=[ref], details={"description": description})


def place(controller, zone, sequence=None):
    return {"controller": controller, "zone": zone, **({"sequence": sequence} if sequence is not None else {})}


class DuelBasicCBTests(unittest.TestCase):
    def test_negated_cost_survives_and_current_compromise_is_bound_once(self):
        source, material, product, alternate = 54693926, 89631139, 41462083, 46986414
        plan = ComboPlan("fusion-source", product, (source, material),
                         (("activate", (source,)), ("special_summon", (product,))), (7, None))
        tracker = LiveComboBinding((plan,))
        req = window(extra_cards=(card(source, "spell_trap", "now-source"), card(material, "hand", "now-paid")),
                     actions=[act("now-source", 7)])
        tracker.observe(req)
        tracker.observe(req)
        self.assertEqual(len(tracker.result()["receipts"]), 1)
        self.assertEqual(tracker.result()["receipts"][0]["bindings"][0]["refs"], ["now-source"])
        tracker.accepted(req, req.actions[0])
        history = (event("paid", "move", 50, (material,), locations=[place(0, "hand"), place(0, "graveyard", 0)],
                         reason=REASON_COST), event("begin", "activate", 70, (source,), player=0, description=7, link=1),
                   event("interruption", "chain", 76, link=1), event("end", "chain", 74))
        confirmation = window(decision="window-2", history=history,
                              actions=[dict(action_id="confirm", kind="select", card_refs=[])])
        tracker.observe(confirmation)
        tracker.accepted(confirmation, confirmation.actions[0])
        tracker.observe(confirmation)
        self.assertIsNone(tracker.result()["receipts"][-1]["compromise"])
        follow = window(decision="window-3", history=history, extra_cards=(card(alternate, "hand", "current-alternate"),),
                        actions=[dict(action_id="alternative", kind="summon", card_refs=["current-alternate"])])
        tracker.observe(follow)
        self.assertEqual(tracker.result()["receipts"][-1]["status"], "pending")
        tracker.accepted(follow, follow.actions[0])
        tracker.observe(follow)
        tracker.observe(follow)
        record = tracker.result()["receipts"][-1]
        self.assertEqual(record["status"], "blocked_compromise")
        self.assertEqual(record["paid"][0]["card_ids"], [material])
        self.assertEqual(record["compromise"]["refs"], ["current-alternate"])
        self.assertEqual(record["settled"], [])
        self.assertEqual(len(tracker.result()["paid_commitments"]), 1)

    def test_preexisting_synchro_needs_actual_summon_event_and_wrong_effect_cannot_bind(self):
        tuner, goal = 33420078, 44508094
        plan = ComboPlan("synchro", goal, (tuner,), (("activate", (tuner,)), ("special_summon", (goal,))), (11, None))
        planner = DuelPlanner(plans=(plan,), budget=PlanningBudget(seconds=1), live_cb=True)
        own = (card(tuner, "monster", "actual-tuner"), card(goal, "monster", "preexisting-target"))
        no = window(extra_cards=own, actions=[act("actual-tuner", 12)])
        planner.evaluate(no, torch.zeros(1))
        self.assertIsNone(planner.live_cb.result()["receipts"][-1]["bound_step"])
        yes = window(decision="window-2", extra_cards=own, actions=[act("actual-tuner", 11)])
        planner.evaluate(yes, torch.zeros(1))
        planner.accepted(yes, yes.actions[0])
        chain = (event("begin", "activate", 70, (tuner,), player=0, description=11, link=1),
                 event("resolved", "chain", 73, link=1), event("end", "chain", 74))
        again = window(decision="window-3", history=chain, extra_cards=own, actions=[act("actual-tuner", 12)])
        planner.evaluate(again, torch.zeros(1))
        out = planner.live_cb.result()["receipts"][-1]
        self.assertEqual([x["step"] for x in out["settled"]], [0])
        self.assertIsNone(out["bound_step"])
        self.assertEqual(out["status"], "pending")
