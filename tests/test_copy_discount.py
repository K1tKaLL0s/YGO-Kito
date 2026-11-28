"""Unit tests for stepped same-name copy discounting (`copy_discount`, v11p)."""
from copy import deepcopy
from dataclasses import replace
from math import log2
import unittest

from ygo_kito.construction_quality import (
    COPY_DISCOUNT_VERSION,
    UTILITY_CURVE_DECK_VOLUME,
    copy_discount_config,
    copy_discount_defaults,
    deck_volume_utility,
    evaluate_functional_quality,
    functional_quality_config,
    volume_utility_defaults,
)
from ygo_kito.validation import ContractError
from tests.test_construction_functional_quality import fixture, policy, score, use
from tests.test_construction_interruption_bonus import int_use, v5_policy


def _policy_with_copy_discount(*, v5=False, volume=False, extra_weights=None, main_weights=None):
    base = v5_policy() if v5 else policy()
    cfg = copy_discount_defaults()
    if main_weights is not None:
        cfg["main"] = list(main_weights)
    if extra_weights is not None:
        cfg["extra"] = list(extra_weights)
    base["quality"]["copy_discount"] = cfg
    if volume:
        base["quality"]["volume_utility"] = volume_utility_defaults()
    return base


def _score_any(uses, *, configuration, **options):
    layer, facts = fixture(uses, **options)
    pol = deepcopy(configuration)
    if "pass_" in pol and "pass" not in pol:
        pol["pass"] = pol.pop("pass_")
    return evaluate_functional_quality(layer, policy=pol, facts=facts)


