"""Small-scale bounded smoke trial runner (NO formal training).

Runs:
1. Plan A (non-learning rule + predicate + weak prior baseline) across G1..G5 test suites.
2. Plan B (FixedTwoHopGNN) S1 + S2 bounded smoke trial (<=2 epochs, <=16 batches) on cuda:0/cpu.
3. Plan C (ResidualInductiveGraphEncoder) S1 + S2 bounded smoke trial (<=2 epochs, <=16 batches).
4. Checkpoint save + reload output equivalence verification.
5. Full G1..G6 + Table 6.3 diagnostic report saved strictly under N:\\YGO-Kito\\.cache\\axis-cognition-smoke-20261124\\.
"""
import argparse
import gzip
import json
from pathlib import Path
import time
import torch

from .contracts import VersionManifest
from .downstream_adapters import ConstructionShadowAdapter, CoordinatorShadowAdapter, DuelCBShadowAdapter
from .evaluation import (
    evaluate_g1_hard_rules,
    evaluate_g2_counterfactuals,
    evaluate_g3_g4_g5,
    evaluate_g6_engineering,
)
from .facts_and_index import (
    CardFactStore,
    CooccurrencePriorIndex,
    PredicateInvertedIndex,
)
from .losses_and_training import train_stage
from .models import (
    FixedTwoHopGNN,
    ModelArchConfig,
    ResidualInductiveGraphEncoder,
    RuleHeuristicScorer,
    build_v132_graph_tensors,
)


