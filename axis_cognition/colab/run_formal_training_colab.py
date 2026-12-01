"""Cloud formal S1 -> S2 training & G1-G6 evaluation runner for Google Colab.

Strictly requires BOTH `--mode formal` AND `--confirm-formal-training` to execute.
Never run locally for formal training; use `--dry-run` to validate arguments/paths safely.
"""
import argparse
import gzip
import json
import math
from pathlib import Path
import time
import torch

from axis_cognition.contracts import VersionManifest
from axis_cognition.downstream_adapters import (
    ConstructionShadowAdapter,
    CoordinatorShadowAdapter,
    DuelCBShadowAdapter,
)
from axis_cognition.evaluation import (
    _matched_ranks,
    evaluate_g1_hard_rules,
    evaluate_g2_counterfactuals,
    evaluate_g3_g4_g5,
    evaluate_g6_engineering,
)
from axis_cognition.facts_and_index import (
    CardFactStore,
    CooccurrencePriorIndex,
    PredicateInvertedIndex,
)
from axis_cognition.losses_and_training import FormalTrainingGuardError, train_stage
from axis_cognition.models import (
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


def _sigmoid(x: float) -> float:
    x_clamped = max(-30.0, min(30.0, float(x)))
    return 1.0 / (1.0 + math.exp(-x_clamped))


def _suppress_redundant_subsets(emitted_items: list[dict]) -> list[dict]:
    """Filter out strict 2-card / near-duplicate subsets already covered by a larger emitted axis."""
    if len(emitted_items) <= 1:
        return emitted_items
    kept = []
    mem_sets = [frozenset(ci.get("members") or ()) for ci in emitted_items]
    for i, ci in enumerate(emitted_items):
        mi = mem_sets[i]
        superseded = False
        for j, mj in enumerate(mem_sets):
            if i == j or len(mj) <= len(mi):
                continue
            if mi < mj and (len(mi) == 2 or (len(mi) / max(1, len(mj))) >= 0.78):
                superseded = True
                break
        if not superseded:
            kept.append(ci)
    return kept


def calibrate_scorer(model, plan_a, cal_rows: list[dict], store, pred, device: str) -> dict:
    """Fit post-hoc temperature + blend + emission/top-margin thresholds strictly on calibration_rows."""
    precomputed = []
    for s in cal_rows:
        sup = s.get("supervision") or {}
        if (s.get("query") or {}).get("task_mode") == "unit_evaluation":
            continue
        base = plan_a.score_sample(s)
        g = build_v132_graph_tensors(s, store, pred, device=device)
        with torch.no_grad():
            out = model.forward_sample(g)
            logits = out["cand_logits"].detach().cpu().tolist()
        by_id = dict(zip(g["cand_ids"], logits))
        cand_items = []
        for c in base["candidates"]:
            rule_bad = (
                c["completeness"]["status"] == "infeasible"
                or c["compatibility"]["status"] == "infeasible"
                or c["state_readiness"]["status"] == "infeasible"
            )
            cand_items.append({
                "candidate_id": c["candidate_id"],
                "members": set(c.get("members") or ()),
                "derived_function": c.get("derived_function"),
                "scope": c.get("scope"),
                "branch": c.get("branch"),
                "rule_bad": rule_bad,
                "rule_prob": float(c.get("probability", 0.0)),
                "logit": by_id.get(c["candidate_id"]),
            })
        targets = sup.get("targets") or []
        pos_targets = [
            t for t in targets
            if t.get("mechanism_feasibility") == "feasible"
        ]
        precomputed.append({
            "is_open_no_axis": sup.get("controlled_negative_kind") == "open_no_axis",
            "pos_targets": pos_targets,
            "candidates": cand_items,
            "scope": (s.get("query") or {}).get("scope", ""),
            "match_counts": {},
        })

    best_key = None
    best_params = {
        "temperature": 1.0,
        "rule_blend": 0.15,
        "emit_threshold": 0.55,
        "top_margin": 1.0,
    }
    best_metrics = {}

    for temp in (0.5, 1.0, 1.5, 2.0, 3.0):
        for alpha in (0.0, 0.15, 0.30, 0.50):
            for tau in (0.45, 0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80):
                for delta in (1.0, 0.40, 0.25, 0.15):
                    no_axis_tot = 0
                    no_axis_fp = 0
                    pos_tot = 0
                    pos_matched = 0
                    emitted_tot = 0
                    emitted_correct = 0
                    for item in precomputed:
                        scored = []
                        for ci in item["candidates"]:
                            if ci["rule_bad"]:
                                s_val = 0.0
                            elif ci["logit"] is not None:
                                m_prob = _sigmoid(ci["logit"] / temp)
                                s_val = (1.0 - alpha) * m_prob + alpha * ci["rule_prob"]
                            else:
                                s_val = ci["rule_prob"]
                            scored.append((s_val, ci))
                        scored.sort(key=lambda x: (-x[0], x[1]["candidate_id"]))
                        topk = scored[:10]
                        max_s = topk[0][0] if topk else 0.0
                        emitted = [
                            ci for s_val, ci in topk
                            if (not ci["rule_bad"]) and s_val >= tau and s_val >= max_s - delta
                        ]
                        emitted = _suppress_redundant_subsets(emitted)
                        if item["is_open_no_axis"]:
                            no_axis_tot += 1
                            if emitted:
                                no_axis_fp += 1
                            continue
                        if not item["pos_targets"]:
                            continue
                        selection = frozenset(ci["candidate_id"] for ci in emitted)
                        if selection not in item["match_counts"]:
                            item["match_counts"][selection] = len(_matched_ranks(emitted, item["pos_targets"], item["scope"]))
                        hits = item["match_counts"][selection]
                        pos_tot += len(item["pos_targets"])
                        emitted_tot += len(emitted)
                        pos_matched += hits
                        emitted_correct += hits

                    cal_no_axis_fpr = (no_axis_fp / no_axis_tot) if no_axis_tot else 0.0
                    cal_prec = (emitted_correct / emitted_tot) if emitted_tot else 0.0
                    cal_rec = (pos_matched / pos_tot) if pos_tot else 0.0
                    cal_f1 = (2.0 * cal_prec * cal_rec / (cal_prec + cal_rec)) if (cal_prec + cal_rec) > 0 else 0.0
                    key = (
                        1 if cal_no_axis_fpr <= 0.05 else 0,
                        1 if cal_prec >= 0.90 else 0,
                        round(cal_f1, 6),
                        round(cal_rec, 6),
                        round(-cal_no_axis_fpr, 6),
                        delta,
                    )
                    if best_key is None or key > best_key:
                        best_key = key
                        best_params = {
                            "temperature": temp,
                            "rule_blend": alpha,
                            "emit_threshold": tau,
                            "top_margin": delta,
                        }
                        best_metrics = {
                            "cal_no_axis_fpr": round(cal_no_axis_fpr, 4),
                            "cal_precision": round(cal_prec, 4),
                            "cal_recall": round(cal_rec, 4),
                            "cal_f1": round(cal_f1, 4),
                            "cal_emitted": emitted_tot,
                            "cal_correct": emitted_correct,
                            "cal_pos_targets": pos_tot,
                            "cal_no_axis_total": no_axis_tot,
                        }
    return {"params": best_params, "metrics": best_metrics}


def _make_model_scorer(model, plan_a, store, pred, device: str, calibration_params: dict | None = None):
    params = calibration_params or {
        "temperature": 1.0,
        "rule_blend": 0.30,
        "emit_threshold": 0.55,
        "top_margin": 0.0,
    }
    temp = float(params["temperature"])
    alpha = float(params["rule_blend"])
    tau = float(params["emit_threshold"])
    delta = float(params["top_margin"])

    def _score(sample: dict) -> dict:
        base = plan_a.score_sample(sample)
        if (sample.get("query") or {}).get("task_mode") == "unit_evaluation":
            return base
        g = build_v132_graph_tensors(sample, store, pred, device=device)
        with torch.no_grad():
            out = model.forward_sample(g)
            logits = out["cand_logits"].detach().cpu().tolist()
        by_id = dict(zip(g["cand_ids"], logits))
        raw_scores = {}
        for c in base["candidates"]:
            rule_bad = (
                c["completeness"]["status"] == "infeasible"
                or c["compatibility"]["status"] == "infeasible"
                or c["state_readiness"]["status"] == "infeasible"
            )
            if rule_bad:
                raw_scores[c["candidate_id"]] = -10.0
                c["probability"] = 0.0
                c["score"] = -10.0
            elif c["candidate_id"] in by_id:
                lg = by_id[c["candidate_id"]]
                m_prob = _sigmoid(lg / temp)
                s_val = (1.0 - alpha) * m_prob + alpha * float(c.get("probability", 0.0))
                raw_scores[c["candidate_id"]] = s_val
                c["model_logit"] = round(lg, 4)
                c["raw_blended_score"] = round(s_val, 4)
            else:
                raw_scores[c["candidate_id"]] = float(c.get("probability", 0.0))

        base["candidates"].sort(
            key=lambda x: (-raw_scores.get(x["candidate_id"], x.get("score", -10.0)), x["candidate_id"])
        )
        valid_scores = [
            raw_scores[c["candidate_id"]]
            for c in base["candidates"]
            if raw_scores.get(c["candidate_id"], -10.0) >= 0.0
        ]
        max_s = max(valid_scores) if valid_scores else 0.0
        prov_emitted = []
        for c in base["candidates"]:
            s_val = raw_scores.get(c["candidate_id"], -10.0)
            if s_val < 0.0:
                continue
            if s_val >= tau and s_val >= max_s - delta:
                c["probability"] = round(0.55 + 0.44 * min(1.0, max(0.0, s_val)), 4)
                prov_emitted.append(c)
            else:
                ratio = min(1.0, max(0.0, s_val / max(tau, 1e-6)))
                c["probability"] = round(0.01 + 0.44 * ratio, 4)
            c["score"] = round(s_val, 4)

        kept_ids = {c["candidate_id"] for c in _suppress_redundant_subsets(prov_emitted)}
        for c in prov_emitted:
            if c["candidate_id"] not in kept_ids:
                c["probability"] = 0.44
                c["suppressed_subset"] = True
        return base

    return _score


def run_formal_pipeline(
    *,
    dataset_dir: Path,
    db_dir: Path,
    s1_config_path: Path,
    s2_config_path: Path,
    out_dir: Path,
    arches: list[str],
    device: str,
    confirm_formal_training: bool,
    warm_start_s2: bool = True,
) -> dict:
    if not confirm_formal_training:
        raise FormalTrainingGuardError(
            "REFUSED: Formal cloud training requires explicit --mode formal --confirm-formal-training."
        )

    s1_cfg = json.loads(Path(s1_config_path).read_text("utf-8"))
    s2_cfg = json.loads(Path(s2_config_path).read_text("utf-8"))
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if device == "auto":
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
    cal_rows = _load_jsonl_gz(dataset_dir / "calibration/calibration-00000.jsonl.gz")

    g1_rows = _load_jsonl(dataset_dir / "test/g1_hard_rules.jsonl")
    g2_rows = _load_jsonl(dataset_dir / "test/g2_counterfactual_rejection.jsonl")
    g3_g4_rows = _load_jsonl(dataset_dir / "test/g3_g4_open_discovery.jsonl")
    cd_rows = _load_jsonl(dataset_dir / "test/g4_cross_deck_compatibility.jsonl")
    g5_rows = _load_jsonl(dataset_dir / "test/g5_generalization_challenge.jsonl")

    print(
        f"[formal_colab] Device={device} | train={len(train_rows)} dev={len(dev_rows)} "
        f"| arches={arches} | warm_start_s2={warm_start_s2}",
        flush=True,
    )

    # 1. Plan A cold-cache baseline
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
    print(f"[formal_colab] Plan A done in {plan_a_ms}ms | G1={g1_rep['passed']} G2={g2_a['accuracy']}", flush=True)

    # 2. Formal S1 -> S2 training per architecture
    train_reports = {}
    neural_evals = {}
    ckpt_reload_checks = {}
    peak_vram_mb = 0.0

    for arch in arches:
        hidden_dim = int(s1_cfg.get("hidden_dim", 96)) if arch == "plan_c_residual_inductive" else 64
        num_layers = int(s1_cfg.get("num_layers", 3))
        print(f"[formal_colab] Starting S1 formal training: arch={arch} hidden_dim={hidden_dim}", flush=True)
        s1_rep = train_stage(
            stage="s1",
            arch=arch,
            train_samples=train_rows,
            dev_samples=dev_rows,
            store=store,
            predicate_index=pred,
            out_dir=out_dir,
            mode="formal",
            confirm_formal_training=True,
            epochs=int(s1_cfg.get("epochs", 20)),
            max_batches_per_epoch=s1_cfg.get("max_batches_per_epoch", None),
            hidden_dim=hidden_dim,
            num_layers=num_layers,
            lr=float(s1_cfg.get("lr", 1e-3)),
            weight_decay=float(s1_cfg.get("weight_decay", 1e-4)),
            seed=int(s1_cfg.get("seed", 20261124)),
            device=device,
            max_vram_gb=float(s1_cfg.get("max_vram_gb", 7.0)),
        )
        print(
            f"[formal_colab] S1 done ({arch}): best_dev_loss={s1_rep['best_dev_loss']} "
            f"wall={s1_rep['resource_ledger']['wall_seconds']}s",
            flush=True,
        )

        s2_init = Path(s1_rep["checkpoint_path"]) if warm_start_s2 else None
        print(f"[formal_colab] Starting S2 formal training: arch={arch} init={s2_init}", flush=True)
        s2_rep = train_stage(
            stage="s2",
            arch=arch,
            train_samples=train_rows,
            dev_samples=dev_rows,
            store=store,
            predicate_index=pred,
            out_dir=out_dir,
            mode="formal",
            confirm_formal_training=True,
            epochs=int(s2_cfg.get("epochs", 25)),
            max_batches_per_epoch=s2_cfg.get("max_batches_per_epoch", None),
            hidden_dim=hidden_dim,
            num_layers=num_layers,
            lr=float(s2_cfg.get("lr", 8e-4)),
            weight_decay=float(s2_cfg.get("weight_decay", 1e-4)),
            seed=int(s2_cfg.get("seed", 20261124)),
            device=device,
            max_vram_gb=float(s2_cfg.get("max_vram_gb", 7.0)),
            init_checkpoint=s2_init,
        )
        print(
            f"[formal_colab] S2 done ({arch}): best_dev_loss={s2_rep['best_dev_loss']} "
            f"wall={s2_rep['resource_ledger']['wall_seconds']}s",
            flush=True,
        )

        train_reports[arch] = {"s1": s1_rep, "s2": s2_rep}
        peak_vram_mb = max(
            peak_vram_mb,
            s1_rep["resource_ledger"]["peak_vram_mb"],
            s2_rep["resource_ledger"]["peak_vram_mb"],
        )

        ckpt = torch.load(s2_rep["checkpoint_path"], map_location=device, weights_only=False)
        if arch == "plan_b_fixed_2hop":
            model = FixedTwoHopGNN(hidden_dim=ckpt["hidden_dim"], seed=ckpt["seed"]).to(device)
        else:
            model = ResidualInductiveGraphEncoder(
                ModelArchConfig(
                    arch=arch,
                    hidden_dim=ckpt["hidden_dim"],
                    num_layers=ckpt["num_layers"],
                    seed=ckpt["seed"],
                )
            ).to(device)
        model.load_state_dict(ckpt["model_state_dict"], strict=True)
        model.eval()

        g0 = build_v132_graph_tensors(dev_rows[0], store, pred, device=device)
        with torch.no_grad():
            p1 = model.forward_sample(g0)["cand_logits"].detach().cpu()
            p2 = model.forward_sample(g0)["cand_logits"].detach().cpu()
        ckpt_reload_checks[arch] = {
            "loaded": True,
            "deterministic_max_diff": float((p1 - p2).abs().max().item()) if p1.numel() else 0.0,
        }

        cal_info = calibrate_scorer(model, plan_a, cal_rows, store, pred, device)
        (out_dir / f"s2_{arch}_calibration.json").write_text(
            json.dumps(cal_info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(
            f"[formal_colab] Calibrated ({arch}): params={cal_info['params']} metrics={cal_info['metrics']}",
            flush=True,
        )

        scorer = _make_model_scorer(model, plan_a, store, pred, device, calibration_params=cal_info["params"])
        t_m0 = time.perf_counter()
        g2_m = evaluate_g2_counterfactuals(g2_rows, scorer)
        g345_m = evaluate_g3_g4_g5(
            open_samples=g3_g4_rows,
            cross_deck_samples=cd_rows,
            g5_samples=g5_rows,
            score_fn=scorer,
            store=store,
        )
        neural_evals[arch] = {
            "elapsed_ms": round((time.perf_counter() - t_m0) * 1000, 2),
            "calibration": cal_info,
            "G2": g2_m,
            "G3_G4_G5": g345_m,
        }
        print(
            f"[formal_colab] Eval done ({arch}): G2_acc={g2_m['accuracy']} "
            f"G3_R@10={g345_m['G3_open_discovery']['recall_at_10']} "
            f"G5_R@10={g345_m['G5_basic_generalization']['recall_at_10']}",
            flush=True,
        )

    # 3. G6 Engineering gate check
    manifest = VersionManifest(
        manifest_id="formal-colab-v1.3.2",
        code_version="1.3.2",
        base_model_sha256="colab_formal_s2",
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
    coord.publish(VersionManifest(**{**manifest.to_dict(), "manifest_id": "formal-colab-v1.3.2-next"}))
    rb = coord.rollback()
    adapter_ok = (
        c_out["shadow_only"]
        and d_out["shadow_only"]
        and rb["active_manifest_id"] == manifest.manifest_id
    )

    g6_rep = evaluate_g6_engineering(
        peak_vram_mb=peak_vram_mb,
        asset_total_gb=16.0,
        p95_latency_ms=plan_a_ms,
        adapter_and_rollback_ok=adapter_ok,
    )

    table_6_3 = {
        "plan_a_cold_cache_g3_recall": g345_a["G3_open_discovery"]["recall_at_10"],
        "plan_a_cold_cache_g5_recall": g345_a["G5_basic_generalization"]["recall_at_10"],
    }
    for arch in arches:
        table_6_3[f"{arch}_g3_recall"] = neural_evals[arch]["G3_G4_G5"]["G3_open_discovery"]["recall_at_10"]
        table_6_3[f"{arch}_g5_recall"] = neural_evals[arch]["G3_G4_G5"]["G5_basic_generalization"]["recall_at_10"]

    final_report = {
        "schema_version": "1.3.2",
        "run_type": "FORMAL_CLOUD_TRAINING",
        "formal_training_started": True,
        "device": device,
        "arches": arches,
        "warm_start_s2": warm_start_s2,
        "plan_a_cold_cache": {
            "elapsed_ms": plan_a_ms,
            "G1": g1_rep,
            "G2": g2_a,
            "G3_G4_G5": g345_a,
        },
        "formal_training_runs": train_reports,
        "checkpoint_reload_checks": ckpt_reload_checks,
        "formal_evaluations": neural_evals,
        "G6_engineering": g6_rep,
        "table_6_3_separation_summary": table_6_3,
    }
    report_path = out_dir / "formal_training_report.json"
    report_path.write_text(json.dumps(final_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[formal_colab] Wrote report: {report_path}", flush=True)
    return final_report


def main():
    parser = argparse.ArgumentParser(description="Axis Cognition v1.3.2 Formal Cloud Trainer (Colab)")
    parser.add_argument("--dataset-dir", default="datasets/v1.3.2")
    parser.add_argument("--db-dir", default="resources/databases")
    parser.add_argument("--s1-config", default="axis_cognition/configs/colab_s1_formal.v1.3.2.json")
    parser.add_argument("--s2-config", default="axis_cognition/configs/colab_s2_formal.v1.3.2.json")
    parser.add_argument("--out-dir", default="/content/formal_runs")
    parser.add_argument(
        "--arch",
        choices=["all", "plan_b_fixed_2hop", "plan_c_residual_inductive"],
        default="all",
    )
    parser.add_argument("--device", default="auto")
    parser.add_argument("--no-warm-start-s2", action="store_true")
    parser.add_argument("--mode", choices=["formal"], default="formal")
    parser.add_argument("--confirm-formal-training", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="Validate inputs & configs without training")
    args = parser.parse_args()

    arches = (
        ["plan_b_fixed_2hop", "plan_c_residual_inductive"]
        if args.arch == "all"
        else [args.arch]
    )
    dataset_dir = Path(args.dataset_dir)
    db_dir = Path(args.db_dir)
    s1_cfg_path = Path(args.s1_config)
    s2_cfg_path = Path(args.s2_config)

    if args.dry_run:
        required = [
            dataset_dir / "dev/dev-00000.jsonl.gz",
            dataset_dir / "indexes/cooccurrence_index.json",
            dataset_dir / "test/g1_hard_rules.jsonl",
            db_dir / "cards.cdb",
            db_dir / "effect-blocks-v1.sqlite3",
            db_dir / "lflist.conf",
            s1_cfg_path,
            s2_cfg_path,
        ]
        missing = [str(p) for p in required if not p.exists()]
        summary = {
            "dry_run": True,
            "formal_training_started": False,
            "arches": arches,
            "warm_start_s2": not args.no_warm_start_s2,
            "s1_config": json.loads(s1_cfg_path.read_text("utf-8")) if s1_cfg_path.exists() else None,
            "s2_config": json.loads(s2_cfg_path.read_text("utf-8")) if s2_cfg_path.exists() else None,
            "missing_paths": missing,
            "ready": len(missing) == 0,
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        if missing:
            raise SystemExit(1)
        return

    if not args.confirm_formal_training:
        raise SystemExit(
            "REFUSED: --mode formal requires explicit --confirm-formal-training flag (never auto-launch)."
        )

    rep = run_formal_pipeline(
        dataset_dir=dataset_dir,
        db_dir=db_dir,
        s1_config_path=s1_cfg_path,
        s2_config_path=s2_cfg_path,
        out_dir=Path(args.out_dir),
        arches=arches,
        device=args.device,
        confirm_formal_training=True,
        warm_start_s2=not args.no_warm_start_s2,
    )
    print(json.dumps({
        "run_type": rep["run_type"],
        "device": rep["device"],
        "table_6_3_separation_summary": rep["table_6_3_separation_summary"],
        "peak_vram_mb": rep["G6_engineering"]["peak_vram_mb"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
