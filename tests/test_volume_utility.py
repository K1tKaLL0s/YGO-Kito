"""Deck-volume marginal utility curve (v11) for draw, blind mill, and blind banish."""
from copy import deepcopy
from math import log2
import unittest

from ygo_kito.construction_quality import (
    UTILITY_CURVE_DECK_VOLUME,
    UTILITY_CURVE_LOG2,
    deck_volume_utility,
    evaluate_functional_quality,
    functional_quality_config,
    utility_curve_for_semantics,
    volume_utility_defaults,
)
from ygo_kito.validation import ContractError
from tests.test_construction_functional_quality import policy, score, use


class DeckVolumeUtilityTests(unittest.TestCase):
    def test_volume_curve_fast_rising_up_to_sixty_percent_then_damped(self):
        cfg = volume_utility_defaults()
        knee = 0.60 * 40.0
        self.assertEqual(knee, 24.0)
        self.assertEqual(deck_volume_utility(0.0, cfg), 0.0)
        self.assertAlmostEqual(deck_volume_utility(1.0, cfg), 1.0)
        self.assertAlmostEqual(deck_volume_utility(12.0, cfg), 12.0)
        self.assertAlmostEqual(deck_volume_utility(knee, cfg), knee)
        # Continuous at knee and strictly increasing afterwards at 0.25 * log2 scale.
        self.assertAlmostEqual(deck_volume_utility(knee + 1.0, cfg), knee + 0.25 * log2(2.0))
        gain_before = deck_volume_utility(24.0, cfg) - deck_volume_utility(18.0, cfg)
        gain_after = deck_volume_utility(30.0, cfg) - deck_volume_utility(24.0, cfg)
        self.assertAlmostEqual(gain_before, 6.0)
        self.assertLess(gain_after, 1.0)
        self.assertGreater(gain_after, 0.0)
        self.assertGreater(deck_volume_utility(40.0, cfg), deck_volume_utility(30.0, cfg))

    def test_semantics_classification_positive_and_counterexamples(self):
        # Three classes that use the 60% Main-deck volume curve.
        for sem in (
            dict(kind="draw", owner="self", from_zones=["deck"], selection="random"),
            dict(kind="draw", owner="both", from_zones=["deck"], selection="random"),
            dict(kind="draw", owner=None, from_zones=["deck"], selection="random"),
            dict(kind="send_grave", owner="self", from_zones=["deck"], selection="random"),
            dict(kind="send_grave", owner="opponent", from_zones=["deck"], selection="random"),
            dict(kind="banish", owner="opponent", from_zones=["deck"], selection="random"),
            dict(kind="banish", owner="self", from_zones=["deck"], selection="random"),
        ):
            with self.subTest(volume=sem):
                self.assertEqual(utility_curve_for_semantics(sem), UTILITY_CURVE_DECK_VOLUME)

        # Counterexamples: must remain on standard log2(1 + x).
        for sem in (
            dict(kind="draw", owner="opponent", from_zones=["deck"], selection="random"),
            dict(kind="send_grave", owner="self", from_zones=["deck"], selection="targeted"),
            dict(kind="banish", owner="self", from_zones=["deck"], selection="targeted"),
            dict(kind="banish", owner="opponent", from_zones=["grave"], selection="targeted"),
            dict(kind="search", owner="self", from_zones=["deck"], selection="targeted"),
            dict(kind="destroy", owner="opponent", from_zones=["field"], selection="targeted"),
            dict(kind="negate_effect", owner="opponent", from_zones=[], selection="targeted"),
        ):
            with self.subTest(log2_only=sem):
                self.assertEqual(utility_curve_for_semantics(sem), UTILITY_CURVE_LOG2)

    def test_evaluate_functional_quality_routes_curves_and_excludes_opp_draw(self):
        base_cfg = policy(themes=[dict(rule_id="mill_theme", increment=0.5, predicate={"kind": "send_grave"})])
        v11_cfg = deepcopy(base_cfg)
        v11_cfg["quality"]["volume_utility"] = volume_utility_defaults()

        draw_u = use("u_draw", sources=("main:1:1",), family="fam_draw",
                     utility_curve=UTILITY_CURVE_DECK_VOLUME)
        search_u = use("u_search", sources=("main:2:1",), family="fam_search",
                       utility_curve=UTILITY_CURVE_LOG2)
        opp_draw_u = use("u_opp_draw", sources=("main:3:1",), family="fam_opp_draw",
                         contributes=False, utility_curve=UTILITY_CURVE_LOG2)

        main = [1, 2, 3] + list(range(10, 47))
        res_v10 = score([draw_u, search_u, opp_draw_u], configuration=base_cfg, main=main)
        res_v11 = score([draw_u, search_u, opp_draw_u], configuration=v11_cfg, main=main)

        self.assertAlmostEqual(res_v10["score"]["value"], log2(2.0) + log2(2.0))
        # Under v11 volume_utility: draw(x=1.0 -> 1.0) + search(log2(2.0)), while opp_draw contributes 0.
        self.assertAlmostEqual(res_v11["score"]["value"], 1.0 + log2(2.0))

    def test_60_card_deck_normalizes_to_40_reference(self):
        cfg = policy()
        cfg["quality"]["volume_utility"] = volume_utility_defaults()
        # 3 copies of 1 draw card + 3 copies of another -> total 5.6 * (40/60) in 60-card Main.
        u = use("u_draw", sources=("main:1:1", "main:1:2", "main:1:3", "main:2:1", "main:2:2", "main:2:3"),
                family="fam_draw", utility_curve=UTILITY_CURVE_DECK_VOLUME)
        main = [1, 1, 1, 2, 2, 2] + list(range(10, 64))
        self.assertEqual(len(main), 60)
        res = score([u], configuration=cfg, main=main)
        expected_x = (40.0 / 60.0) * (1.0 + 0.9 + 0.9 + 1.0 + 0.9 + 0.9)
        self.assertAlmostEqual(res["score"]["value"], expected_x)

    def test_non_contributing_use_cannot_declare_themes_and_volume_config_validation(self):
        with self.assertRaises(ContractError):
            use("bad", contributes=False, theme_eligible=("t",), theme_conditions=(("t", True),))
        bad = policy()
        bad["quality"]["volume_utility"] = {**volume_utility_defaults(), "tail_scale": 1.5}
        with self.assertRaises(ContractError):
            functional_quality_config(bad["quality"])


if __name__ == "__main__":
    unittest.main()
