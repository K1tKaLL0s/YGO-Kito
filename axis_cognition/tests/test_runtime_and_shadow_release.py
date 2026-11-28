"""Tests for Plan C M1 runtime release loading, banlist-ignored default, on-demand banlists & Shadow adapters."""
import json
import pathlib
import shutil
import sys
import tempfile
import unittest

WORKTREE_ROOT = pathlib.Path(__file__).resolve().parents[2]
SRC_DIR = WORKTREE_ROOT / "src"
MOD_SRC = WORKTREE_ROOT / "axis_cognition/src"
for p in (str(WORKTREE_ROOT), str(SRC_DIR), str(MOD_SRC)):
    if p not in sys.path:
        sys.path.insert(0, p)

from axis_cognition.replay_pipeline import extract_replay_summary  # noqa: E402
from ygo_kito.axis_cognition import (  # noqa: E402
    AxisCognitionRuntime,
    CalibratedNeuralScorer,
    ConstructionShadowAdapter,
    CoordinatorShadowAdapter,
    DuelCBShadowAdapter,
    detect_banlist_section,
    suppress_redundant_subsets,
)


class RuntimeAndShadowReleaseTests(unittest.TestCase):
    PROJECT_ROOT = pathlib.Path("/mnt/n/YGO-Kito") if pathlib.Path("/mnt/n/YGO-Kito").exists() else pathlib.Path(r"N:\YGO-Kito")
    RELEASE_DIR = PROJECT_ROOT / ".cache/axis-cognition-releases/m1-plan-c-v1.3.2"
    DB_DIR = WORKTREE_ROOT / "axis_cognition/migrated_resources/databases"
    REPLAY_000001 = PROJECT_ROOT / "Replay/replays/000001.yrp"

    @classmethod
    def setUpClass(cls):
        cls.runtime = AxisCognitionRuntime.from_release_dir(cls.RELEASE_DIR, cls.DB_DIR, device="cpu")
        rec = extract_replay_summary(cls.REPLAY_000001)
        dc = {}
        for cid, n in rec["decks"][0]["main"] + rec["decks"][0]["extra"]:
            dc[int(cid)] = dc.get(int(cid), 0) + int(n)
        cls.deck_000001_p0 = dc

    def test_suppress_redundant_subsets_and_banlist_detection(self):
        cands = [
            {"candidate_id": "big", "members": ["card:1", "card:2", "card:3", "card:4"]},
            {"candidate_id": "sub2", "members": ["card:1", "card:2"]},
            {"candidate_id": "sub_overlap", "members": ["card:1", "card:2", "card:3", "card:4", "card:5"]},
            {"candidate_id": "other3", "members": ["card:10", "card:11", "card:12"]},
        ]
        kept_ids = {c["candidate_id"] for c in suppress_redundant_subsets(cands)}
        self.assertEqual(kept_ids, {"sub_overlap", "other3"})
        self.assertEqual(detect_banlist_section(self.deck_000001_p0, self.runtime.store), "2026.7")

    def test_sha256_mismatch_fails_closed(self):
        meta = json.loads((self.RELEASE_DIR / "release_metadata.json").read_text("utf-8"))
        with self.assertRaises(ValueError):
            CalibratedNeuralScorer.from_checkpoint(
                self.RELEASE_DIR / meta["checkpoint_file"],
                self.RELEASE_DIR / meta["calibration_file"],
                self.runtime.store,
                self.runtime.pred,
                device="cpu",
                expected_ckpt_sha256="0" * 64,
            )

        n_cache = self.PROJECT_ROOT / ".cache"
        tmp_root = n_cache / "axis-cognition-test-tmp"
        tmp_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=tmp_root) as d:
            tmp_rel = pathlib.Path(d)
            shutil.copy2(self.RELEASE_DIR / meta["checkpoint_file"], tmp_rel / meta["checkpoint_file"])
            shutil.copy2(self.RELEASE_DIR / meta["calibration_file"], tmp_rel / meta["calibration_file"])
            bad_meta = dict(meta)
            bad_meta["checkpoint_sha256"] = "f" * 64
            (tmp_rel / "release_metadata.json").write_text(json.dumps(bad_meta), encoding="utf-8")
            with self.assertRaises(ValueError):
                AxisCognitionRuntime.from_release_dir(tmp_rel, self.DB_DIR, device="cpu")

    def test_banlist_ignored_default_and_on_demand_injection(self):
        c_adp = ConstructionShadowAdapter.from_runtime(self.runtime)

        # 1. Default ignores banlists: 2607 Branded + banned/limited cards (Pot of Greed 55144522, 3x Foolish 81439173)
        res_default = c_adp.analyze_shadow(self.deck_000001_p0)
        self.assertTrue(res_default["shadow_only"])
        self.assertEqual(res_default["banlist_mode"], "ignored")
        self.assertIsNone(res_default["banlist_section"])
        self.assertEqual(res_default["output"]["compatibility"]["status"], "feasible")
        self.assertGreaterEqual(len(res_default["emitted_axes"]), 1)

        deck_with_banned = dict(self.deck_000001_p0)
        deck_with_banned[55144522] = 1  # Pot of Greed (banned under 2026.10)
        deck_with_banned[81439173] = 3  # Foolish Burial x3 (limited to 1 under 2026.10)
        res_ignored = c_adp.analyze_shadow(deck_with_banned)
        self.assertEqual(res_ignored["banlist_mode"], "ignored")
        self.assertEqual(res_ignored["output"]["compatibility"]["status"], "feasible")

        # 2. Historical banlist sections in lflist.conf (>= 100 sections) loaded lazily on demand; unknown raises ValueError
        self.assertGreaterEqual(len(self.runtime.store.available_banlist_sections), 100)
        self.assertIn("2022.10", self.runtime.store.available_banlist_sections)
        lim_2210 = self.runtime.store.get_banlist_limits("2022.10")
        self.assertGreater(len(lim_2210), 20)
        with self.assertRaises(ValueError):
            self.runtime.store.get_banlist_limits("1999.99")

        res_2607 = c_adp.analyze_shadow(self.deck_000001_p0, banlist_section="2026.7")
        self.assertEqual(res_2607["banlist_mode"], "enforced")
        self.assertEqual(res_2607["banlist_section"], "2026.7")
        self.assertEqual(res_2607["output"]["compatibility"]["status"], "feasible")

        res_2610 = c_adp.analyze_shadow(self.deck_000001_p0, banlist_section="2026.10")
        self.assertEqual(res_2610["banlist_mode"], "enforced")
        self.assertEqual(res_2610["banlist_section"], "2026.10")
        self.assertEqual(res_2610["output"]["compatibility"]["status"], "infeasible")

        # 3. Custom downstream-injected banlist_limits (e.g. banning card 30271097)
        res_custom = c_adp.analyze_shadow(self.deck_000001_p0, banlist_limits={30271097: 0})
        self.assertEqual(res_custom["banlist_mode"], "custom")
        self.assertEqual(res_custom["output"]["compatibility"]["status"], "infeasible")
        for ax in res_custom["emitted_axes"]:
            self.assertNotIn("card:30271097", ax["members"])

    def test_plan_c_release_runtime_and_shadow_adapters(self):
        c_adp = ConstructionShadowAdapter.from_runtime(self.runtime)
        generic_pile = {
            14558127: 2,
            23434538: 1,
            84192580: 3,
            42141493: 3,
            10045474: 2,
            25311006: 2,
            29301450: 1,
            84815190: 1,
        }
        g_res = c_adp.analyze_shadow(generic_pile)
        self.assertTrue(g_res["shadow_only"])
        self.assertEqual(g_res["scorer_backend"], "plan_c_residual_inductive")
        self.assertEqual(g_res["banlist_mode"], "ignored")
        self.assertEqual(g_res["emitted_axes"], [])
        self.assertEqual(g_res["output"]["unit_members"], [])
        self.assertEqual(g_res["output"]["unknown_reason"], "no_candidate_proposed")
        self.assertGreaterEqual(len(g_res["standalone_generics"]), 5)

        r_res = self.runtime.analyze_deck(self.deck_000001_p0)
        self.assertEqual(r_res["banlist_mode"], "ignored")
        self.assertIsNone(r_res["banlist_section"])
        self.assertGreaterEqual(len(r_res["emitted_axes"]), 1)
        self.assertGreaterEqual(len(r_res["emitted_axes"][0]["members"]), 4)
        self.assertGreaterEqual(len(r_res["standalone_generics"]), 5)

        d_adp = DuelCBShadowAdapter.from_runtime(self.runtime)
        for bad_key in ("opponent_hidden_hand", "deck_order"):
            with self.assertRaises(ValueError):
                d_adp.analyze_shadow({bad_key: [123], "accessible_cards": {26202165: 1}})
        d_res = d_adp.analyze_shadow({"accessible_cards": self.deck_000001_p0})
        self.assertTrue(d_res["shadow_only"])
        self.assertEqual(d_res["banlist_mode"], "ignored")
        self.assertIsNone(d_res["banlist_section"])
        self.assertGreaterEqual(len(d_res["emitted_axes"]), 1)
        self.assertEqual(d_res["output"]["environment_value"]["status"], "unverified")
        self.assertEqual(d_res["output"]["necessity_status"], "unknown")

        coord = CoordinatorShadowAdapter(self.RELEASE_DIR / "registry")
        active = coord.current()
        self.assertIsNotNone(active)
        self.assertEqual(active["manifest_id"], "m1_plan_c_v1.3.2_20261125")
        self.assertEqual(active["base_model_sha256"], self.runtime.manifest.base_model_sha256)


if __name__ == "__main__":
    unittest.main()
