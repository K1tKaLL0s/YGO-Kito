"""Normal/Tribute Summon eligibility by locked card type (Ritual etc. excluded)."""
import unittest

from ygo_kito.construction_layer_flow import is_normal_summonable


class NormalSummonableTests(unittest.TestCase):
    def test_effect_monster_is_tribute_summonable(self):
        self.assertTrue(is_normal_summonable({"type": 0x21}))  # Monster | Effect

    def test_pendulum_monster_is_tribute_summonable(self):
        self.assertTrue(is_normal_summonable({"type": 0x1000021}))

    def test_ritual_monster_is_not(self):
        self.assertFalse(is_normal_summonable({"type": 0xA1}))  # Monster | Ritual

    def test_fusion_synchro_xyz_link_are_not(self):
        for type_bits in (0x41, 0x2021, 0x800021, 0x4000021):
            with self.subTest(type_bits=type_bits):
                self.assertFalse(is_normal_summonable({"type": type_bits}))

    def test_non_monster_is_not(self):
        self.assertFalse(is_normal_summonable({"type": 0x80002}))  # Continuous Spell

    def test_record_restriction_is_honoured(self):
        self.assertFalse(is_normal_summonable({"type": 0x21}, {"cannot_normal_summon": True}))


if __name__ == "__main__":
    unittest.main()
