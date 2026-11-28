"""Tests for three-channel candidate proposals, multi-card OCG axes, standalone generics & banlist."""
import pathlib
import sys
import unittest

WORKTREE_ROOT = pathlib.Path(__file__).resolve().parents[2]
MOD_SRC = WORKTREE_ROOT / "axis_cognition/src"
for p in (str(MOD_SRC), str(WORKTREE_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from axis_cognition.contracts import QuantityState, SampleRecord  # noqa: E402
from axis_cognition.facts_and_index import (  # noqa: E402
    CardFactStore,
    CooccurrencePriorIndex,
    PredicateInvertedIndex,
)
from axis_cognition.hard_rules import check_deck_compatibility  # noqa: E402
from axis_cognition.models import build_v132_graph_tensors  # noqa: E402
from axis_cognition.proposals import ONLINE_REGULAR_BUDGET, NaturalCandidateProposer, SearchBudget  # noqa: E402
from axis_cognition.replay_pipeline import extract_replay_summary  # noqa: E402


class ProposalsAndExplorationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cand1 = WORKTREE_ROOT / "axis_cognition/migrated_resources/databases"
        cand2 = WORKTREE_ROOT / "resources/databases"
        db_dir = cand1 if cand1.exists() else cand2
        cls.store = CardFactStore(db_dir / "cards.cdb", db_dir / "effect-blocks-v1.sqlite3", db_dir / "lflist.conf")
        cls.pred = PredicateInvertedIndex(cls.store)

    def test_20_percent_exploration_quota_and_budget_ledger(self):
        cooccur = CooccurrencePriorIndex()
        cooccur.fit_decks([("g0", [70368879, 81439173])])
        proposer = NaturalCandidateProposer(self.store, self.pred, cooccur, exploration_quota_ratio=0.20)
        deck = {}
        for cid, f in sorted(self.store.facts.items()):
            if f.setcodes and (f.ot & 1) and not (f.card_type & 0x4000) and f.limit >= 1:
                if f.setcodes[0] == 0x9d or len(deck) < 10:
                    deck[cid] = 1
                if len(deck) >= 12:
                    break
        out = proposer.propose(deck, top_k=10, budget=ONLINE_REGULAR_BUDGET, use_cache=False)
        self.assertEqual(out["exploration_quota_target"], 2)
        self.assertGreaterEqual(out["exploration_quota_filled"], 1)

        tiny = SearchBudget(mode="tiny", beam_width=4, max_depth=2, max_states=3, max_engine_calls=0, wall_timeout_ms=50)
        out_tiny = proposer.propose(deck, top_k=5, budget=tiny, use_cache=False)
        self.assertTrue(out_tiny["pruning_ledger"]["budget_exhausted"])
        self.assertGreater(out_tiny["pruning_ledger"]["budget_pruned_count"], 0)

    def test_pure_generic_pile_yields_zero_axes_and_populated_roles(self):
        proposer = NaturalCandidateProposer(self.store, self.pred)
        # 灰流丽 + 增殖的G + 水母 + 雀 + 无限泡影 + S:P小夜骑士 + 鲜花女男爵
        generic_deck = {
            14558127: 2,
            23434538: 1,
            84192580: 3,
            42141493: 3,
            10045474: 2,
            29301450: 1,
            84815190: 1,
        }
        out = proposer.propose(generic_deck, top_k=10, budget=ONLINE_REGULAR_BUDGET, use_cache=False)
        self.assertEqual(len(out["candidates"]), 0)
        self.assertEqual(len(out["standalone_generics"]), len(generic_deck))

        sample = SampleRecord(
            schema_version="1.3.2",
            sample_id="role_check",
            source_group_id="g_role",
            split="test",
            source_type="historical_mechanism",
            as_of="2026-11-01",
            versions={"format": "OCG", "banlist": "2026.10"},
            query={
                "task_mode": "open_discovery",
                "scope": "deck_only",
                "goal": None,
                "deck": {"main": [30271097], "extra": [78397661]},
                "quantities": QuantityState(deck_inventory={"card:30271097": 2, "card:78397661": 1}).to_dict(),
            },
            candidate_generation={"natural_candidates": []},
            supervision={"targets": []},
        ).to_dict()
        g = build_v132_graph_tensors(sample, self.store, self.pred)
        self.assertGreater(g["node_x"][:, 10:18].sum().item(), 0.0)

    def test_real_60card_branded_and_multi_banlist_2607_vs_2610(self):
        rep_fp = pathlib.Path(r"N:\YGO-Kito\Replay\replays\000001.yrp")
        if not rep_fp.exists():
            rep_fp = pathlib.Path("/mnt/n/YGO-Kito/Replay/replays/000001.yrp")
        if not rep_fp.exists():
            return
        rec = extract_replay_summary(rep_fp)
        d0 = rec["decks"][0]
        dc = {}
        for cid, n in list(d0["main"]) + list(d0["extra"]):
            dc[int(cid)] = dc.get(int(cid), 0) + int(n)
        proposer = NaturalCandidateProposer(self.store, self.pred)
        out = proposer.propose(dc, top_k=10, budget=ONLINE_REGULAR_BUDGET, use_cache=False, banlist_section="2026.7")
        self.assertGreaterEqual(len(out["candidates"]), 2)
        self.assertGreaterEqual(max(len(c.members) for c in out["candidates"]), 5)

        q = QuantityState(
            unit_required={"card:30271097": 1},
            unit_allocated={"card:30271097": 1},
            deck_inventory={f"card:{k}": v for k, v in dc.items()},
        )
        v_2607 = check_deck_compatibility(quantities=q, unit_members=("card:30271097",), store=self.store, banlist_section="2026.7")
        v_2610 = check_deck_compatibility(quantities=q, unit_members=("card:30271097",), store=self.store, banlist_section="2026.10")
        self.assertEqual(v_2607.status, "feasible")
        self.assertEqual(v_2610.status, "infeasible")


if __name__ == "__main__":
    unittest.main()
