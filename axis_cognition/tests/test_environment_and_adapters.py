"""Tests for L0 environment diff/invalidation, L1 unverified default, shadow adapters & atomic rollback."""
import pathlib
import sys
import tempfile
import unittest

import torch

WORKTREE_ROOT = pathlib.Path(__file__).resolve().parents[2]
MOD_SRC = WORKTREE_ROOT / "axis_cognition/src"
if str(MOD_SRC) not in sys.path:
    sys.path.insert(0, str(MOD_SRC))

from axis_cognition.contracts import VersionManifest  # noqa: E402
from axis_cognition.downstream_adapters import (  # noqa: E402
    ConstructionShadowAdapter,
    CoordinatorShadowAdapter,
    DuelCBShadowAdapter,
)
from axis_cognition.environment import (  # noqa: E402
    EnvironmentSnapshot,
    L0EnvironmentUpdater,
    L1EnvironmentValueAdapter,
)
from axis_cognition.facts_and_index import (  # noqa: E402
    CardFactStore,
    MechanismEvidenceLibrary,
    PredicateInvertedIndex,
)


class EnvironmentAndAdaptersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cand1 = WORKTREE_ROOT / "axis_cognition/migrated_resources/databases"
        cand2 = WORKTREE_ROOT / "resources/databases"
        db_dir = cand1 if cand1.exists() else cand2
        cls.store = CardFactStore(db_dir / "cards.cdb", db_dir / "effect-blocks-v1.sqlite3", db_dir / "lflist.conf")
        cls.pred = PredicateInvertedIndex(cls.store)
        cls.manifest = VersionManifest(
            manifest_id="m_v1.3.2_test",
            code_version="1.3.2",
            base_model_sha256="0" * 64,
            env_head_sha256=None,
            card_db_sha256=cls.store.cards_sha256,
            scripts_sha256="b83db1c",
            rule_version="MR2020",
            index_sha256="idx0",
            split_sha256="split0",
        )

    def test_l0_diff_and_targeted_cache_invalidation(self):
        snap_old = EnvironmentSnapshot(
            period_tag="22.10",
            as_of="2022-12-31",
            card_ids=frozenset({100, 200, 300}),
            banlist_limits={100: 3, 200: 3, 300: 1},
            desc_hashes={100: "aaa", 200: "bbb", 300: "ccc"},
        )
        snap_new = EnvironmentSnapshot(
            period_tag="26.10",
            as_of="2026-11-01",
            card_ids=frozenset({100, 200, 300, 400}),
            banlist_limits={100: 1, 200: 3, 300: 1, 400: 3},
            desc_hashes={100: "aaa", 200: "bbb_errata", 300: "ccc", 400: "ddd"},
        )
        lib = MechanismEvidenceLibrary()
        lib.put_witness("k_affected", [100, 300], {"members": ["card:100", "card:300"]})
        lib.put_witness("k_untouched", [300], {"members": ["card:300"]})
        lib.put_negative_or_not_found("k_neg", [200], {"reason": "old_text"})

        res = L0EnvironmentUpdater().diff_and_invalidate(snap_old, snap_new, lib)
        self.assertEqual(res["added_cards_count"], 1)
        self.assertEqual(res["banlist_changed_count"], 1)
        self.assertEqual(res["errata_changed_count"], 1)
        self.assertEqual(res["cache_invalidation"]["invalidated_witnesses"], 1)
        self.assertEqual(res["cache_invalidation"]["invalidated_negative_caches"], 1)
        self.assertIn("k_untouched", lib.entries)

    def test_l1_defaults_unverified(self):
        l1 = L1EnvironmentValueAdapter(hidden_dim=16, env_feature_dim=4)
        out = l1(torch.zeros(2, 16), torch.zeros(2, 4))
        self.assertEqual(out["status"], "unverified")

    def test_shadow_adapters_and_atomic_rollback(self):
        c_adp = ConstructionShadowAdapter(self.store, self.pred, self.manifest)
        c_out = c_adp.analyze_shadow({26202165: 2, 81439173: 1})
        self.assertTrue(c_out["shadow_only"])
        self.assertEqual(c_out["output"]["environment_value"]["status"], "unverified")

        d_adp = DuelCBShadowAdapter(self.store, self.pred, self.manifest)
        with self.assertRaises(ValueError):
            d_adp.analyze_shadow({"opponent_hidden_hand": [123], "accessible_cards": {26202165: 1}})
        d_out = d_adp.analyze_shadow({"accessible_cards": {26202165: 1, 81439173: 1}})
        self.assertTrue(d_out["shadow_only"])

        n_cache = pathlib.Path(r"N:\YGO-Kito\.cache")
        tmp_root = (n_cache / "axis-cognition-test-tmp") if n_cache.exists() else None
        if tmp_root is not None:
            tmp_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=tmp_root) as d:
            coord = CoordinatorShadowAdapter(pathlib.Path(d))
            m1 = self.manifest
            m2 = VersionManifest(
                manifest_id="m_v1.3.2_next",
                code_version="1.3.2",
                base_model_sha256="1" * 64,
                env_head_sha256=None,
                card_db_sha256=self.store.cards_sha256,
                scripts_sha256="b83db1c",
                rule_version="MR2020",
                index_sha256="idx1",
                split_sha256="split1",
            )
            coord.publish(m1)
            coord.publish(m2)
            self.assertEqual(coord.current()["manifest_id"], "m_v1.3.2_next")
            coord.rollback()
            self.assertEqual(coord.current()["manifest_id"], "m_v1.3.2_test")


if __name__ == "__main__":
    unittest.main()
