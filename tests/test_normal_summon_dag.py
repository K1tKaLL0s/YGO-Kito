"""Normal Summon DAG entry vs Special-Summon condition (`nomi_restricted`) & TYPE_SPSUMMON."""
from collections import Counter
from types import SimpleNamespace
import unittest

from ygo_kito.build_contracts import DeckParts
from ygo_kito.construction_layer_flow import (
    _wire_native_summon_dag_and_gates,
    is_normal_summonable,
)
from ygo_kito.construction_layers import AxisModule, SkeletonSpec
from ygo_kito.construction_relations import (
    InputGroup,
    Need,
    RelationContext,
    Resource,
    UseRequirement,
    evaluate_relations,
    relation_index,
)


class NormalSummonDagTests(unittest.TestCase):
    def _solve_entries(self, main, rows, monster_rules, *, stock_present=True):
        available = SimpleNamespace(main=tuple(main), extra=())
        records = {}
        dependencies = SimpleNamespace(
            rows=rows,
            native_summon_stock={
                (tuple(main), ()): {"monster_rules": monster_rules}
            } if stock_present else {},
            native_fusion_stock={},
        )
        rel_facts, rel_pools, rel_uses = [], {}, []
        _wire_native_summon_dag_and_gates(
            available=available,
            records=records,
            extra_ids=(),
            dependencies=dependencies,
            aliases={str(c): str(c) for c in set(main)},
            rel_facts=rel_facts,
            rel_pools=rel_pools,
            rel_uses=rel_uses,
            operation_facts={},
            static_facts_meta={},
            effect_ready_facts={},
            fusion_proofs={},
            ritual_proofs={},
        )
        for code in sorted(set(main)):
            uid = f"test:field_use:{code}"
            rel_uses.append(UseRequirement(
                uid,
                InputGroup("all", (Need(f"{uid}:fe", Resource("field_entry", attributes=(f"card:{code}",)), mode="presence"),)),
                "continuous field floodgate presence",
            ))
        deck = DeckParts(main=tuple(main), extra=(), side=())
        skeleton = SkeletonSpec(deck, (AxisModule("test", "test", SkeletonSpec(deck, ()).copies(), ()),))
        ctx = RelationContext(tuple(rel_uses), tuple(rel_facts), tuple(rel_pools.values()))
        index = relation_index(None, ctx)
        solved = evaluate_relations(skeleton, ctx, index, inventory_counts=Counter(("main", c) for c in main)).data
        return rel_facts, solved

    def test_spirit_and_conditional_ns_monsters_with_nomi_restricted_get_ns_entry(self):
        # 32181268 = Spirit (type 0x221: Monster|Effect|Spirit), 15397015 = Effect Monster (0x21)
        rows = {
            32181268: {"type": 0x221, "level": 4},
            15397015: {"type": 0x21, "level": 4},
        }
        rules = {
            32181268: {"card_id": 32181268, "section": "main", "cannot_normal_summon": False,
                       "nomi_restricted": True, "level": 4},
            15397015: {"card_id": 15397015, "section": "main", "cannot_normal_summon": False,
                       "nomi_restricted": True, "level": 4},
        }
        self.assertTrue(is_normal_summonable(rows[32181268], rules[32181268]))
        self.assertTrue(is_normal_summonable(rows[15397015], rules[15397015]))
        facts, solved = self._solve_entries([32181268, 15397015], rows, rules)
        fact_ids = {f.fact_id for f in facts}
        self.assertIn("dag:ns:32181268:0", fact_ids)
        self.assertIn("dag:ns:15397015:0", fact_ids)
        self.assertEqual(solved["uses"]["test:field_use:32181268"]["status"], "supported")
        self.assertEqual(solved["uses"]["test:field_use:15397015"]["status"], "supported")

    def test_spsummon_only_and_cannot_normal_summon_are_excluded_from_ns_dag(self):
        # 102380 = TYPE_SPSUMMON (0x2000021), 1002 = explicit cannot_normal_summon
        rows = {
            102380: {"type": 0x2000021, "level": 8},
            1002: {"type": 0x21, "level": 4},
        }
        rules = {
            102380: {"card_id": 102380, "section": "main", "cannot_normal_summon": False,
                       "nomi_restricted": True, "level": 8},
            1002: {"card_id": 1002, "section": "main", "cannot_normal_summon": True,
                   "nomi_restricted": True, "level": 4},
        }
        self.assertFalse(is_normal_summonable(rows[102380], rules[102380]))
        self.assertFalse(is_normal_summonable(rows[1002], rules[1002]))
        facts, solved = self._solve_entries([102380, 1002], rows, rules)
        self.assertEqual([f.fact_id for f in facts], [])
        self.assertEqual(solved["uses"]["test:field_use:102380"]["status"], "missing")
        self.assertEqual(solved["uses"]["test:field_use:1002"]["status"], "missing")

    def test_empty_stock_or_omitted_rule_falls_back_to_type_bits(self):
        rows = {
            32181268: {"type": 0x221, "level": 4},   # Normal-summonable Spirit
            102380: {"type": 0x2000021, "level": 8},  # TYPE_SPSUMMON -> excluded
            2001: {"type": 0xA1, "level": 8},         # Ritual -> excluded
        }
        facts, solved = self._solve_entries([32181268, 102380, 2001], rows, {}, stock_present=False)
        fact_ids = {f.fact_id for f in facts}
        self.assertEqual(fact_ids, {"dag:ns:32181268:0"})
        self.assertEqual(solved["uses"]["test:field_use:32181268"]["status"], "supported")
        self.assertEqual(solved["uses"]["test:field_use:102380"]["status"], "missing")
        self.assertEqual(solved["uses"]["test:field_use:2001"]["status"], "missing")


if __name__ == "__main__":
    unittest.main()
