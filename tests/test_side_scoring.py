"""Side scoring: base for cooperation or interruption, +30% bonuses, -200% dead Side."""
import unittest

from ygo_kito.construction_quality import side_card_scores, side_scoring_defaults


def _row(code, card_type=1):
    return dict(id=code, alias=0, ot=1, type=card_type, race=1, attribute=1, level=4,
                setcode=0, atk=1000, defense=1000, name=str(code), desc="")


def _entry(operations, requirements=(), costs=(), restrictions=()):
    return dict(record=dict(operations=list(operations), costs=list(costs),
                            restrictions=list(restrictions)),
                requirements=[dict(query=query, category=category)
                              for query, category in requirements])


TYPE_ONE = {"type": 1}


class SideScoringTests(unittest.TestCase):
    def _score(self, side_codes, specs, rows=None, main=(100, 101), config=None, records=None):
        rows = rows or {code: _row(code) for code in set(side_codes) | set(main) | {200}}
        inventory = {"main": list(main), "extra": [], "side": list(side_codes)}
        return side_card_scores(side_codes, records=records or {}, specs=specs, inventory=inventory,
                                rows=rows, config=config or side_scoring_defaults())

    def test_one_workable_effect_of_two_earns_only_the_base_score(self):
        specs = {200: ([_entry([{"kind": "search"}], [(TYPE_ONE, None)]),
                        _entry([{"kind": "recover"}], [({"type": 2}, None)])], ())}
        result = self._score([200], specs)
        self.assertEqual(result["cards"][0]["score"], 1.0)
        self.assertTrue(result["cards"][0]["qualifies"])
        self.assertFalse(result["cards"][0]["all_effects_applicable"])

    def test_every_effect_workable_adds_thirty_percent(self):
        specs = {200: ([_entry([{"kind": "search"}], [(TYPE_ONE, None)]),
                        _entry([{"kind": "recover"}], [(TYPE_ONE, None)])], ())}
        result = self._score([200], specs)
        self.assertTrue(result["cards"][0]["all_effects_applicable"])
        self.assertAlmostEqual(result["cards"][0]["score"], 1.3, places=6)

    def test_interruption_without_a_self_negative_effect_adds_thirty_percent(self):
        specs = {200: ([_entry([{"kind": "negate_effect", "owner": "opponent"}])], ())}
        result = self._score([200], specs)
        self.assertTrue(result["cards"][0]["interruption"])
        self.assertFalse(result["cards"][0]["self_negative"])
        self.assertAlmostEqual(result["cards"][0]["score"], 1.6, places=6)

    def test_life_point_cost_removes_the_no_downside_bonus(self):
        specs = {200: ([_entry([{"kind": "negate_activation", "owner": "opponent"}],
                               costs=[{"resource": "lp", "quantity": 1000}])], ())}
        result = self._score([200], specs)
        self.assertTrue(result["cards"][0]["interruption"])
        self.assertTrue(result["cards"][0]["self_negative"])
        self.assertAlmostEqual(result["cards"][0]["score"], 1.3, places=6)

    def test_self_draw_is_advantage_not_interruption(self):
        specs = {200: ([_entry([{"kind": "draw", "owner": "self"}])], ())}
        result = self._score([200], specs)
        self.assertFalse(result["cards"][0]["interruption"])
        # The effect still applies, so the cooperation rule keeps the copy.
        self.assertTrue(result["cards"][0]["qualifies"])
        self.assertAlmostEqual(result["cards"][0]["score"], 1.3, places=6)

    def test_attack_reduction_is_soft_interruption(self):
        specs = {200: ([_entry([{"kind": "change_atk", "owner": "opponent"}])], ())}
        result = self._score([200], specs)
        self.assertTrue(result["cards"][0]["interruption"])
        self.assertEqual(result["cards"][0]["interruption_kind"], "soft")

    def test_hard_negation_is_classified_as_hard_interruption(self):
        specs = {200: ([_entry([{"kind": "negate_activation", "owner": "opponent"}])], ())}
        result = self._score([200], specs)
        self.assertEqual(result["cards"][0]["interruption_kind"], "hard")

    def test_opponent_destroy_counts_only_for_the_opponent_side(self):
        opponent = {200: ([_entry([{"kind": "destroy", "owner": "opponent"}])], ())}
        own = {200: ([_entry([{"kind": "destroy", "owner": "self"}])], ())}
        self.assertTrue(self._score([200], opponent)["cards"][0]["interruption"])
        self.assertFalse(self._score([200], own)["cards"][0]["interruption"])

    def test_unworkable_and_non_interrupting_side_copy_costs_two_hundred_percent(self):
        specs = {200: ([_entry([{"kind": "search"}], [({"type": 2}, None)])], ())}
        rows = {100: _row(100), 101: _row(101), 200: _row(200, card_type=2)}
        result = self._score([200], specs, rows=rows)
        self.assertFalse(result["cards"][0]["qualifies"])
        self.assertAlmostEqual(result["cards"][0]["score"], -2.0, places=6)
        self.assertEqual(result["counts"]["penalized"], 1)
        self.assertAlmostEqual(result["total"], -2.0, places=6)

    def test_unread_side_card_counts_as_base_score_not_a_penalty(self):
        result = self._score([200], specs={})
        self.assertEqual(result["cards"][0]["status"], "undetermined")
        self.assertAlmostEqual(result["cards"][0]["score"], 1.0, places=6)
        self.assertAlmostEqual(result["total"], 1.0, places=6)
        self.assertEqual(result["counts"]["penalized"], 0)

    def test_every_physical_copy_is_scored(self):
        specs = {200: ([_entry([{"kind": "negate_effect", "owner": "opponent"}])], ())}
        result = self._score([200, 200], specs)
        self.assertEqual(len(result["cards"]), 2)
        self.assertAlmostEqual(result["total"], 3.2, places=6)

    def test_extra_deck_side_monster_requires_resident_materials_and_summonability(self):
        # Fusion monster (0x61) with hard interruption requiring a Dragon (race=8192) material.
        mat = dict(query={"type": 1, "race": 8192}, minimum=1, category="material", origin="material")
        specs = {300: ([_entry([{"kind": "negate_activation", "owner": "opponent"}])], [mat])}
        rows = {
            100: _row(100, card_type=1),  # race=1 (not Dragon)
            101: _row(101, card_type=1),
            300: _row(300, card_type=0x61),  # Fusion Effect Monster in Side
            301: dict(_row(301, card_type=1), race=8192),  # Dragon placed ONLY in Side
        }
        # Missing material in Resident Main+Extra (even with Dragon in Side) -> penalized -2.0!
        inventory = {"main": [100, 101], "extra": [], "side": [300, 301]}
        res_unmet = side_card_scores([300], records={}, specs=specs, inventory=inventory,
                                     rows=rows, config=side_scoring_defaults())
        self.assertFalse(res_unmet["cards"][0]["qualifies"])
        self.assertFalse(res_unmet["cards"][0]["interruption"])
        self.assertAlmostEqual(res_unmet["cards"][0]["score"], -2.0, places=6)

        # With Dragon in Resident Main AND summonable_extra={300} -> qualifies (+1.6)
        inv_met = {"main": [100, 301], "extra": [], "side": [300]}
        res_met = side_card_scores([300], records={}, specs=specs, inventory=inv_met,
                                   rows=rows, config=side_scoring_defaults(), summonable_extra={300})
        self.assertTrue(res_met["cards"][0]["qualifies"])
        self.assertAlmostEqual(res_met["cards"][0]["score"], 1.6, places=6)

        # With materials present but native summonable_extra=set() (e.g. no Fusion Spell) -> penalized -2.0!
        res_no_route = side_card_scores([300], records={}, specs=specs, inventory=inv_met,
                                        rows=rows, config=side_scoring_defaults(), summonable_extra=set())
        self.assertFalse(res_no_route["cards"][0]["qualifies"])
        self.assertAlmostEqual(res_no_route["cards"][0]["score"], -2.0, places=6)

    def test_non_contributing_side_effects_never_qualify_or_grant_all_effects_bonus(self):
        # Pure own_destruction self-harm or opponent-only draw -> penalized -2.0
        self_harm = {200: ([_entry([{"kind": "destroy", "owner": "self", "own_destruction": True}])], ())}
        opp_draw = {200: ([_entry([{"kind": "draw", "owner": "opponent"}])], ())}
        self.assertAlmostEqual(self._score([200], self_harm)["cards"][0]["score"], -2.0, places=6)
        self.assertAlmostEqual(self._score([200], opp_draw)["cards"][0]["score"], -2.0, places=6)

        # 1 interruption + 1 non-contributing own_destruction -> qualifies for base 1.0, NO all_effects or no-downside bonus
        mixed = {200: ([
            _entry([{"kind": "negate_effect", "owner": "opponent"}]),
            _entry([{"kind": "destroy", "owner": "self", "own_destruction": True}]),
        ], ())}
        res = self._score([200], mixed)["cards"][0]
        self.assertTrue(res["qualifies"])
        self.assertFalse(res["all_effects_applicable"])
        self.assertTrue(res["self_negative"])
        self.assertAlmostEqual(res["score"], 1.0, places=6)

    def test_noop_and_linkage_empty_requirement_effects_do_not_auto_qualify_side(self):
        linkage_only = {200: ([_entry([{"kind": "linkage", "owner": "self"}])], ())}
        protect_only = {200: ([_entry([{"kind": "protect", "owner": "self"}])], ())}
        self.assertAlmostEqual(self._score([200], linkage_only)["cards"][0]["score"], -2.0, places=6)
        self.assertAlmostEqual(self._score([200], protect_only)["cards"][0]["score"], -2.0, places=6)

    def test_side_only_three_copies_cannot_self_satisfy_category_requirement(self):
        specs = {200: ([_entry([{"kind": "search", "owner": "self"}], [({"setcode": 0xaf}, "operations")])], ())}
        rows = {
            100: _row(100),
            101: _row(101),
            200: dict(_row(200), setcode=0xaf),
        }
        res = self._score([200, 200, 200], specs, rows=rows)
        self.assertEqual(res["counts"]["penalized"], 3)
        self.assertAlmostEqual(res["total"], -6.0, places=6)

    def test_inapplicable_interruption_effect_does_not_qualify_side_card(self):
        # An archetype-locked interruption whose required archetype is absent from the deck must not qualify.
        specs = {200: ([_entry([{"kind": "destroy", "owner": "opponent"}], [({"setcode": 0x9f}, "conditions")])], ())}
        rows = {100: _row(100), 101: _row(101), 200: _row(200)}
        res = self._score([200], specs, rows=rows)["cards"][0]
        self.assertFalse(res["qualifies"])
        self.assertFalse(res["interruption"])
        self.assertAlmostEqual(res["score"], -2.0, places=6)


if __name__ == "__main__":
    unittest.main()