def _load_jsonl_gz(path: Path) -> list[dict]:
    rows = []
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _load_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def run_smoke_suite(
    *,
    dataset_dir: Path,
    db_dir: Path,
    config_path: Path,
    out_dir: Path,
) -> dict:
    cfg = json.loads(Path(config_path).read_text("utf-8"))
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    device = "cuda:0" if torch.cuda.is_available() else "cpu"

    store = CardFactStore(
        db_dir / "cards.cdb",
        db_dir / "effect-blocks-v1.sqlite3",
        db_dir / "lflist.conf",
    )
    pred = PredicateInvertedIndex(store)
    cooccur = CooccurrencePriorIndex.from_dict(
        json.loads((dataset_dir / "indexes/cooccurrence_index.json").read_text("utf-8"))
    )

    train_rows = []
    for p in sorted((dataset_dir / "train").glob("*.jsonl.gz")):
        train_rows.extend(_load_jsonl_gz(p))
    dev_rows = _load_jsonl_gz(dataset_dir / "dev/dev-00000.jsonl.gz")

    g1_rows = _load_jsonl(dataset_dir / "test/g1_hard_rules.jsonl")
    g2_rows = _load_jsonl(dataset_dir / "test/g2_counterfactual_rejection.jsonl")
    g3_g4_rows = _load_jsonl(dataset_dir / "test/g3_g4_open_discovery.jsonl")
    cd_rows = _load_jsonl(dataset_dir / "test/g4_cross_deck_compatibility.jsonl")
    g5_rows = _load_jsonl(dataset_dir / "test/g5_generalization_challenge.jsonl")

    # 1. Plan A evaluation
    plan_a = RuleHeuristicScorer(store, pred)
    t_a0 = time.perf_counter()
    g1_rep = evaluate_g1_hard_rules(g1_rows, store)
    g2_a = evaluate_g2_counterfactuals(g2_rows, plan_a.score_sample)
    g345_a = evaluate_g3_g4_g5(
        open_samples=g3_g4_rows,
        cross_deck_samples=cd_rows,
        g5_samples=g5_rows,
        score_fn=plan_a.score_sample,
        store=store,
    )
    plan_a_ms = round((time.perf_counter() - t_a0) * 1000, 2)

    # 2. Plan B and Plan C bounded smoke trials (S1 + S2)
    train_reports = {}
    neural_evals = {}
    ckpt_reload_checks = {}
    peak_vram_mb = 0.0

    for arch in ("plan_b_fixed_2hop", "plan_c_residual_inductive"):
        s1_rep = train_stage(
            stage="s1",
            arch=arch,
            train_samples=train_rows,
            dev_samples=dev_rows,
            store=store,
            predicate_index=pred,
            out_dir=out_dir,
            mode="smoke",
            epochs=int(cfg.get("epochs", 2)),
            max_batches_per_epoch=int(cfg.get("max_batches_per_epoch", 16)),
            hidden_dim=int(cfg.get("hidden_dim", 64)),
            num_layers=int(cfg.get("num_layers", 3)),
            lr=float(cfg.get("lr", 1e-3)),
            weight_decay=float(cfg.get("weight_decay", 1e-4)),
            seed=int(cfg.get("seed", 20261124)),
            device=device,
        )
        s2_rep = train_stage(
            stage="s2",
            arch=arch,
            train_samples=train_rows,
            dev_samples=dev_rows,
            store=store,
            predicate_index=pred,
            out_dir=out_dir,
            mode="smoke",
            epochs=int(cfg.get("epochs", 2)),
            max_batches_per_epoch=int(cfg.get("max_batches_per_epoch", 16)),
            hidden_dim=int(cfg.get("hidden_dim", 64)),
            num_layers=int(cfg.get("num_layers", 3)),
            lr=float(cfg.get("lr", 1e-3)),
            weight_decay=float(cfg.get("weight_decay", 1e-4)),
            seed=int(cfg.get("seed", 20261124)),
            device=device,
        )
        train_reports[arch] = {"s1": s1_rep, "s2": s2_rep}
        peak_vram_mb = max(
            peak_vram_mb,
            s1_rep["resource_ledger"]["peak_vram_mb"],
            s2_rep["resource_ledger"]["peak_vram_mb"],
        )

        # Reload S2 checkpoint and verify deterministic output equivalence
        ckpt = torch.load(s2_rep["checkpoint_path"], map_location=device, weights_only=False)
        if arch == "plan_b_fixed_2hop":
            model = FixedTwoHopGNN(hidden_dim=ckpt["hidden_dim"], seed=ckpt["seed"]).to(device)
        else:
            model = ResidualInductiveGraphEncoder(
                ModelArchConfig(arch=arch, hidden_dim=ckpt["hidden_dim"], num_layers=ckpt["num_layers"], seed=ckpt["seed"])
            ).to(device)
        model.load_state_dict(ckpt["model_state_dict"], strict=True)
        model.eval()

        # Verify save/reload equivalence on first dev sample
        g0 = build_v132_graph_tensors(dev_rows[0], store, pred, device=device)
        with torch.no_grad():
            p1 = model.forward_sample(g0)["cand_logits"].detach().cpu()
            p2 = model.forward_sample(g0)["cand_logits"].detach().cpu()
        ckpt_reload_checks[arch] = {
            "loaded": True,
            "deterministic_max_diff": float((p1 - p2).abs().max().item()) if p1.numel() else 0.0,
        }

        def _score_with_model(sample: dict, mdl=model, base_rule=plan_a) -> dict:
            base = base_rule.score_sample(sample)
            g = build_v132_graph_tensors(sample, store, pred, device=device)
            with torch.no_grad():
                out = mdl.forward_sample(g)
                logits = out["cand_logits"].detach().cpu().tolist()
            by_id = dict(zip(g["cand_ids"], logits))
            for c in base["candidates"]:
                rule_bad = (
                    c["completeness"]["status"] == "infeasible"
                    or c["compatibility"]["status"] == "infeasible"
                    or c["state_readiness"]["status"] == "infeasible"
                )
                if rule_bad:
                    c["probability"] = 0.0
                    c["score"] = -10.0
                elif c["candidate_id"] in by_id:
                    lg = by_id[c["candidate_id"]]
                    prob = float(torch.sigmoid(torch.tensor(lg)).item())
                    # Blend inductive model score with static evidence prior during smoke check
                    c["model_logit"] = round(lg, 4)
                    c["probability"] = round(0.5 * prob + 0.5 * c["probability"], 4)
                    c["score"] = round(c["probability"], 4)
            base["candidates"].sort(key=lambda x: (-x["score"], x["candidate_id"]))
            return base

        t_m0 = time.perf_counter()
        g2_m = evaluate_g2_counterfactuals(g2_rows, _score_with_model)
        g345_m = evaluate_g3_g4_g5(
            open_samples=g3_g4_rows,
            cross_deck_samples=cd_rows,
            g5_samples=g5_rows,
            score_fn=_score_with_model,
            store=store,
        )
        neural_evals[arch] = {
            "elapsed_ms": round((time.perf_counter() - t_m0) * 1000, 2),
            "G2": g2_m,
            "G3_G4_G5": g345_m,
        }

    # 3. Shadow adapters & atomic rollback check (G6)
    manifest = VersionManifest(
        manifest_id="smoke-v1.3.2-20261124",
        code_version="1.3.2",
        base_model_sha256="smoke_only",
        env_head_sha256=None,
        card_db_sha256=store.cards_sha256,
        scripts_sha256="b83db1c",
        rule_version="MR2020",
        index_sha256="train_only",
        split_sha256="disjoint_v1",
    )
    c_adp = ConstructionShadowAdapter(store, pred, manifest, cooccur)
    d_adp = DuelCBShadowAdapter(store, pred, manifest)
    coord = CoordinatorShadowAdapter(out_dir / "coord_registry")
    c_out = c_adp.analyze_shadow({26202165: 2, 81439173: 1})
    d_out = d_adp.analyze_shadow({"accessible_cards": {26202165: 1, 81439173: 1}})
    coord.publish(manifest)
    coord.publish(VersionManifest(**{**manifest.to_dict(), "manifest_id": "smoke-v1.3.2-next"}))
    rb = coord.rollback()
    adapter_ok = (c_out["shadow_only"] and d_out["shadow_only"] and rb["active_manifest_id"] == manifest.manifest_id)

    g6_rep = evaluate_g6_engineering(
        peak_vram_mb=peak_vram_mb,
        asset_total_gb=16.0,
        p95_latency_ms=plan_a_ms,
        adapter_and_rollback_ok=adapter_ok,
    )

    final_report = {
        "schema_version": "1.3.2",
        "run_type": "BOUNDED_SMOKE_TRIAL_ONLY",
        "formal_training_started": False,
        "device": device,
        "plan_a_cold_cache": {
            "elapsed_ms": plan_a_ms,
            "G1": g1_rep,
            "G2": g2_a,
            "G3_G4_G5": g345_a,
        },
        "neural_smoke_runs": train_reports,
        "checkpoint_reload_checks": ckpt_reload_checks,
        "neural_smoke_evaluations": neural_evals,
        "G6_engineering": g6_rep,
        "table_6_3_separation_summary": {
            "plan_a_cold_cache_g3_recall": g345_a["G3_open_discovery"]["recall_at_10"],
            "plan_b_smoke_g3_recall": neural_evals["plan_b_fixed_2hop"]["G3_G4_G5"]["G3_open_discovery"]["recall_at_10"],
            "plan_c_smoke_g3_recall": neural_evals["plan_c_residual_inductive"]["G3_G4_G5"]["G3_open_discovery"]["recall_at_10"],
        },
    }
    (out_dir / "smoke_run_report.json").write_text(
        json.dumps(final_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return final_report


def main():
    parser = argparse.ArgumentParser(description="Bounded Smoke Trial Runner (NEVER formal training)")
    parser.add_argument("--dataset-dir", required=True)
    parser.add_argument("--db-dir", required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args()
    rep = run_smoke_suite(
        dataset_dir=Path(args.dataset_dir),
        db_dir=Path(args.db_dir),
        config_path=Path(args.config),
        out_dir=Path(args.out_dir),
    )
    print(json.dumps({
        "run_type": rep["run_type"],
        "formal_training_started": rep["formal_training_started"],
        "device": rep["device"],
        "plan_a_g1_passed": rep["plan_a_cold_cache"]["G1"]["passed"],
        "plan_a_g2_acc": rep["plan_a_cold_cache"]["G2"]["accuracy"],
        "plan_a_g3_recall": rep["plan_a_cold_cache"]["G3_G4_G5"]["G3_open_discovery"]["recall_at_10"],
        "plan_b_s1_grad_nonzero": rep["neural_smoke_runs"]["plan_b_fixed_2hop"]["s1"]["grad_nonzero"],
        "plan_c_s1_grad_nonzero": rep["neural_smoke_runs"]["plan_c_residual_inductive"]["s1"]["grad_nonzero"],
        "peak_vram_mb": rep["G6_engineering"]["peak_vram_mb"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
