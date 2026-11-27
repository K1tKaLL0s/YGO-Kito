"""Integration tests for AxisCognitionRecognitionProvider & assist hooks inside ygo-construction."""
from dataclasses import asdict
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from ygo_kito.build_contracts import BuildTask, DeckParts
from ygo_kito.construction_candidates import ZONES
from ygo_kito.construction_recognition import (
    AxisCognitionRecognitionProvider,
    collect_recognition,
    recognized_mechanism_cards,
)
from ygo_kito.construction_retrieval import candidate_ids
from ygo_kito.contracts import Versions
from tests.test_construction_layer_flow import flow_fixture as layer_fixture, session_for


RELEASE_DIR = Path("/mnt/n/YGO-Kito/.cache/axis-cognition-releases/m1-plan-c-v1.3.2")
CARDS_CDB = Path("/mnt/n/YGO-Kito/.cache/optimization-order-03-reference-reuse/v87/period/cards.cdb")
LFLIST_CONF = Path("/mnt/n/YGO-Kito/.cache/optimization-order-03-reference-reuse/v87/period/lflist.conf")
EFFECT_BLOCKS_DB = Path("/mnt/n/YGO-Kito/_local_cpu_20261027/assets/effect-blocks/effect-blocks-v1.sqlite3")
INTAKE_JSON = Path(__file__).resolve().parents[1] / "configs/user-deck-intake-received-v1.json"


class AxisCognitionConstructionIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rel = RELEASE_DIR if RELEASE_DIR.exists() else Path(r"N:\YGO-Kito\.cache\axis-cognition-releases\m1-plan-c-v1.3.2")
        cdb = CARDS_CDB if CARDS_CDB.exists() else Path(r"N:\YGO-Kito\.cache\optimization-order-03-reference-reuse\v87\period\cards.cdb")
        lf = LFLIST_CONF if LFLIST_CONF.exists() else Path(r"N:\YGO-Kito\.cache\optimization-order-03-reference-reuse\v87\period\lflist.conf")
        eb = EFFECT_BLOCKS_DB if EFFECT_BLOCKS_DB.exists() else Path(r"N:\YGO-Kito\_local_cpu_20261027\assets\effect-blocks\effect-blocks-v1.sqlite3")
        cls.provider = AxisCognitionRecognitionProvider.from_release_dir(
            rel,
            cards_cdb=cdb,
            effect_blocks_db=eb,
            lflist_path=lf,
            device="cpu",
            banlist_section="2022.7",
        )
        cls.intake = json.loads(INTAKE_JSON.read_text("utf-8"))
        main01 = cls.intake["slots"][0]["deck"]["content"]
        cls.tear_deck = DeckParts(
            main=tuple(main01["main"]),
            extra=tuple(main01["extra"]),
            side=tuple(main01["side"]),
        )
        pool_ids = sorted(set(main01["main"] + main01["extra"] + main01["side"]) | {
            572850, 73956664, 37961969, 77103950, 62320425, 25926710, 92731385, 84330567,
            14558128, 23434538, 17266660, 1845204, 38342335, 90448279, 54757758,
        })
        store = cls.provider.runtime.store
        rows = {}
        for cid in pool_ids:
            f = store.get(cid)
            if f is not None:
                sc_val = 0
                for i, sc in enumerate(f.setcodes[:4]):
                    sc_val |= (int(sc) & 0xFFFF) << (16 * i)
                rows[cid] = {
                    "id": cid,
                    "alias": f.alias,
                    "ot": f.ot,
                    "type": f.card_type,
                    "setcode": sc_val,
                    "race": f.race,
                    "attribute": f.attribute,
                    "level": f.level,
                    "atk": f.atk,
                    "def": f.defense,
                    "name": f.name,
                    "desc": f.desc,
                }
        limits = store.get_banlist_limits("2022.7")
        cls.real_assets = SimpleNamespace(
            rows=rows,
            limits=limits,
            check_task=lambda t: None,
        )
        cls.real_task = BuildTask.from_dict({
            "schema_version": 4,
            "task_id": "formal-test-2207-tear",
            "source": "user_provided",
            "goal": {
                "kind": "deck_constraints",
                "constraints": [
                    {"id": "tear", "zones": ["main", "extra"], "predicate": {"field": "setcode", "value": 385}, "minimum": 1, "maximum": 75},
                ],
                "preferences": [],
            },
            "pool": sorted(rows.keys()),
            "sizes": {"main": 40, "extra": 15, "side": 15},
            "requirements": [],
            "annotations": [],
            "environment": {
                "environment_id": "period-runtime-2022-07",
                "authority": "custom",
                "release_cutoff": "2022-09-30",
                "versions": asdict(Versions("core", "b83db1c", "catalog", "ocg", "formal_tier5", "2022.7")),
            },
            "candidate_budget": 5,
        })

    def test_collect_recognition_and_protected_axis_cards(self):
        records = collect_recognition(self.provider, "assist", self.real_task, [self.tear_deck], self.real_assets)
        self.assertEqual(len(records), 1)
        rec = next(iter(records.values()))
        self.assertEqual(rec["status"], "recorded")
        self.assertIn("mechanism", rec["facts"]["capabilities"])
        self.assertGreaterEqual(rec["report"]["derived_summary"]["emitted_axes_count"], 1)

        protected = recognized_mechanism_cards(rec, self.real_task, self.tear_deck)
        self.assertGreaterEqual(len(protected), 3)
        # Tearlaments cards (e.g. Merrli/Havnis/Scheiren/Kitkallos) should be protected
        self.assertTrue(bool(protected & {73956664, 37961969, 572850, 92731385}))

    def test_retrieval_boosts_and_bounded_mechanism_groups(self):
        partial_base = DeckParts(
            main=(572850, 73956664),
            extra=(92731385,),
            side=(),
        )
        boosts = self.provider.retrieval_boosts(self.real_task, partial_base, self.real_assets)
        self.assertEqual(set(boosts.keys()), set(self.real_task.pool))
        # Archetype member 37961969 (Havnis) and generic staple 23434538 (Maxx "C") receive positive boosts
        self.assertGreater(boosts[37961969], 1.0)
        self.assertGreater(boosts[23434538], 0.5)

        groups = self.provider.propose_mechanism_groups(self.real_task, partial_base, self.real_assets, self.real_task.pool)
        self.assertLessEqual(len(groups), 4)
        self.assertGreaterEqual(len(groups), 1)
        pool_set = set(self.real_task.pool)
        for g in groups:
            self.assertEqual(set(g.keys()), {"group_id", "zones", "source"})
            self.assertEqual(set(g["zones"].keys()), set(ZONES))
            total = sum(sum(g["zones"][z].values()) for z in ZONES)
            self.assertGreaterEqual(total, 2)
            self.assertLessEqual(total, 6)
            for z in ZONES:
                for cid, cnt in g["zones"][z].items():
                    self.assertIn(cid, pool_set)
                    self.assertGreaterEqual(cnt, 1)
                    self.assertLessEqual(cnt, 3)

    def test_candidate_ids_applies_recognition_boosts_on_fixture(self):
        task, assets, graph, _, _, _ = layer_fixture()
        session = session_for(task, graph)
        ids_plain, _ = candidate_ids(task, assets, session.logic, limit=20)
        # Pick a card absent from ids_plain and boost it so recognition_boosts surfaces it
        boosted_card = next(c for c in reversed(task.pool) if c not in ids_plain)
        ids_boosted, rec_meta = candidate_ids(
            task,
            assets,
            session.logic,
            limit=20,
            recognition_boosts={boosted_card: 1.9},
        )
        self.assertTrue(rec_meta["task_pool_unchanged"])
        self.assertTrue(set(ids_plain) <= set(task.pool))
        self.assertNotIn(boosted_card, ids_plain)
        self.assertIn(boosted_card, ids_boosted)

    def test_host_construction_quality_scoring_profiles(self):
        from ygo_kito.construction_progress import host_construction_quality
        from ygo_kito.construction_quality import copy_discount_defaults
        from ygo_kito.validation import ContractError

        legacy_policy, _ = host_construction_quality(self.real_task)
        self.assertEqual(legacy_policy["source"], "host:2026-11-08-construction-formal-plan")
        self.assertNotIn("dead_penalty", legacy_policy["quality"])
        self.assertNotIn("volume_utility", legacy_policy["quality"])
        self.assertNotIn("copy_discount", legacy_policy["quality"])

        legacy_explicit, _ = host_construction_quality(self.real_task, scoring_profile="legacy")
        self.assertEqual(legacy_explicit, legacy_policy)

        v11p_policy, _ = host_construction_quality(self.real_task, scoring_profile="v11p")
        self.assertEqual(v11p_policy["source"], "host:2026-11-25-construction-v11p")
        self.assertEqual(v11p_policy["quality"]["side_weight"], 0.75)
        self.assertEqual(v11p_policy["quality"]["dead_penalty"]["mode"], "two_band")
        self.assertEqual(v11p_policy["quality"]["dead_penalty"]["threshold"], 5)
        self.assertEqual(v11p_policy["quality"]["dead_penalty"]["high"], 40.0)
        self.assertIn("side_scoring", v11p_policy["quality"])
        self.assertIn("volume_utility", v11p_policy["quality"])
        self.assertEqual(v11p_policy["quality"]["copy_discount"], copy_discount_defaults())

        with self.assertRaises(ContractError):
            host_construction_quality(self.real_task, scoring_profile="unknown_profile")

    def test_dual_pool_screen_supplement_and_retrieval_handoff(self):
        from ygo_kito.construction_logic import ConstructionLogic, LogicMetadata, LogicNode, LogicTag, ThemeScope
        from ygo_kito.construction_recognition import build_construction_pool
        from ygo_kito.construction_retrieval import candidate_ids

        logic = ConstructionLogic(
            logic_id="tear_v14_handoff",
            nodes=(
                LogicNode(
                    node_id="n_fusion",
                    tags=(LogicTag("effect", "融合召唤"), LogicTag("effect", "卡组送墓")),
                    metadata=(LogicMetadata(source="test_axis_cognition_construction_integration"),),
                ),
            ),
            connectors=(),
            entry_nodes=("n_fusion",),
            goal_nodes=("n_fusion",),
        )
        scopes = (ThemeScope("setcode:181", "setcode", 0x181, "test"),)
        cpool = build_construction_pool(self.real_task, logic, scopes=scopes)
        self.assertEqual(cpool["schema_version"], "construction-pool-v1")
        pool_text = str(cpool)
        for forbidden_cid in ("572850", "73956664", "37961969", "92731385"):
            self.assertNotIn(forbidden_cid, pool_text)

        base = DeckParts(main=(572850, 73956664), extra=(92731385,), side=())
        screened = self.provider.screen_candidates(
            self.real_task,
            logic,
            base,
            self.real_assets,
            scopes=scopes,
            limit=128,
        )
        self.assertEqual(screened["kind"], "candidate_card_pool")
        self.assertLessEqual(screened["screened_count"], 128)
        self.assertIn(37961969, screened["candidate_ids"])

        dead_candidate = next(cid for cid in screened["candidate_ids"] if cid not in (572850, 73956664, 92731385, 37961969))
        gaps = [
            {"kind": "dead_slot", "card_id": dead_candidate, "zone": "main"},
            {"kind": "unfilled_function", "function": "妨碍"},
        ]
        supplemented = self.provider.supplement_candidates(
            self.real_task,
            logic,
            base,
            self.real_assets,
            screened,
            gaps,
            scopes=scopes,
            limit=32,
        )
        merged = supplemented["merged_candidate_pool"]
        self.assertIn(dead_candidate, supplemented["excluded_dead_cards"])
        self.assertNotIn(dead_candidate, merged["candidate_ids"])
        self.assertGreaterEqual(self.provider.stats["screen_calls"], 1)
        self.assertGreaterEqual(self.provider.stats["supplement_calls"], 1)

        # Verify candidate_ids consumes a CandidateCardPool cleanly on full CourseAssets fixture
        task, assets, graph, _, _, _ = layer_fixture()
        session = session_for(task, graph)
        ids_plain, _ = candidate_ids(task, assets, session.logic, limit=20)
        boosted_card = next(c for c in reversed(task.pool) if c not in ids_plain)
        fixture_pool = {
            "construction_pool_sha256": merged["construction_pool_sha256"],
            "screened_count": 1,
            "supplement_round": 1,
            "candidates": [{"card_id": boosted_card, "score": 6.0}],
        }
        ids_pool, meta = candidate_ids(
            task,
            assets,
            session.logic,
            limit=20,
            candidate_pool=fixture_pool,
        )
        self.assertTrue(meta["task_pool_unchanged"])
        self.assertEqual(meta["candidate_pool_sha256"], merged["construction_pool_sha256"])
        self.assertEqual(meta["candidate_pool_screened_count"], 1)
        self.assertTrue(meta["candidate_pool_supplemented"])
        self.assertIn(boosted_card, ids_pool)

    def test_isolate_trial_kernel_binds_scoring_profile_before_check(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from scripts.run_construction import isolate_trial_kernel

        seen = []

        class FakeKernel:
            def __init__(self, builder, coordinator, **kwargs):
                seen.append(dict(kwargs.get("source_binding") or {}))
                self.assets = kwargs.get("assets")
                self.requested_ids = kwargs.get("host_available_ids")
                self.source_binding = dict(kwargs.get("source_binding") or {})
                self.theme_minimum = kwargs.get("theme_minimum")
                self.pool_limit = kwargs.get("pool_limit")
                self.candidate_limit = kwargs.get("candidate_limit")
                self.allowed_theme_ids = kwargs.get("allowed_theme_ids")
                self.updates = {}
                self.graph_updates = {}

        original_kernel = SimpleNamespace(
            assets=None,
            requested_ids=(),
            source_binding={"existing": 1},
            theme_minimum=1,
            pool_limit=128,
            candidate_limit=5,
            allowed_theme_ids=None,
            updates={"build_goal": 0},
            graph_updates={"build_goal": 0},
        )
        fake_models = SimpleNamespace(kernel=original_kernel, builder=None, coordinator=None)
        with patch("ygo_kito.autonomous_construction.AutonomousConstructionKernel", FakeKernel):
            kernel_v11p = isolate_trial_kernel(fake_models, candidate_budget=5, scoring_profile="v11p")
            fake_models.kernel = original_kernel
            kernel_legacy = isolate_trial_kernel(fake_models, candidate_budget=5, scoring_profile="legacy")

        self.assertEqual(seen[0].get("construction_scoring_profile"), "v11p")
        self.assertEqual(kernel_v11p.source_binding.get("construction_scoring_profile"), "v11p")
        self.assertNotIn("construction_scoring_profile", seen[1])
        self.assertNotIn("construction_scoring_profile", kernel_legacy.source_binding)


if __name__ == "__main__":
    unittest.main()
