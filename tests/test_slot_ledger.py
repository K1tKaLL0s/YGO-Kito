"""Shared per-copy contribution evidence and the lexicographic candidate order."""
import unittest

from ygo_kito.build_contracts import DeckParts
from ygo_kito.construction_fill import _lexicographic_key, _review_slots
from ygo_kito.construction_quality import FunctionalUse, credit_route_materials, slot_ledger


def _use(card_id, status, *, checks=None, card=None, operation=None, contributes=None):
    row = dict(card_id=card_id, relation={"status": status}, inventory_checks=checks or {},
               card=card if card is not None else card_id)
    if operation is not None:
        row["operation"] = operation
    if contributes is not None:
        row["contributes"] = contributes
    return row


def _facts(details, inventory, coverage=None, unpriced=(), uses=(), coverage_details=None, summon_routes=None):
    out = {"use_details": details,
           "coverage": coverage or {f"{zone}:{code}": "evaluated"
                                    for zone, cards in inventory.items() for code in cards},
           "source_aliases": {}, "unpriced_effects": list(unpriced), "inventory": inventory}
    if uses:
        out["uses"] = list(uses)
    if coverage_details is not None:
        out["coverage_details"] = coverage_details
    if summon_routes is not None:
        out["summon_routes"] = summon_routes
    return out


