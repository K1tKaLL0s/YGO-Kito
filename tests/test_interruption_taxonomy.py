"""The resident and Side scoring paths must use one interruption taxonomy."""
import unittest

from ygo_kito.construction_layer_flow import _is_interruption_use
from ygo_kito.construction_quality import INTERRUPTION_ADVANTAGE, INTERRUPTION_HARD, INTERRUPTION_SOFT
from ygo_kito.construction_quality import interruption_class


SAMPLES = [
    ("negate_activation", "opponent", "hard"),
    ("negate_effect", None, "hard"),
    ("prevent_special_summon", "both", "hard"),
    ("negate_effect", "self", None),
    ("destroy", "opponent", "soft"),
    ("banish", "both", "soft"),
    ("change_atk", "opponent", "soft"),
    ("destroy", "self", None),
    ("draw", "self", None),
    ("search", "self", None),
]


class InterruptionTaxonomyParityTests(unittest.TestCase):
    def test_resident_and_side_paths_agree(self):
        for kind, owner, expected in SAMPLES:
            with self.subTest(kind=kind, owner=owner):
                operation = dict(kind=kind, owner=owner)
                self.assertEqual(interruption_class(kind, owner), expected)
                resident = _is_interruption_use({}, operation, dict(kind=kind, owner=owner))
                self.assertEqual(resident, expected is not None)

    def test_advantage_kinds_are_never_interruption(self):
        for kind in INTERRUPTION_ADVANTAGE:
            for owner in ("self", "opponent", "both", None):
                with self.subTest(kind=kind, owner=owner):
                    self.assertIsNone(interruption_class(kind, owner))

    def test_hard_and_soft_sets_are_disjoint(self):
        self.assertFalse(INTERRUPTION_HARD & INTERRUPTION_SOFT)
        self.assertFalse(INTERRUPTION_HARD & INTERRUPTION_ADVANTAGE)
        self.assertFalse(INTERRUPTION_SOFT & INTERRUPTION_ADVANTAGE)


if __name__ == "__main__":
    unittest.main()
