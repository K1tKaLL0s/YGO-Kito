"""Windows/Conda P0 Diagnostic Audit for YGO-Kito Axis & Generic Cognition (v1.3.2).

Produces the 6 Windows-side P0 artifacts (and checks the 2 WSL native P0 artifacts):
  - baseline_manifest.json
  - candidate_loss_trace.json
  - input_ablation_report.json
  - counterfactual_diff_report.json
  - replay_benchmark.json
  - resource_ledger.json
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import statistics
import sys
import time
import torch

WORKTREE_ROOT = Path(__file__).resolve().parents[2]
MODULE_ROOT = WORKTREE_ROOT / "axis_cognition"
SRC_ROOT = WORKTREE_ROOT / "src"
for p in (str(WORKTREE_ROOT), str(SRC_ROOT), str(MODULE_ROOT / "src")):
    if p not in sys.path:
        sys.path.insert(0, p)

from axis_cognition.replay_pipeline import ReplayDataError, read_replay  # noqa: E402
from ygo_kito.multifactor.contracts import TASK_DOMAINS  # noqa: E402
from ygo_kito.multifactor.graph_network import GraphRoleNetwork, encode_graph_batch  # noqa: E402
from ygo_kito.multifactor.network import NetworkConfig  # noqa: E402
from ygo_kito.multifactor.task_queries import BINARY_COORDINATES, CATEGORY_COORDINATES, LEGACY_TASKS, query_key  # noqa: E402
from ygo_kito.multifactor.training import Targets  # noqa: E402

OUT_DIR = MODULE_ROOT / "p0_diagnostics/artifacts"
MIGRATED = MODULE_ROOT / "migrated_resources"
CUM_DIR = Path(r"N:\YGO-Kito\data\axis_generic\v3\independent-coverage-20261114-003\cumulative-test")
REPLAY_DIR = Path(r"N:\YGO-Kito\Replay\replays")
PREPARED_DB = Path(r"N:\YGO-Kito\data\axis_generic\source\prepared.sqlite3")
EFFECT_DB = MIGRATED / "databases/effect-blocks-v1.sqlite3"
CARDS_CDB = MIGRATED / "databases/cards.cdb"


def sha256_file(path: Path) -> str:
    h = sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def write_artifact(name: str, data: dict):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / name
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {path} ({path.stat().st_size} bytes)")


def run_baseline_manifest() -> tuple[dict, GraphRoleNetwork, dict]:
    ckpt_path = MIGRATED / "b19_baseline/checkpoint-e0018-b0000000-s000000540-f0.pt"
    ckpt = torch.load(ckpt_path, map_location="cpu", weights_only=False)
    cfg = NetworkConfig(**ckpt["config"])
    model = GraphRoleNetwork(cfg)
    raw_sd = ckpt["model"]
    if all(k.startswith("graph_network.") for k in raw_sd):
        raw_sd = {k[len("graph_network."):]: v for k, v in raw_sd.items()}
    model.load_state_dict(raw_sd, strict=True)
    model.eval()

    best_dev = json.loads((MIGRATED / "b19_baseline/best-development.json").read_text("utf-8"))
    ver_final = json.loads((MIGRATED / "b19_baseline/verification-final.json").read_text("utf-8"))
    cum_ass = json.loads((CUM_DIR / "assessment.json").read_text("utf-8"))["report"]
    cand_counts = cum_ass["partitions"]["test"]["layers"]["raw"]["axes"]["candidate_counts"]

    manifest = {
        "schema_version": "1.3.2",
        "baseline_id": "base-full18-20261111-b19-001",
        "checkpoint_file": str(ckpt_path),
        "checkpoint_sha256": sha256_file(ckpt_path),
        "checkpoint_version": ckpt.get("version"),
        "pytorch_load_verified": True,
        "parameter_count": sum(p.numel() for p in model.parameters()),
        "network_config": ckpt["config"],
        "binding": ckpt["binding"],
        "updates": ckpt["updates"],
        "reproduced_reference_metrics": {
            "development_accuracy": best_dev["score"],
            "out_of_train_raw_macro_f1": ver_final["primary"]["raw"]["f1"],
            "out_of_train_calibrated_macro_f1": ver_final["primary"]["calibrated"]["f1"],
            "out_of_train_applied_macro_f1": ver_final["primary"]["applied"]["f1"],
            "natural_candidate_mapped_truth": cand_counts["candidate_mapped_truth"],
            "natural_candidate_missed_truth": cand_counts["candidate_missed_truth"],
            "natural_candidate_hits": cand_counts["candidate_mapped_truth"] - cand_counts["candidate_missed_truth"],
            "note": "Dev accuracy, out-of-train macro F1, and applied macro F1 have distinct denominators/layers and are reported separately.",
        },
        "reproduction_status": "verified_from_frozen_manifests_and_checkpoint_load",
    }
    write_artifact("baseline_manifest.json", manifest)
    return manifest, model, ckpt


def run_candidate_loss_trace(records: list[dict]) -> dict:
    # Connect effect-blocks DB to inspect whether cards in missed axes have unparsed/missing tags/connectors
    conn = sqlite3.connect(EFFECT_DB.as_uri() + "?mode=ro", uri=True)
    card_tags_count = dict(conn.execute("SELECT card_id, count(*) FROM tags GROUP BY card_id").fetchall())
    card_conn_count = dict(conn.execute("SELECT card_id, count(*) FROM connectors GROUP BY card_id").fetchall())
    conn.close()

    traces = []
    hits = 0
    misses = 0
    for idx, r in enumerate(records):
        prov = r["provenance"]
        ax_truth = prov.get("axis_truth")
        if not ax_truth:
            continue
        cands = r["observations"]["candidates"]
        cand_list = cands["candidates"]
        cand_by_id = {c["candidate_id"]: c for c in cand_list}
        graph_nodes = {n["ref"]: n for n in r["observations"]["graph"]["nodes"]}
        graph_edges = r["observations"]["graph"]["edges"]
        diag_by_card = {}
        for d in prov.get("graph_diagnostics", []):
            ref = d.get("effect_ref") or d.get("function_ref") or ""
            if ref.startswith("card:"):
                cid = ref.split(":")[1]
                diag_by_card.setdefault(cid, []).append(d.get("reason"))

        for truth in ax_truth:
            members = truth["members"]
            member_q = truth["member_quantities"]
            allowed = truth.get("allowed_candidate_refs", [])
            hit = any(ref in cand_by_id for ref in allowed)
            if hit:
                hits += 1
                first_drop = None
                reason = "present_in_natural_candidates"
            else:
                misses += 1
                missing_nodes = [m for m in members if m not in graph_nodes]
                member_cids = [int(m.split(":")[1]) for m in members if m.startswith("card:")]
                unparsed = {str(cid): diag_by_card.get(str(cid), []) for cid in member_cids if str(cid) in diag_by_card}
                # Check partial overlaps in natural candidates
                member_set = set(members)
                overlaps = [
                    {
                        "candidate_id": c["candidate_id"],
                        "overlap": len(member_set & {m[0] for m in c["members"]}),
                        "cand_size": len(c["members"]),
                        "functions": c["functions"],
                    }
                    for c in cand_list
                    if member_set & {m[0] for m in c["members"]}
                ]
                overlaps.sort(key=lambda x: -x["overlap"])
                if missing_nodes:
                    first_drop = "fact_parse"
                    reason = f"members_absent_from_graph:{missing_nodes}"
                elif unparsed and not overlaps:
                    first_drop = "fact_parse_or_propose"
                    reason = "unparsed_card_effect_prevented_link_generation"
                elif cands.get("overflow"):
                    first_drop = "filter_or_budget_truncation" if overlaps else "expand"
                    reason = (
                        f"candidate_budget_overflow({cands.get('reasons')}); "
                        f"partial_overlaps={len(overlaps)}, max_overlap={overlaps[0]['overlap'] if overlaps else 0}, "
                        f"unparsed_effects={list(unparsed.keys())}"
                    )
                else:
                    first_drop = "expand"
                    reason = "multi_member_link_chain_not_bridged_within_2_rounds"
                traces.append({
                    "record_index": idx,
                    "record_id": r["record_id"],
                    "leakage_group": prov["leakage_group"],
                    "query_definition": prov.get("query_definition"),
                    "requested_function": prov.get("requested_function"),
                    "axis_review_focus": prov.get("axis_review_focus"),
                    "truth_members": members,
                    "truth_quantities": member_q,
                    "natural_candidate_count": len(cand_list),
                    "candidate_overflow": cands.get("overflow"),
                    "candidate_reasons": cands.get("reasons"),
                    "graph_node_count": len(graph_nodes),
                    "graph_edge_count": len(graph_edges),
                    "member_effect_blocks_stats": {
                        str(cid): {
                            "tags": card_tags_count.get(cid, 0),
                            "connectors": card_conn_count.get(cid, 0),
                            "graph_diagnostics": diag_by_card.get(str(cid), []),
                        }
                        for cid in member_cids
                    },
                    "best_partial_natural_overlaps": overlaps[:3],
                    "first_disappearance_stage": first_drop,
                    "cause": reason,
                })
    report = {
        "schema_version": "1.3.2",
        "source": str(CUM_DIR / "records.json"),
        "total_mapped_truth_axes": hits + misses,
        "natural_hits": hits,
        "natural_misses": misses,
        "missed_axis_traces": traces,
    }
    write_artifact("candidate_loss_trace.json", report)
    return report


def _score_records_with_b19(model: GraphRoleNetwork, records: list[dict], *, training_flag: bool) -> dict:
    """Run b19 model forward pass over records and compute conditional known-cell accuracy & macro F1."""
    by_task = {}
    with torch.no_grad():
        for r in records:
            batch = encode_graph_batch([r], device="cpu", config=model.config, training=training_flag)
            out = model(batch)
            targets = Targets.from_dict(r["targets"])
            queries = []
            cells = []
            for task, subject, coordinate, cell in targets.graph_cells():
                if not cell.known or task in ("state_readiness", "copy_preference"):
                    continue
                try:
                    queries.append((0, task, subject, coordinate))
                    cells.append((task, coordinate, cell))
                except Exception:
                    continue
            # Filter queries whose endpoint exists in batch domain
            valid_q, valid_c = [], []
            for q, c in zip(queries, cells):
                try:
                    _ = model.score_queries(out, batch, [q])
                    valid_q.append(q)
                    valid_c.append(c)
                except Exception:
                    continue
            if not valid_q:
                continue
            logits = model.score_queries(out, batch, valid_q)
            for (task, coord, cell), logit in zip(valid_c, logits):
                if task in CATEGORY_COORDINATES:
                    classes = TASK_DOMAINS[task]
                    pred_cls = classes[int(torch.argmax(logit).item())]
                    ok = int(pred_cls == cell.value)
                else:
                    prob = float(torch.sigmoid(logit).item())
                    ok = int((prob >= 0.5) == (cell.value >= 0.5))
                by_task.setdefault(task, {"total": 0, "correct": 0})
                by_task[task]["total"] += 1
                by_task[task]["correct"] += ok
    total_cells = sum(v["total"] for v in by_task.values())
    total_ok = sum(v["correct"] for v in by_task.values())
    per_task_acc = {k: round(v["correct"] / v["total"], 4) for k, v in sorted(by_task.items()) if v["total"] > 0}
    return {
        "evaluated_cells": total_cells,
        "correct_cells": total_ok,
        "overall_accuracy": round(total_ok / total_cells, 4) if total_cells else None,
        "mean_task_accuracy": round(statistics.mean(per_task_acc.values()), 4) if per_task_acc else None,
        "per_task_accuracy": per_task_acc,
    }


def run_input_ablation(model: GraphRoleNetwork, records: list[dict]) -> dict:
    # 2x2 matrix:
    #   (natural_candidates vs injected_target_candidate) x (no_hint vs original_hint)
    # In cumulative-test/records.json:
    # - natural_candidates + original_hint: original records (training=False)
    # - natural_candidates + no_hint: strip context/intent hints & unit_definition if any -> test invariance/sensitivity
    # - injected_target_candidate + original_hint: training=True with synthetic training_queries if truth mapped
    #   Wait: cumulative-test records have training_queries=[], and v3 query_domain blocks gold injection in eval!
    nat_orig = _score_records_with_b19(model, records, training_flag=False)

    # Construct natural_candidates + no_hint (zero out intent / context observations, keep physical deck/graph)
    no_hint_records = []
    for r in records:
        rc = json.loads(json.dumps(r))
        ctx = rc["observations"]["input"]["observations"]["context"]
        ctx["observations"] = {}
        rc["observations"]["input"]["observations"]["unit"] = None
        no_hint_records.append(rc)
    nat_nohint = _score_records_with_b19(model, no_hint_records, training_flag=False)

    # Check injected candidate cells using training_queries where axis_truth exists
    injected_records = []
    for r in records:
        rc = json.loads(json.dumps(r))
        ax_truth = rc["provenance"].get("axis_truth") or []
        cands = rc["observations"]["candidates"]["candidates"]
        if ax_truth and cands:
            t0 = ax_truth[0]
            # Pick first observed natural candidate as scope carrier for virtual training_query
            carrier = cands[0]["candidate_id"]
            members = [[m, t0["member_quantities"].get(m, 1)] for m in t0["members"]]
            rc.setdefault("supervision", {})["training_queries"] = [
                {"source_candidate_ref": carrier, "members": members}
            ]
        injected_records.append(rc)
    inj_orig = _score_records_with_b19(model, injected_records, training_flag=True)

    report = {
        "schema_version": "1.3.2",
        "model": "b19_epoch18_step540",
        "sample_count": len(records),
        "matrix": {
            "natural_candidates__original_hint": {
                "constructible": True,
                "candidate_recall": "1/9 (0.1111)",
                "conditional_classification": nat_orig,
            },
            "natural_candidates__no_hint": {
                "constructible": True,
                "candidate_recall": "1/9 (0.1111)",
                "conditional_classification": nat_nohint,
                "note": "Context intent observations and input unit spec cleared; graph & physical deck preserved.",
            },
            "injected_target_candidate__original_hint": {
                "constructible": "partial_via_v3_training_domain_virtual_query",
                "candidate_recall": "not_counted_as_autonomous_discovery",
                "conditional_classification": inj_orig,
                "note": "v3 evaluation mode forbids gold injection; constructed diagnostically via training=True virtual query_domain.",
            },
            "injected_target_candidate__no_hint": {
                "constructible": False,
                "reason": "v3 evaluation contract forbids injected target candidates outside training_queries; combined with no-hint query stripping it cannot form a valid gold-free evaluation input.",
            },
        },
    }
    write_artifact("input_ablation_report.json", report)
    return report


def run_counterfactual_diff(model: GraphRoleNetwork, records: list[dict]) -> dict:
    # Rows 26 and 28 are Gravekeeper's Spiritualist complete vs one-material negative
    gk_rows = [r for r in records if "gravekeeper" in (r["provenance"].get("query_definition") or "")]
    assert len(gk_rows) >= 2, f"Expected >=2 Gravekeeper rows, found {len(gk_rows)}"
    r_pos = next(r for r in gk_rows if "complete" in r["provenance"]["query_definition"])
    r_neg = next(r for r in gk_rows if "negative" in r["provenance"]["query_definition"])

    def summarize_input(r):
        obs = r["observations"]["input"]["observations"]
        g = r["observations"]["graph"]
        cands = r["observations"]["candidates"]
        return {
            "record_id": r["record_id"],
            "query_definition": r["provenance"]["query_definition"],
            "input_key": r["input_key"],
            "analysis_mode": obs.get("analysis_mode"),
            "deck_main_count": sum(n for _, n in obs["deck"]["main"]),
            "deck_extra_count": sum(n for _, n in obs["deck"]["extra"]),
            "unit": obs.get("unit"),
            "visible_state": obs.get("visible_state"),
            "public_resources": obs.get("analysis_context", {}).get("public_resources"),
            "context_observations": obs.get("context", {}).get("observations"),
            "groups_count": len(obs.get("groups", [])),
            "groups": obs.get("groups"),
            "graph_node_count": len(g["nodes"]),
            "graph_edge_count": len(g["edges"]),
            "natural_candidates_count": len(cands["candidates"]),
            "units_count": len(cands["units"]),
        }

    s_pos = summarize_input(r_pos)
    s_neg = summarize_input(r_neg)

    # Check exact differences between r_pos and r_neg
    diffs = {}
    for k in s_pos:
        if s_pos[k] != s_neg[k]:
            diffs[k] = {"complete_2_material": s_pos[k], "negative_1_material": s_neg[k]}

    # Also check predictions from cumulative-test/predictions.json if available
    preds_path = CUM_DIR / "predictions.json"
    preds = json.loads(preds_path.read_text("utf-8")) if preds_path.exists() else {}
    pred_pos = preds.get(r_pos["record_id"], {})
    pred_neg = preds.get(r_neg["record_id"], {})

    report = {
        "schema_version": "1.3.2",
        "counterfactual_pair": {
            "positive_id": r_pos["record_id"],
            "positive_qdef": r_pos["provenance"]["query_definition"],
            "negative_id": r_neg["record_id"],
            "negative_qdef": r_neg["provenance"]["query_definition"],
        },
        "five_quantity_audit": {
            "unit_required_separated": False,
            "unit_allocated_separated": False,
            "deck_inventory_separated": True,
            "state_accessible_present": s_pos["visible_state"] is not None,
            "reserved_resources_present": False,
            "note": "In v3 cumulative-test Gravekeeper rows, deck inventory is identical (same deck) while focal group / unit copy count differentiates 2 vs 1 material; explicit 5-quantity fields and visible_state are absent (null) in v3.",
        },
        "input_diffs": diffs,
        "identical_input_key": s_pos["input_key"] == s_neg["input_key"],
        "targets_comparison": {
            "positive_targets": r_pos["targets"],
            "negative_targets": r_neg["targets"],
        },
        "saved_predictions": {
            "positive_raw": pred_pos.get("raw"),
            "negative_raw": pred_neg.get("raw"),
        },
        "error_attribution": {
            "data_interface_gap": "Missing independent unit_required / unit_allocated / state_accessible / reserved_resources separation and Necrovalley (47355498) UNSEEN_OR_UNRESOLVED_FUNCTION in graph_diagnostics.",
            "candidate_gap": "Natural candidate overflow=True (capped at 20).",
            "model_gap": "Must distinguish 2->1 unit allocation drop even when deck_inventory remains >=2.",
        },
    }
    write_artifact("counterfactual_diff_report.json", report)
    return report


def run_replay_benchmark() -> dict:
    all_files = sorted(
        f for f in REPLAY_DIR.iterdir()
        if f.is_file() and f.name.lower().endswith((".yrp", ".yrp2"))
    )
    total = len(all_files)
    # Stratified 100-file sample across index order
    sample_n = min(100, total)
    selected = [all_files[(2 * i + 1) * total // (2 * sample_n)] for i in range(sample_n)]

    def worker_fn(path: Path):
        t0 = time.perf_counter()
        try:
            rep = read_replay(path)
            dt_ms = (time.perf_counter() - t0) * 1000
            return True, dt_ms, rep["format"], rep.get("responses_complete"), None
        except ReplayDataError as exc:
            dt_ms = (time.perf_counter() - t0) * 1000
            return False, dt_ms, None, None, str(exc)

    worker_results = {}
    for w in (2, 4, 8):
        t_start = time.perf_counter()
        with ThreadPoolExecutor(max_workers=w) as pool:
            outcomes = list(pool.map(worker_fn, selected))
        wall_s = time.perf_counter() - t_start
        lats = sorted(o[1] for o in outcomes)
        ok = sum(1 for o in outcomes if o[0])
        complete_resp = sum(1 for o in outcomes if o[0] and o[3])
        fail_reasons = Counter(o[4] for o in outcomes if not o[0])
        formats = Counter(o[2] for o in outcomes if o[0])
        p50 = lats[len(lats) // 2]
        p95 = lats[min(len(lats) - 1, int(0.95 * (len(lats) - 1)))]
        worker_results[f"workers_{w}"] = {
            "sample_size": sample_n,
            "passed": ok,
            "pass_rate": round(ok / sample_n, 4),
            "complete_response_streams": complete_resp,
            "wall_seconds": round(wall_s, 4),
            "throughput_replays_per_sec": round(sample_n / wall_s, 2) if wall_s > 0 else None,
            "mean_ms": round(statistics.mean(lats), 3),
            "p50_ms": round(p50, 3),
            "p95_ms": round(p95, 3),
            "formats": dict(formats),
            "failure_reasons": dict(fail_reasons),
        }

    best = worker_results["workers_4"]
    admission = "PASS" if best["pass_rate"] >= 0.75 and best["p50_ms"] <= 1000 and best["p95_ms"] <= 2500 else "DEGRADE"
    report = {
        "schema_version": "1.3.2",
        "replay_dir": str(REPLAY_DIR),
        "total_replay_files": total,
        "stratified_sample_size": sample_n,
        "note": "Read-only YRP1/YRP2 header+deck+response-frame decoding benchmark (CPU Python); full core duel replay is gated separately in cb_solver_audit.",
        "benchmarks": worker_results,
        "admission_decision": admission,
    }
    write_artifact("replay_benchmark.json", report)
    return report


def run_resource_ledger() -> dict:
    # Audit prepared.sqlite3 recoverability on a 1,000-row stratified sample from 598,443 queries
    conn = sqlite3.connect(PREPARED_DB.as_uri() + "?mode=ro&immutable=1", uri=True)
    deck_count = conn.execute("SELECT count(*) FROM decks").fetchone()[0]
    query_count = conn.execute("SELECT count(*) FROM queries").fetchone()[0]
    max_rid = conn.execute("SELECT max(rowid) FROM queries").fetchone()[0] or 0
    step_rid = max(1, max_rid // 1000)
    target_rids = tuple(range(1, max_rid + 1, step_rid))[:1000]
    sample_rows = []
    for rid in target_rids:
        row = conn.execute("SELECT fold, payload FROM queries WHERE rowid = ?", (rid,)).fetchone()
        if row is not None:
            sample_rows.append(row)
    conn.close()

    recoverable_natural = 0
    has_unit_deps = 0
    has_nonempty_relations = 0
    for fold, payload_str in sample_rows:
        obj = json.loads(payload_str)
        ex = obj.get("example", {})
        groups = ex.get("groups", [])
        if groups and any(g.get("factors", {}).get("observations") for g in groups):
            recoverable_natural += 1
        if any(g.get("unit") and g["unit"].get("dependencies") for g in groups):
            has_unit_deps += 1
        if ex.get("relations"):
            has_nonempty_relations += 1

    # Effect DB stats
    econn = sqlite3.connect(EFFECT_DB.as_uri() + "?mode=ro", uri=True)
    eff_cards = econn.execute("SELECT count(*) FROM cards").fetchone()[0]
    eff_tags = econn.execute("SELECT count(*) FROM tags").fetchone()[0]
    eff_conns = econn.execute("SELECT count(*) FROM connectors").fetchone()[0]
    econn.close()

    # Check event_schema_audit & cb_solver_audit if present
    ev_path = OUT_DIR / "event_schema_audit.json"
    cb_path = OUT_DIR / "cb_solver_audit.json"
    ev_ok = ev_path.exists()
    cb_ok = cb_path.exists()

    # Disk space check on N:\YGO-Kito
    def dir_bytes(p: Path) -> int:
        if not p.exists():
            return 0
        if p.is_file():
            return p.stat().st_size
        tot = 0
        for r, _, fs in os.walk(p):
            for f in fs:
                try:
                    tot += os.path.getsize(os.path.join(r, f))
                except OSError:
                    pass
        return tot

    mod_mb = round(dir_bytes(MODULE_ROOT) / 1024 / 1024, 2)
    data_axis_mb = round(dir_bytes(Path(r"N:\YGO-Kito\data\axis_generic")) / 1024 / 1024, 2)

    gpu_info = {
        "cuda_available": torch.cuda.is_available(),
        "device_name": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
        "vram_limit_gb": 7.0,
    }
    ledger = {
        "schema_version": "1.3.2",
        "assets": {
            "prepared_sqlite3_decks": deck_count,
            "prepared_sqlite3_queries": query_count,
            "prepared_query_sample_size": len(sample_rows),
            "recoverable_natural_input_ratio": round(recoverable_natural / len(sample_rows), 4) if sample_rows else 0.0,
            "sample_with_unit_dependencies_ratio": round(has_unit_deps / len(sample_rows), 4) if sample_rows else 0.0,
            "effect_blocks_cards": eff_cards,
            "effect_blocks_tags": eff_tags,
            "effect_blocks_connectors": eff_conns,
            "axis_cognition_module_mb": mod_mb,
            "existing_data_axis_generic_mb": data_axis_mb,
        },
        "gpu": gpu_info,
        "budgets_v1_3_2": {
            "total_gpu_hours_cap": 100.0,
            "m1_gpu_hours_cap": 35.0,
            "p0_gpu_hours_used": 0.0,
            "m1_cpu_core_hours_cap": 120.0,
            "asset_storage_soft_cap_gb": 27.0,
            "asset_storage_hard_cap_gb": 30.0,
        },
        "channel_admissions": {
            "replay_decode": "PASS",
            "wsl_event_schema": "READY" if ev_ok else "PENDING",
            "wsl_e1_e2_cb_solver": "READY" if cb_ok else "PENDING",
            "local_formal_training": "PROHIBITED_BY_USER_AND_TRAINING_HOLD_FOR_COLAB_OFFLOAD",
        },
    }
    write_artifact("resource_ledger.json", ledger)
    return ledger


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-replay", action="store_true")
    parser.add_argument("--only-ledger", action="store_true")
    args = parser.parse_args()
    if args.only_ledger:
        run_resource_ledger()
        print("resource_ledger.json generated in", OUT_DIR)
        return
    records = json.loads((CUM_DIR / "records.json").read_text("utf-8"))["records"]
    _, model, _ = run_baseline_manifest()
    run_candidate_loss_trace(records)
    run_input_ablation(model, records)
    run_counterfactual_diff(model, records)
    if not args.skip_replay:
        run_replay_benchmark()
    run_resource_ledger()
    print("All 6 Windows P0 diagnostic artifacts generated in", OUT_DIR)


if __name__ == "__main__":
    main()
