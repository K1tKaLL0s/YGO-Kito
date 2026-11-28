"""Tests for Mode A replay attribution, desynced vs budget truncation, and real WSL libocgcore.so E1/E2."""
import pathlib
import sys
import unittest

WORKTREE_ROOT = pathlib.Path(__file__).resolve().parents[2]
MOD_SRC = WORKTREE_ROOT / "axis_cognition/src"
for p in (str(MOD_SRC), str(WORKTREE_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from axis_cognition.engine_verifier import NativeEngineVerifier, attribute_events_mode_a  # noqa: E402
from axis_cognition.facts_and_index import CardFactStore  # noqa: E402
from axis_cognition.replay_pipeline import extract_replay_summary  # noqa: E402


class EngineAndReplayTests(unittest.TestCase):
    def test_mode_a_event_attribution_and_chain_window(self):
        raw = [
            {"kind": 70, "link": 1, "public_card": 70368879, "player": 0},
            {"kind": 72, "link": 1},
            {"kind": 50, "public_card": 10001, "player": 0, "from_zone": 1, "to_zone": 2, "reason": 0x40},
            {"kind": 73, "link": 1},
            {"kind": 74},
        ]
        evs = attribute_events_mode_a(raw, action_id="a1")
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0].event_type, "MOVE")
        self.assertEqual(evs[0].source["card_code"], 70368879)
        self.assertEqual(evs[0].source["confidence"], "chain_window")
        self.assertIn("EFFECT_RESOLVE", evs[0].move_classes)

    def test_replay_extract_distinguishes_budget_truncation(self):
        rdir = next(
            (p for p in (
                pathlib.Path(r"N:\YGO-Kito\Replay\replays"),
                pathlib.Path("/mnt/n/YGO-Kito/Replay/replays"),
                WORKTREE_ROOT / "resources/replays_sample",
            ) if p.exists()),
            None,
        )
        sample_file = next((p for p in rdir.iterdir() if p.suffix.lower() in (".yrp", ".yrp2")), None) if rdir else None
        self.assertIsNotNone(sample_file)
        res = extract_replay_summary(sample_file, max_responses=5, allow_full_game_sample=False)
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res["truth_eligible"])

    def test_real_libocgcore_e1_verification(self):
        cand1 = WORKTREE_ROOT / "axis_cognition/migrated_resources/databases"
        cand2 = WORKTREE_ROOT / "resources/databases"
        db_dir = cand1 if cand1.exists() else cand2
        store = CardFactStore(db_dir / "cards.cdb", db_dir / "effect-blocks-v1.sqlite3", db_dir / "lflist.conf")
        normals = [
            cid for cid, f in sorted(store.facts.items())
            if f.card_type == 17 and f.alias == 0 and (f.ot & 1) and 1 <= f.printed_level <= 4 and f.limit >= 1 and cid < 100000000
        ][:39]
        deck = normals + [70368879]
        native_bundle = WORKTREE_ROOT / "resources/native"
        verifier = NativeEngineVerifier(
            native_root=native_bundle if (native_bundle / "engine-build/libocgcore.so").exists() else None,
            allow_wsl_bridge=True,
        )
        out = verifier.verify_e1_or_e2(
            main_deck=deck,
            extra_deck=[],
            opening_hand=[70368879] + normals[:4],
            goal_card_id=70368879,
            goal_kind="effect_resolution",
            max_responses=4,
            seed=7,
            timeout_ms=5000,
        )
        self.assertEqual(out["verdict"]["status"], "feasible")
        self.assertGreaterEqual(len(out["verdict"]["evidence_refs"]), 1)


if __name__ == "__main__":
    unittest.main()