class CopyDiscountTests(unittest.TestCase):
    def test_defaults_and_config_validation(self):
        cfg = copy_discount_defaults()
        self.assertEqual(cfg["version"], COPY_DISCOUNT_VERSION)
        self.assertEqual(cfg["main"], [1.0, 0.75, 0.50])
        self.assertEqual(cfg["extra"], [1.0, 0.45, 0.05])
        self.assertEqual(copy_discount_config(cfg), cfg)
        self.assertIsNone(copy_discount_config(None))

        q_cfg = functional_quality_config(_policy_with_copy_discount()["quality"])
        self.assertEqual(q_cfg["copy_discount"], cfg)

        bad_cases = [
            "not-a-dict",
            {"version": COPY_DISCOUNT_VERSION, "main": [1.0, 0.75, 0.50]},
            {"version": "wrong", "main": [1.0, 0.75, 0.50], "extra": [1.0, 0.45, 0.05]},
            {"version": COPY_DISCOUNT_VERSION, "main": [1.0, 0.75], "extra": [1.0, 0.45, 0.05]},
            {"version": COPY_DISCOUNT_VERSION, "main": [0.9, 0.75, 0.50], "extra": [1.0, 0.45, 0.05]},
            {"version": COPY_DISCOUNT_VERSION, "main": [1.0, 0.50, 0.75], "extra": [1.0, 0.45, 0.05]},
            {"version": COPY_DISCOUNT_VERSION, "main": [1.0, 0.75, -0.01], "extra": [1.0, 0.45, 0.05]},
            {"version": COPY_DISCOUNT_VERSION, "main": [True, 0.75, 0.50], "extra": [1.0, 0.45, 0.05]},
            {"version": COPY_DISCOUNT_VERSION, "main": [1.0, float("nan"), 0.50], "extra": [1.0, 0.45, 0.05]},
            {"version": COPY_DISCOUNT_VERSION, "main": [1.0, 0.75, 0.50], "extra": [1.0, float("inf"), 0.05]},
        ]
        for bad in bad_cases:
            with self.subTest(bad=bad):
                with self.assertRaises(ContractError):
                    copy_discount_config(bad)

    def test_legacy_omitted_matches_historical_09_08_exact_values(self):
        main = [1, 1, 1] + list(range(2, 39))
        extra = [101, 101, 101]
        legacy_cfg = v5_policy()
        uses = [
            int_use("m1", sources=("main:1:1",), family="fm"),
            int_use("m2", sources=("main:1:2",), family="fm"),
            int_use("m3", sources=("main:1:3",), family="fm"),
            replace(int_use("e1", sources=("extra:101:1",), family="fe"), valuation_mode="called"),
            replace(int_use("e2", sources=("extra:101:2",), family="fe"), valuation_mode="called"),
            replace(int_use("e3", sources=("extra:101:3",), family="fe"), valuation_mode="called"),
        ]
        layer, facts = fixture(uses, main=main, extra=extra)
        res = evaluate_functional_quality(layer, policy=legacy_cfg, facts=facts)
        e_main_legacy = 1.0 + 0.9 + 0.9
        e_extra_legacy = 1.0 + 0.8 + 0.8
        expected_base = log2(1.0 + e_main_legacy) + log2(1.0 + e_extra_legacy)
        expected_bonus = 0.5 * (log2(1.0 + e_main_legacy) + log2(1.0 + e_extra_legacy))
        self.assertAlmostEqual(res["score"]["value"], expected_base + expected_bonus, places=9)

    def test_main_40_and_45_scaling_and_extra_stepped_values(self):
        cfg = _policy_with_copy_discount()
        expected_main = {1: 1.0, 2: 1.75, 3: 2.25}
        expected_extra = {1: 1.0, 2: 1.45, 3: 1.50}
        for n in (1, 2, 3):
            main_n = [1] * n + list(range(2, 42 - n))
            u_m = [use(f"m{i}", sources=(f"main:1:{i}",), family="fm") for i in range(1, n + 1)]
            r_m = score(u_m, configuration=cfg, main=main_n)
            self.assertAlmostEqual(r_m["score"]["value"], log2(1.0 + expected_main[n]), places=9)

            u_e = [
                replace(use(f"e{i}", sources=(f"extra:101:{i}",), family="fe"), valuation_mode="called")
                for i in range(1, n + 1)
            ]
            r_e = score(u_e, configuration=cfg, main=list(range(1, 41)), extra=[101] * n)
            self.assertAlmostEqual(r_e["score"]["value"], log2(1.0 + expected_extra[n]), places=9)

        # 45-card Main scaling preserves 40/N normalization with stepped weights.
        main45 = [1, 1, 1] + list(range(2, 44))
        self.assertEqual(len(main45), 45)
        u_45 = [use(f"m{i}", sources=(f"main:1:{i}",), family="fm") for i in (1, 2, 3)]
        r_45 = score(u_45, configuration=cfg, main=main45)
        self.assertAlmostEqual(r_45["score"]["value"], log2(1.0 + (40.0 / 45.0) * 2.25), places=9)

    def test_interruption_bonus_volume_utility_side_and_permutation_invariance(self):
        # 1) Interruption bonus tier1/tier2 share stepped Main/Extra discounts.
        cfg_v5 = _policy_with_copy_discount(v5=True)
        main = [1, 1, 1] + list(range(2, 39))
        extra = [101, 101, 101]
        u_int = [
            int_use("m1", sources=("main:1:1",), family="fm"),
            int_use("m2", sources=("main:1:2",), family="fm"),
            int_use("m3", sources=("main:1:3",), family="fm", condition=False),
            replace(int_use("e1", sources=("extra:101:1",), family="fe"), valuation_mode="called"),
            replace(int_use("e2", sources=("extra:101:2",), family="fe"), valuation_mode="called"),
            replace(int_use("e3", sources=("extra:101:3",), family="fe"), valuation_mode="called"),
        ]
        layer, facts = fixture(u_int, main=main, extra=extra)
        q = evaluate_functional_quality(layer, policy=cfg_v5, facts=facts)
        bonus = q["interruption_bonus"]["resident"]
        self.assertAlmostEqual(
            bonus["tier1_total"],
            0.30 * (log2(1.0 + 2.25) + log2(1.0 + 1.50)),
            places=9,
        )
        self.assertAlmostEqual(
            bonus["tier2_total"],
            0.20 * (log2(1.0 + 1.75) + log2(1.0 + 1.50)),
            places=9,
        )

        # 2) Volume utility receives stepped Main discounted sums.
        cfg_vol = _policy_with_copy_discount(volume=True)
        u_vol = [use(f"d{i}", sources=(f"main:1:{i}",), family="draw", utility_curve=UTILITY_CURVE_DECK_VOLUME) for i in (1, 2, 3)]
        r_vol = score(u_vol, configuration=cfg_vol, main=main)
        self.assertAlmostEqual(r_vol["score"]["value"], deck_volume_utility(2.25, volume_utility_defaults()), places=9)

        # 3) Permutation invariance: disabling copy #1 or copy #3 yields identical E(2).
        u_drop_first = [use("u1", sources=("extra:101:1",), condition=False), use("u2", sources=("extra:101:2",)), use("u3", sources=("extra:101:3",))]
        u_drop_last = [use("u1", sources=("extra:101:1",)), use("u2", sources=("extra:101:2",)), use("u3", sources=("extra:101:3",), condition=False)]
        u_drop_first = [replace(x, valuation_mode="called") for x in u_drop_first]
        u_drop_last = [replace(x, valuation_mode="called") for x in u_drop_last]
        self.assertAlmostEqual(
            _score_any(u_drop_first, configuration=cfg_v5, main=list(range(2, 42)), extra=extra)["score"]["value"],
            _score_any(u_drop_last, configuration=cfg_v5, main=list(range(2, 42)), extra=extra)["score"]["value"],
            places=9,
        )

        # 4) Side combined-name increment follows E(n+m) - E(n) without resetting 1st copy.
        main2 = [1, 1] + list(range(2, 40))
        u_side = [
            use("r1", sources=("main:1:1",), family="fs"),
            use("r2", sources=("main:1:2",), family="fs"),
            use("s1", sources=("side:1:1",), scope_id="going_first", family="fs"),
            use("s2", sources=("side:1:1",), scope_id="going_second", family="fs"),
        ]
        r_side = _score_any(u_side, configuration=cfg_v5, main=main2, side=[1])
        self.assertAlmostEqual(r_side["score"]["value"], log2(1.0 + 2.25), places=9)

    def test_shared_family_prices_cache_isolates_legacy_and_copy_discount(self):
        family_prices = {}
        uses = [use(f"m{i}", sources=(f"main:1:{i}",), family="fm") for i in (1, 2, 3)]
        main = [1, 1, 1] + list(range(2, 39))
        layer, facts = fixture(uses, main=main)

        res_legacy = evaluate_functional_quality(layer, policy=v5_policy(), facts=facts, family_prices=family_prices)
        res_stepped = evaluate_functional_quality(
            layer, policy=_policy_with_copy_discount(v5=True), facts=facts, family_prices=family_prices
        )
        self.assertAlmostEqual(res_legacy["score"]["value"], log2(1.0 + 2.80), places=9)
        self.assertAlmostEqual(res_stepped["score"]["value"], log2(1.0 + 2.25), places=9)
        self.assertNotAlmostEqual(res_legacy["score"]["value"], res_stepped["score"]["value"])

    def test_extra_third_copy_worth_less_than_first_off_theme_card(self):
        # 3-family theme Extra monster (with +1.0 primary & +0.5 secondary theme channels) vs
        # 1st copy of an off-theme single-family Extra staple (base only).
        themes = [
            dict(rule_id="primary", increment=1.0, predicate={"kind": "fusion_summon"}),
            dict(rule_id="secondary", increment=0.5, predicate={"kind": "send_grave"}),
        ]
        base_pol = _policy_with_copy_discount()
        base_pol["quality"]["theme_rules"] = themes
        main = list(range(1, 41))

        def theme_copies(k, extra_staple=False):
            uses = []
            for i in range(1, k + 1):
                for fam, elig, conds in (
                    ("f_a", ("primary",), (("primary", True),)),
                    ("f_b", ("secondary",), (("secondary", True),)),
                    ("f_c", (), ()),
                ):
                    uses.append(
                        replace(
                            use(f"t_{i}_{fam}", sources=(f"extra:101:{i}",), family=fam,
                                theme_eligible=elig, theme_conditions=conds),
                            valuation_mode="called",
                        )
                    )
            extra = [101] * k
            if extra_staple:
                extra.append(202)
                uses.append(replace(use("staple", sources=("extra:202:1",), family="f_staple"), valuation_mode="called"))
            return score(uses, configuration=base_pol, main=main, extra=extra)["score"]["value"]

        score_2_plus_1staple = theme_copies(2, extra_staple=True)
        score_3_theme = theme_copies(3, extra_staple=False)
        score_1_plus_1staple = theme_copies(1, extra_staple=True)
        score_2_theme = theme_copies(2, extra_staple=False)

        # 3rd copy of theme Extra < 1st copy of off-theme Extra staple.
        self.assertGreater(score_2_plus_1staple, score_3_theme)
        # 2nd copy of core 3-effect theme Extra remains more valuable than replacing 2nd copy with staple.
        self.assertGreater(score_2_theme, score_1_plus_1staple)


if __name__ == "__main__":
    unittest.main()
