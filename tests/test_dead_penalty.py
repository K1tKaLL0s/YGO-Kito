"""Dead-slot penalty modes and Side weighting configuration."""
import unittest

from ygo_kito.construction_quality import (dead_penalty_config, dead_penalty_value,
                                           credit_route_materials, slot_ledger,
                                           DEAD_PENALTY_FLAT, DEAD_PENALTY_PROGRESSIVE,
                                           DEAD_PENALTY_SLOT, DEAD_PENALTY_STAGED,
                                           DEAD_PENALTY_THEN_FLAT, DEAD_PENALTY_TWO_BAND)
from ygo_kito.validation import ContractError


LEDGER = {"zones": {"main": {"proven_no_contribution": 3},
                    "extra": {"proven_no_contribution": 4},
                    "side": {"proven_no_contribution": 2}}}


class DeadPenaltyTests(unittest.TestCase):
    def test_slot_lambda_uses_zone_weights(self):
        config = {"mode": DEAD_PENALTY_SLOT, "main": 1.0, "extra": 0.5}
        self.assertAlmostEqual(dead_penalty_value(config, LEDGER), 5.0, places=6)

    def test_flat_three_hundred_charges_every_copy(self):
        config = {"mode": DEAD_PENALTY_FLAT, "per_copy": 3.0}
        self.assertAlmostEqual(dead_penalty_value(config, LEDGER), 21.0, places=6)

    def test_no_config_means_no_penalty(self):
        self.assertEqual(dead_penalty_value(None, LEDGER), 0.0)

    def test_side_dead_copies_do_not_enter_the_resident_penalty(self):
        empty_side = {"zones": {"main": {"proven_no_contribution": 0},
                                "extra": {"proven_no_contribution": 0},
                                "side": {"proven_no_contribution": 9}}}
        config = {"mode": DEAD_PENALTY_FLAT, "per_copy": 3.0}
        self.assertEqual(dead_penalty_value(config, empty_side), 0.0)

    def test_progressive_penalty_grows_with_each_dead_copy(self):
        config = {"mode": DEAD_PENALTY_PROGRESSIVE, "start": 1.0, "step": 0.5, "cap": 3.0}
        for dead, expected in ((0, 0.0), (1, 1.0), (2, 2.5), (3, 4.5), (4, 7.0), (5, 10.0), (8, 19.0)):
            ledger = {"zones": {"main": {"proven_no_contribution": dead},
                                "extra": {"proven_no_contribution": 0}}}
            with self.subTest(dead=dead):
                self.assertAlmostEqual(dead_penalty_value(config, ledger), expected, places=6)

    def test_staged_penalty_uses_the_dead_count_band(self):
        config = {"mode": DEAD_PENALTY_STAGED,
                  "stages": [{"up_to": 1, "penalty": 1.0}, {"up_to": 2, "penalty": 3.0},
                             {"up_to": 4, "penalty": 10.0}, {"up_to": 999, "penalty": 40.0}]}
        for dead, expected in ((0, 0.0), (1, 1.0), (2, 3.0), (3, 10.0), (4, 10.0), (15, 40.0)):
            ledger = {"zones": {"main": {"proven_no_contribution": dead},
                                "extra": {"proven_no_contribution": 0}}}
            with self.subTest(dead=dead):
                self.assertAlmostEqual(dead_penalty_value(config, ledger), expected, places=6)

    def test_graduated_penalty_then_flat_max(self):
        config = {"mode": DEAD_PENALTY_THEN_FLAT, "start": 1.0, "step": 0.5,
                  "max": 3.0, "threshold": 5}
        for dead, expected in ((0, 0.0), (1, 1.0), (2, 2.5), (3, 4.5), (4, 7.0),
                               (5, 10.0), (6, 13.0), (10, 25.0), (15, 40.0), (21, 58.0)):
            ledger = {"zones": {"main": {"proven_no_contribution": dead},
                                "extra": {"proven_no_contribution": 0}}}
            with self.subTest(dead=dead):
                self.assertAlmostEqual(dead_penalty_value(config, ledger), expected, places=6)

    def test_two_band_penalty_uses_a_flat_high_band(self):
        config = {"mode": DEAD_PENALTY_TWO_BAND, "start": 1.0, "step": 0.5,
                  "threshold": 5, "high": 40.0}
        for dead, expected in ((0, 0.0), (1, 1.0), (2, 2.5), (3, 4.5), (4, 7.0), (5, 10.0),
                               (6, 40.0), (10, 40.0), (21, 40.0)):
            ledger = {"zones": {"main": {"proven_no_contribution": dead},
                                "extra": {"proven_no_contribution": 0}}}
            with self.subTest(dead=dead):
                self.assertAlmostEqual(dead_penalty_value(config, ledger), expected, places=6)

    def test_invalid_modes_are_rejected(self):
        with self.assertRaises(ContractError):
            dead_penalty_config({"mode": "half", "per_copy": 1.0})
        with self.assertRaises(ContractError):
            dead_penalty_config({"mode": DEAD_PENALTY_SLOT, "main": 1.0})
        with self.assertRaises(ContractError):
            dead_penalty_config({"mode": DEAD_PENALTY_FLAT, "per_copy": -1.0})

    def test_two_band_penalty_charges_normal_self_loop_non_contributing_and_dead_extra(self):
        inventory = {"main": [1, 2, 3, 3, 3, 4], "extra": [9], "side": []}
        facts = {
            "use_details": {
                "1:ok": {"card_id": 1, "relation": {"status": "supported"}, "inventory_checks": {}},
                "3:loop": {"card_id": 3, "relation": {"status": "supported"},
                           "operation": {"kind": "search", "owner": "self"},
                           "inventory_checks": {"costs": {"requirements": [
                               {"category": "operations", "origin": "deck",
                                "query": {"race_any": 65536},
                                "matching_card_ids": [3], "minimum": 1, "confirmed_available": 2}]}}},
                "4:harm": {"card_id": 4, "relation": {"status": "supported"},
                           "operation": {"kind": "destroy", "owner": "self", "own_destruction": True},
                           "inventory_checks": {}},
                "9:dead": {"card_id": 9, "relation": {"status": "missing"}, "inventory_checks": {}},
            },
            "coverage": {f"{z}:{c}": "evaluated" for z, cs in inventory.items() for c in cs},
            "coverage_details": {"main:2": {"status": "evaluated", "effects": [], "card_type": 0x11}},
            "source_aliases": {},
            "unpriced_effects": [],
            "summon_routes": [],
        }
        ledger = credit_route_materials(slot_ledger(facts, inventory), [])
        # Dead copies: main:2 (x1 Normal) + main:3 (x3 self-loop) + main:4 (x1 non-contributing) + extra:9 (x1) = 6 dead -> high band 40.0!
        cfg = {"mode": DEAD_PENALTY_TWO_BAND, "start": 1.0, "step": 0.5, "threshold": 5, "high": 40.0}
        self.assertEqual(ledger["zones"]["main"]["proven_no_contribution"], 5)
        self.assertEqual(ledger["zones"]["extra"]["proven_no_contribution"], 1)
        self.assertAlmostEqual(dead_penalty_value(cfg, ledger), 40.0, places=6)


if __name__ == "__main__":
    unittest.main()
