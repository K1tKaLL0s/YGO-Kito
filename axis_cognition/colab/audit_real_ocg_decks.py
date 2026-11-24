"""Real-OCG 10-deck + negative stress-test self-audit for trained Plan B & Plan C checkpoints."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
import torch

ROOT_DIR = Path(__file__).resolve().parents[1]
WORKTREE_ROOT = ROOT_DIR.parent
for p in (str(WORKTREE_ROOT), str(ROOT_DIR / "src"), str(ROOT_DIR / "colab")):
    if p not in sys.path:
        sys.path.insert(0, p)

from axis_cognition.build_datasets import _make_sample
from axis_cognition.contracts import QuantityState
from axis_cognition.facts_and_index import CardFactStore, PredicateInvertedIndex
from axis_cognition.models import (
    FixedTwoHopGNN,
    ModelArchConfig,
    ResidualInductiveGraphEncoder,
    RuleHeuristicScorer,
)
from axis_cognition.proposals import ONLINE_REGULAR_BUDGET, NaturalCandidateProposer
from axis_cognition.replay_pipeline import extract_replay_summary
from run_formal_training_colab import _make_model_scorer


def _load_scorer(arch: str, run_dir: Path, plan_a: RuleHeuristicScorer, store: CardFactStore, pred: PredicateInvertedIndex):
    ckpt = torch.load(run_dir / f"s2_{arch}_best.pt", map_location="cpu", weights_only=False)
    cal = json.loads((run_dir / f"s2_{arch}_calibration.json").read_text("utf-8"))
    if arch == "plan_b_fixed_2hop":
        model = FixedTwoHopGNN(hidden_dim=ckpt["hidden_dim"], seed=ckpt["seed"])
    else:
        model = ResidualInductiveGraphEncoder(
            ModelArchConfig(
                arch=arch,
                hidden_dim=ckpt["hidden_dim"],
                num_layers=ckpt["num_layers"],
                seed=ckpt["seed"],
            )
        )
    model.load_state_dict(ckpt["model_state_dict"], strict=True)
    model.eval()
    return _make_model_scorer(model, plan_a, store, pred, "cpu", calibration_params=cal["params"]), cal


def _detect_banlist(deck_counts: dict[int, int], store: CardFactStore) -> str:
    for sec in ("2026.10", "2026.7"):
        alias_cnt: Counter[int] = Counter()
        ok = True
        for cid, n in deck_counts.items():
            f = store.get(cid)
            if f is None or not (f.ot & 1) or (f.card_type & 0x4000):
                ok = False
                break
            alias_cnt[f.alias or cid] += n
        if ok and all(cnt <= store.limit_for(aid, sec) for aid, cnt in alias_cnt.items()):
            return sec
    return "2026.10"


def run_audit(run_dir: Path, db_dir: Path, replay_dir: Path, out_json: Path | None = None) -> dict:
    store = CardFactStore(db_dir / "cards.cdb", db_dir / "effect-blocks-v1.sqlite3", db_dir / "lflist.conf")
    pred = PredicateInvertedIndex(store)
    plan_a = RuleHeuristicScorer(store, pred)
    proposer = NaturalCandidateProposer(store, pred)

    sc_b, cal_b = _load_scorer("plan_b_fixed_2hop", run_dir, plan_a, store, pred)
    sc_c, cal_c = _load_scorer("plan_c_residual_inductive", run_dir, plan_a, store, pred)

    def cname(cid_or_ref):
        cid = int(str(cid_or_ref).split(":")[-1])
        f = store.get(cid)
        return f.name if f else str(cid)

    def summarize_deck_eval(label: str, deck_counts: dict[int, int], ban_sec: str, sample_id: str) -> dict:
        prop = proposer.propose(deck_counts, scope="deck_only", top_k=10, budget=ONLINE_REGULAR_BUDGET, use_cache=False, banlist_section=ban_sec)
        sample = _make_sample(
            sample_id=sample_id,
            source_group_id=f"audit:{sample_id}",
            split="test",
            source_type="historical_mechanism",
            task_mode="open_discovery",
            scope="deck_only",
            deck_counts=deck_counts,
            proposer=proposer,
            quantities=QuantityState(deck_inventory={f"card:{k}": v for k, v in deck_counts.items()}),
            supervision={"targets": [], "scope_exhaustive": False},
            use_cache=False,
            versions={"format": "OCG", "rule": "MR2020", "card_db": "zh-CN-20261027", "scripts": "b83db1c", "banlist": ban_sec},
        )
        rb = sc_b(sample)
        rc = sc_c(sample)
        em_b = [c for c in rb["candidates"][:10] if c.get("probability", 0) >= 0.55]
        em_c = [c for c in rc["candidates"][:10] if c.get("probability", 0) >= 0.55]

        def fmt_cands(cands):
            return [
                {
                    "members": [cname(m) for m in c.get("members", ())],
                    "function": c.get("derived_function"),
                    "prob": c.get("probability"),
                    "raw_score": c.get("score"),
                    "compat": c.get("compatibility", {}).get("status"),
                }
                for c in cands
            ]

        return {
            "label": label,
            "banlist": ban_sec,
            "main_count": sum(v for k, v in deck_counts.items() if store.get(k) and not store.get(k).is_extra),
            "extra_count": sum(v for k, v in deck_counts.items() if store.get(k) and store.get(k).is_extra),
            "proposer_count": len(prop["candidates"]),
            "standalone_generics": [
                {"name": g["name"], "role": g["role"], "copies": g["copies"]}
                for g in prop.get("standalone_generics", [])
            ],
            "plan_b_emitted": fmt_cands(em_b),
            "plan_c_emitted": fmt_cands(em_c),
            "plan_c_top5": fmt_cands(rc["candidates"][:5]),
        }

    # 1. Stress tests
    generic_pile = {14558127: 2, 23434538: 1, 84192580: 3, 42141493: 3, 10045474: 2, 25311006: 2, 29301450: 1, 84815190: 1}
    hollow_extra = {1861629: 2, 6622715: 2, 549481: 2, 32864: 2, 732302: 2}
    stress_generic = summarize_deck_eval("Stress_Pure_Generic_Pile", generic_pile, "2026.10", "stress_generic")
    stress_hollow = summarize_deck_eval("Stress_Hollow_Extra_Only", hollow_extra, "2026.10", "stress_hollow")

    # 2. 10 unseen real OCG replay decks (anchored with 000001/000021/000041/000061 + 6 diverse others)
    anchor_files = ["000001.yrp", "000021.yrp", "000041.yrp", "000061.yrp"]
    candidate_files = [replay_dir / fn for fn in anchor_files if (replay_dir / fn).exists()]
    with os.scandir(replay_dir) as it:
        extra_paths = []
        for idx, entry in enumerate(it):
            if entry.is_file() and entry.name.lower().endswith((".yrp", ".yrp2")):
                if entry.name not in anchor_files and idx % 900 == 17:
                    extra_paths.append(Path(entry.path))
                if len(extra_paths) >= 24:
                    break
        candidate_files.extend(extra_paths)

    real_reports = []
    seen_dom = set()
    for fp in candidate_files:
        rec = extract_replay_summary(fp)
        if rec.get("status") != "ok":
            continue
        for pidx, d in enumerate(rec.get("decks") or []):
            dc: Counter[int] = Counter()
            main_n = 0
            for cid, n in d.get("main", ()):
                dc[int(cid)] += int(n)
                main_n += int(n)
            for cid, n in d.get("extra", ()):
                dc[int(cid)] += int(n)
            if main_n < 40:
                continue
            ban_sec = _detect_banlist(dict(dc), store)
            sc_cnt = Counter()
            for cid, n in dc.items():
                f = store.get(cid)
                if f:
                    for sc in f.archetype_setcodes:
                        sc_cnt[sc] += n
            dom_sc = sc_cnt.most_common(1)[0][0] if sc_cnt else 0
            if fp.name not in anchor_files and dom_sc in seen_dom:
                continue
            seen_dom.add(dom_sc)
            rep = summarize_deck_eval(f"{fp.name}_p{pidx}", dict(dc), ban_sec, f"ood_{fp.stem}_p{pidx}")
            real_reports.append(rep)
            if len(real_reports) >= 10:
                break
        if len(real_reports) >= 10:
            break

    audit_passed = (
        len(stress_generic["plan_c_emitted"]) == 0
        and len(stress_hollow["plan_c_emitted"]) == 0
        and len(real_reports) >= 8
        and all(len(r["plan_c_emitted"]) >= 1 for r in real_reports[:4])
    )
    summary = {
        "run_dir": str(run_dir),
        "calibration_b": cal_b,
        "calibration_c": cal_c,
        "stress_pure_generic_pile": stress_generic,
        "stress_hollow_extra_only": stress_hollow,
        "real_ocg_decks": real_reports,
        "self_audit_passed": audit_passed,
    }
    if out_json is not None:
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--db-dir", default=str(ROOT_DIR / "migrated_resources/databases"))
    parser.add_argument("--replay-dir", default=r"N:\YGO-Kito\Replay\replays")
    parser.add_argument("--out-json", default="")
    args = parser.parse_args()
    out_p = Path(args.out_json) if args.out_json else (Path(args.run_dir) / "real_ocg_10deck_audit.json")
    rep = run_audit(Path(args.run_dir), Path(args.db_dir), Path(args.replay_dir), out_p)
    print(f"self_audit_passed={rep['self_audit_passed']} | generic_fp={len(rep['stress_pure_generic_pile']['plan_c_emitted'])} | hollow_fp={len(rep['stress_hollow_extra_only']['plan_c_emitted'])}")
    for r in rep["real_ocg_decks"]:
        axes_c = [" + ".join(x["members"][:5]) + (f"...({len(x['members'])}卡)" if len(x["members"]) > 5 else "") for x in r["plan_c_emitted"]]
        gens = [f"{g['name']}({g['role']})" for g in r["standalone_generics"][:6]]
        print(f"  [{r['label']} | {r['banlist']} | {r['main_count']}+{r['extra_count']}] PlanC轴({len(axes_c)}): {axes_c} | 泛用/独立({len(r['standalone_generics'])}): {gens}")


if __name__ == "__main__":
    main()