class SlotLedgerTests(unittest.TestCase):
    def test_copies_are_attributed_from_the_shared_use_facts(self):
        details = {
            "1:a": _use(1, "supported"),
            "2:a": _use(2, "missing"),
            "3:a": _use(3, "unknown"),
            "4:a": _use(4, "missing"),
            "5:a": _use(5, "missing"),
            "6:a": _use(6, "missing"),
            "mat:scarce": _use(1, "supported", checks={"materials": {"requirements": [
                {"matching_card_ids": [4], "minimum": 2, "confirmed_available": 1}]}}),
            "mat:abundant": _use(1, "supported", checks={"objects": {"requirements": [
                {"matching_card_ids": [5], "minimum": 2, "confirmed_available": 40}]}}),
        }
        inventory = {"main": [1, 1, 2, 2, 2, 3, 4, 5, 6], "extra": [], "side": []}
        ledger = slot_ledger(_facts(details, inventory, unpriced=[{"card_id": 6, "kind": "unparsed"}]), inventory)
        cards = ledger["cards"]
        self.assertEqual(cards["main:1"]["status"], "contributed")
        self.assertEqual(cards["main:1"]["copies"], 2)
        self.assertEqual(cards["main:2"]["status"], "proven_no_contribution")
        self.assertEqual(cards["main:2"]["copies"], 3)
        self.assertEqual(cards["main:3"]["status"], "undetermined")
        self.assertEqual(cards["main:4"]["status"], "undetermined")
        self.assertIn("scarce_support_supply", cards["main:4"]["reasons"])
        self.assertEqual(cards["main:5"]["status"], "proven_no_contribution")
        self.assertEqual(cards["main:6"]["status"], "undetermined")
        self.assertEqual(ledger["main_no_contribution"], 4)
        self.assertEqual(ledger["main_undetermined"], 3)
        self.assertEqual(ledger["main_contribution_interval"], [4, 7])

    def test_unevaluated_coverage_keeps_a_copy_undetermined(self):
        details = {"2:a": _use(2, "missing")}
        inventory = {"main": [2, 2], "extra": [], "side": []}
        coverage = {"main:2": "deferred"}
        ledger = slot_ledger(_facts(details, inventory, coverage), inventory)
        self.assertEqual(ledger["cards"]["main:2"]["status"], "undetermined")
        self.assertEqual(ledger["cards"]["main:2"]["reasons"], ["coverage_deferred"])
        self.assertEqual(ledger["main_no_contribution"], 0)

    def test_side_copies_are_judged_in_their_own_scope(self):
        details = {"6:a:side": _use(6, "supported"), "7:a:side": _use(7, "missing")}
        inventory = {"main": [1], "extra": [], "side": [6, 7]}
        ledger = slot_ledger(_facts(details, inventory), inventory)
        self.assertEqual(ledger["zones"]["side"],
                         {"copies": 2, "contributed": 1, "proven_no_contribution": 1, "undetermined": 0})
        self.assertEqual(ledger["cards"]["side:6"]["status"], "contributed")
        self.assertEqual(ledger["cards"]["side:7"]["status"], "proven_no_contribution")

    def test_duplicate_copies_of_a_supported_card_are_contributed_not_dead(self):
        details = {"1:a": _use(1, "supported")}
        inventory = {"main": [1, 1, 1], "extra": [], "side": []}
        ledger = slot_ledger(_facts(details, inventory), inventory)
        self.assertEqual(ledger["cards"]["main:1"]["status"], "contributed")
        self.assertEqual(ledger["main_no_contribution"], 0)

    def test_non_contributing_uses_never_count_as_supported_or_scarce_support(self):
        # Card 10 has only a self-harm own_destruction use (contributes=False) that references card 11;
        # Card 12 has only an opponent-draw use (contributes=False).
        # Neither may count as contributed, and card 10 may NOT grant scarce_support_supply to card 11.
        uses = [
            FunctionalUse("u10", "e10", "f10", "f10", ("main:10:1",), "main_density", ("ref",), True, contributes=False),
            FunctionalUse("u12", "e12", "f12", "f12", ("main:12:1",), "main_density", ("ref",), True, contributes=False),
        ]
        details = {
            "u10": _use(10, "supported",
                        operation={"kind": "destroy", "owner": "self", "own_destruction": True},
                        checks={"costs": {"requirements": [
                            {"category": "operations", "origin": "field",
                             "matching_card_ids": [11], "minimum": 1, "confirmed_available": 1}]}}),
            "u11": _use(11, "missing"),
            "u12": _use(12, "supported", operation={"kind": "draw", "owner": "opponent"}),
        }
        inventory = {"main": [10, 11, 12], "extra": [], "side": []}
        ledger = slot_ledger(_facts(details, inventory, uses=uses), inventory)
        self.assertEqual(ledger["cards"]["main:10"]["status"], "proven_no_contribution")
        self.assertEqual(ledger["cards"]["main:10"]["uses"]["supported"], 0)
        self.assertIn("non_contributing_uses_only", ledger["cards"]["main:10"]["reasons"])
        self.assertEqual(ledger["cards"]["main:11"]["status"], "proven_no_contribution")
        self.assertNotIn("scarce_support_supply", ledger["cards"]["main:11"]["reasons"])
        self.assertEqual(ledger["cards"]["main:12"]["status"], "proven_no_contribution")
        self.assertEqual(ledger["main_no_contribution"], 3)

    def test_evaluated_normal_monster_without_use_is_proven_dead_unless_credited_or_unknown(self):
        inventory = {"main": [101, 102, 103, 104], "extra": [], "side": []}
        cov = {"main:101": "evaluated", "main:102": "evaluated",
               "main:103": "evaluated", "main:104": "unknown"}
        cov_details = {
            "main:101": {"status": "evaluated", "effects": [], "card_type": 0x11},  # Normal Monster (no route)
            "main:102": {"status": "evaluated", "effects": [], "card_type": 0x11},  # Normal Monster (route material)
            "main:103": {"status": "evaluated", "effects": [], "card_type": 0x21},  # Effect Monster (fail-closed)
            "main:104": {"status": "unknown", "effects": [], "card_type": 0x11},    # Unknown coverage (fail-closed)
        }
        facts = _facts({}, inventory, coverage=cov, coverage_details=cov_details, summon_routes=[])
        ledger = slot_ledger(facts, inventory)
        self.assertEqual(ledger["cards"]["main:101"]["status"], "proven_no_contribution")
        self.assertEqual(ledger["cards"]["main:101"]["reasons"], ["no_effect_normal_monster"])
        self.assertEqual(ledger["cards"]["main:102"]["status"], "proven_no_contribution")
        self.assertEqual(ledger["cards"]["main:103"]["status"], "undetermined")
        self.assertEqual(ledger["cards"]["main:103"]["reasons"], ["no_observed_use"])
        self.assertEqual(ledger["cards"]["main:104"]["status"], "undetermined")
        self.assertEqual(ledger["cards"]["main:104"]["reasons"], ["coverage_unknown"])
        credited = credit_route_materials(ledger, [{"status": "present", "card_id": 900, "materials": [102]}])
        self.assertEqual(credited["cards"]["main:102"]["status"], "contributed")
        self.assertEqual(credited["cards"]["main:101"]["status"], "proven_no_contribution")

    def test_scarce_support_rejects_unreachable_extra_and_source_self_refs(self):
        # Extra 901 has 0 supported / 2 missing uses and NO summon route: an origin='field' cost
        # from card 1 must NOT rescue 901 via scarce_support_supply.
        # Extra 902 is referenced by an origin='extra' operation (e.g. send from Extra Deck): MAY be rescued.
        details = {
            "1:field_cost": _use(1, "supported", checks={"costs": {"requirements": [
                {"category": "source", "origin": "field", "matching_card_ids": [1], "minimum": 1, "confirmed_available": 1},
                {"category": "costs", "origin": "field", "origins": ["field"],
                 "matching_card_ids": [901], "minimum": 1, "confirmed_available": 1},
                {"category": "operations", "origin": "extra", "origins": ["extra"],
                 "matching_card_ids": [902], "minimum": 1, "confirmed_available": 1},
            ]}}),
            "901:a": _use(901, "missing"),
            "902:a": _use(902, "missing"),
        }
        inventory = {"main": [1], "extra": [901, 902], "side": []}
        ledger = slot_ledger(_facts(details, inventory, summon_routes=[]), inventory)
        self.assertEqual(ledger["cards"]["extra:901"]["status"], "proven_no_contribution")
        self.assertEqual(ledger["cards"]["extra:902"]["status"], "undetermined")
        self.assertIn("scarce_support_supply", ledger["cards"]["extra:902"]["reasons"])

    def test_self_only_category_loop_is_dead_while_explicit_self_and_multi_card_engines_contribute(self):
        # 201: isolated 3x category searcher matching ONLY [201] -> proven_no_contribution (self_loop_only)
        # 202: explicit self-copy card (exact_name / card_ids) matching [202] -> contributed
        # 203: category searcher matching [203, 204] -> contributed
        details = {
            "201:search": _use(201, "supported",
                               operation={"kind": "search", "owner": "self", "from_zones": ["deck"], "to_zone": "hand"},
                               checks={"costs": {"requirements": [
                                   {"category": "operations", "origin": "deck",
                                    "query": {"race_any": 65536, "type": 1},
                                    "matching_card_ids": [201], "minimum": 1, "confirmed_available": 2}]}}),
            "202:ss": _use(202, "supported",
                           operation={"kind": "special_summon", "owner": "self", "from_zones": ["deck"], "to_zone": "field"},
                           checks={"costs": {"requirements": [
                               {"category": "operations", "origin": "deck",
                                "query": {"predicate": {"field": "card_ids", "value": [202]}},
                                "matching_card_ids": [202], "minimum": 1, "confirmed_available": 2}]}}),
            "203:search": _use(203, "supported",
                               operation={"kind": "search", "owner": "self", "from_zones": ["deck"], "to_zone": "hand"},
                               checks={"costs": {"requirements": [
                                   {"category": "operations", "origin": "deck",
                                    "query": {"setcode": 0x181},
                                    "matching_card_ids": [203, 204], "minimum": 1, "confirmed_available": 4}]}}),
            "204:a": _use(204, "supported"),
        }
        inventory = {"main": [201, 201, 201, 202, 202, 203, 203, 204], "extra": [], "side": []}
        ledger = slot_ledger(_facts(details, inventory), inventory)
        self.assertEqual(ledger["cards"]["main:201"]["status"], "proven_no_contribution")
        self.assertEqual(ledger["cards"]["main:201"]["reasons"], ["self_loop_only"])
        self.assertEqual(ledger["cards"]["main:202"]["status"], "contributed")
        self.assertEqual(ledger["cards"]["main:203"]["status"], "contributed")
        self.assertEqual(ledger["main_no_contribution"], 3)

    def test_unsummonable_extra_never_credited_as_route_material_while_summonable_extra_is(self):
        from types import SimpleNamespace
        from ygo_kito.construction_layer_flow import summon_route_evidence

        # 1) Direct credit_route_materials check:
        #    - extra:901 is unsummonable (no own route) yet appears in live 903's Extra-only route -> MUST stay dead!
        #    - extra:902 has its own present route AND serves as Extra-only stepping stone for live 903 -> credited!
        #    - extra:904 has no stock route but IS in summonable_extra AND serves in live 903's Extra-only route -> credited!
        #    - extra:905 is summonable (link_summon) with all uses missing and NO downstream live Extra-only route -> MUST stay dead!
        #    - extra:906 is summonable (xyz_summon) with all uses missing and only listed in generic Main+Extra route -> MUST stay dead!
        #    - main:101 appears in live 903_main's materials -> credited!
        #    - main:102 only appears in dead terminal 905's materials -> MUST stay dead!
        inventory = {"main": [101, 102], "extra": [901, 902, 903, 904, 905, 906], "side": []}
        details = {
            "101:a": _use(101, "missing"),
            "102:a": _use(102, "missing"),
            "901:a": _use(901, "missing"),
            "902:a": _use(902, "missing"),
            "903:a": _use(903, "supported"),
            "904:a": _use(904, "missing"),
            "905:a": _use(905, "missing"),
            "906:a": _use(906, "missing"),
        }
        ledger = slot_ledger(_facts(details, inventory, summon_routes=[]), inventory)
        routes = [
            {"status": "present", "kind": "fusion_summon", "card_id": 902, "materials": [101]},
            {"status": "present", "kind": "link_summon", "card_id": 903, "materials": [901, 902, 904]},
            {"status": "present", "kind": "link_summon", "card_id": 903, "materials": [101, 906]},
            {"status": "present", "kind": "link_summon", "card_id": 905, "materials": [102]},
            {"status": "present", "kind": "xyz_summon", "card_id": 906, "materials": [101]},
        ]
        credited = credit_route_materials(ledger, routes, summonable_extra={904})
        self.assertEqual(credited["cards"]["extra:901"]["status"], "proven_no_contribution")
        self.assertEqual(credited["cards"]["extra:902"]["status"], "contributed")
        self.assertEqual(credited["cards"]["extra:903"]["status"], "contributed")
        self.assertEqual(credited["cards"]["extra:904"]["status"], "contributed")
        self.assertEqual(credited["cards"]["extra:905"]["status"], "proven_no_contribution")
        self.assertEqual(credited["cards"]["extra:906"]["status"], "proven_no_contribution")
        self.assertEqual(credited["cards"]["main:101"]["status"], "contributed")
        self.assertEqual(credited["cards"]["main:102"]["status"], "proven_no_contribution")
        self.assertEqual(credited["zones"]["extra"]["proven_no_contribution"], 3)
        self.assertEqual(credited["zones"]["main"]["proven_no_contribution"], 1)

        # 2) summon_route_evidence fixed-point reachability:
        #    - extra:901 has NO summon option of its own (unsummonable)
        #    - extra:902 is Fusion-summonable from Main 101+102 (reachable in Pass 1)
        #    - extra:905 is Fusion-summonable from Main 101 + extra:902 (reachable in Pass 2)
        #    - extra:903 (Link-2) has one invalid option using unsummonable 901 (dropped) and one valid option using 101+102 (kept)
        #    - extra:906 ONLY has an option using unsummonable 901 (dropped completely!)
        #    - extra:907 is Fusion-summonable using extra:901 directly from LOCATION_EXTRA (0x40) -> kept!
        view = SimpleNamespace(main=(101, 102), extra=(901, 902, 903, 905, 906, 907))
        identity = (view.main, view.extra)
        deps = SimpleNamespace(
            native_summon_stock={identity: {
                "link": [
                    {"card_id": 903, "materials": [{"card_id": 101, "location": 0x04}, {"card_id": 901, "location": 0x04}]},
                    {"card_id": 903, "materials": [{"card_id": 101, "location": 0x04}, {"card_id": 102, "location": 0x04}]},
                    {"card_id": 906, "materials": [{"card_id": 101, "location": 0x04}, {"card_id": 901, "location": 0x04}]},
                ],
            }},
            native_fusion_stock={identity: {
                "f1": {"options": [
                    {"target": 902, "materials": [{"card_id": 101, "location": 0x04}, {"card_id": 102, "location": 0x04}]},
                    {"target": 905, "materials": [{"card_id": 101, "location": 0x04}, {"card_id": 902, "location": 0x04}]},
                    {"target": 907, "materials": [{"card_id": 101, "location": 0x04}, {"card_id": 901, "location": 0x40}]},
                ]},
            }},
        )
        catalog = SimpleNamespace(assets=SimpleNamespace(rows={}))
        ev_routes = summon_route_evidence(view, {"resident": view}, deps, catalog)
        by_target = {r["card_id"]: r for r in ev_routes}
        self.assertIn(902, by_target)
        self.assertIn(905, by_target)
        self.assertIn(903, by_target)
        self.assertIn(907, by_target)
        self.assertNotIn(906, by_target)
        self.assertNotIn(901, by_target[903]["materials"])
        self.assertEqual(by_target[903]["materials"], [101, 102])


class LexicographicOrderTests(unittest.TestCase):
    @staticmethod
    def _evaluation(proven, value, complete=True):
        return {"total": {"complete": complete}, "slot_ledger": {"main_no_contribution": proven},
                "score": {"value": value}}

    def test_fewer_proven_dead_copies_win_before_score(self):
        better = self._evaluation(0, 50.0)
        higher = self._evaluation(2, 90.0)
        self.assertLess(_lexicographic_key(better, 1), _lexicographic_key(higher, 0))

    def test_equal_dead_count_falls_back_to_score(self):
        low = self._evaluation(1, 60.0)
        high = self._evaluation(1, 70.0)
        self.assertLess(_lexicographic_key(high, 5), _lexicographic_key(low, 0))

    def test_incomplete_evaluation_never_jumps_a_complete_one(self):
        incomplete = {"total": {"complete": False}, "slot_ledger": {"main_no_contribution": 0},
                      "score": {"value": 0.0}}
        complete = self._evaluation(3, 10.0)
        self.assertLess(_lexicographic_key(complete, 4), _lexicographic_key(incomplete, 0))


class ReviewSlotPriorityTests(unittest.TestCase):
    def test_proven_dead_main_copies_lead_the_s2_review(self):
        deck = DeckParts((1, 2, 2, 3), (7,), ())
        quality = {
            "static_rules": {"version": "fixture"},
            "side_contexts": {},
            "use_details": {"1:a": _use(1, "missing"), "2:a": _use(2, "missing")},
            "slot_ledger": {"cards": {"main:2": {"zone": "main", "card_id": 2, "copies": 2,
                                                 "status": "proven_no_contribution"},
                                      "main:1": {"zone": "main", "card_id": 1, "copies": 1,
                                                 "status": "undetermined"}}},
        }
        slots = _review_slots(deck, quality)
        self.assertEqual(slots[0]["reason"], "proven_no_contribution")
        self.assertEqual(slots[0]["card"], 2)
        self.assertEqual(slots[0]["copies"], 2)
        self.assertTrue(any(slot["card"] == 1 and slot["reason"] == "missing_support" for slot in slots))


if __name__ == "__main__":
    unittest.main()
