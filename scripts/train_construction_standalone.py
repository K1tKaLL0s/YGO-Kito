"""Standalone CLI for GPU/CPU Construction-only base training (no CB, no Duel, no Coordinator)."""
import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import time

from ygo_kito.build_model import BuildModelConfig, BuildRanker
from ygo_kito.construction_recognition import AxisCognitionRecognitionProvider
from ygo_kito.construction_standalone_training import (
    CPU_BUILD_MODEL_CONFIG,
    GPU_BUILD_MODEL_CONFIG,
    StandaloneConstructionTrainer,
    _best_candidate_from_fill,
    build_period_theme_task,
)
from ygo_kito.construction_learning import candidate_pairs
from ygo_kito.course_construction_request import course_construction_text, parse_construction_request
from ygo_kito.data_isolation import DataIndex
from ygo_kito.device import resolve_device
from ygo_kito.duel_model import parameter_digest
from ygo_kito.period_runtime import PeriodBuildAssets
from ygo_kito.validation import canonical_json


def _write_json(path: Path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(canonical_json(payload) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _export_deck_files(output_dir: Path, stem: str, deck):
    raw = deck.to_dict() if hasattr(deck, "to_dict") else deck
    _write_json(output_dir / f"{stem}.json", raw)
    ydk_text = (
        "#created by construction standalone trainer\n#main\n"
        + "\n".join(map(str, raw["main"]))
        + "\n#extra\n"
        + "\n".join(map(str, raw["extra"]))
        + "\n!side\n"
        + "\n".join(map(str, raw["side"]))
        + "\n"
    )
    ydk_path = output_dir / f"{stem}.ydk"
    tmp = ydk_path.with_name(ydk_path.name + ".tmp")
    tmp.write_text(ydk_text, encoding="utf-8")
    os.replace(tmp, ydk_path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--native-root", type=Path, required=True)
    parser.add_argument("--period", default="2022-07")
    parser.add_argument("--setcode", default="0x181", help="Archetype setcode filter (default 0x181 Tearlaments)")
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--candidate-budget", type=int, default=5)
    parser.add_argument("--max-pairs-per-round", type=int, default=24)
    parser.add_argument("--time-budget-seconds", type=float, default=0.0)
    parser.add_argument("--max-consecutive-empty-rounds", type=int, default=3)
    parser.add_argument("--scoring-profile", choices=("v11p", "legacy"), default="v11p")
    parser.add_argument("--model-profile", choices=("gpu_128", "cpu_32"), default="gpu_128")
    parser.add_argument("--learning-rate", type=float, default=1e-3)
    parser.add_argument("--recognition-mode", choices=("off", "observe", "assist"), default="assist")
    parser.add_argument("--axis-cognition-release", type=Path)
    parser.add_argument("--axis-cognition-effect-blocks", type=Path)
    parser.add_argument("--verify-restore", action="store_true")
    parser.add_argument("--eval-held-out", action="store_true")
    parser.add_argument("--held-out-setcode", default=None)
    parser.add_argument("--request", default=None, help="Formal natural-language construction request wording")
    parser.add_argument("--no-formal-request", action="store_true")
    parser.add_argument("--export-portable-weights", action="store_true")
    parser.add_argument("--resume-dir", type=Path)
    parser.add_argument("--resume-id", default="round-1")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)

    os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")
    started = time.monotonic()

    def status(event, **fields):
        row = {"event": event, "elapsed_seconds": round(time.monotonic() - started, 3), **fields}
        print(json.dumps(row, ensure_ascii=False), flush=True)

    args.output.mkdir(parents=True, exist_ok=True)
    environment = json.loads(args.environment.read_text(encoding="utf-8"))
    environment = environment.get("environment", environment)
    setcode_val = int(args.setcode, 16) if str(args.setcode).startswith("0x") else int(args.setcode)

    status("loading_assets", period=args.period, setcode=hex(setcode_val))
    assets = PeriodBuildAssets(
        args.native_root,
        args.period,
        environment,
        args.workspace,
        adapter_revision=5,
        evidence_source="user_supplied",
    )

    rec_provider = None
    if args.recognition_mode != "off":
        if args.axis_cognition_release is None:
            parser.error("--axis-cognition-release is required when --recognition-mode != off")
        dev = str(resolve_device(args.device))
        eb_path = args.axis_cognition_effect_blocks
        if eb_path is None:
            win_eb = Path(r"N:\YGO-Kito\_local_cpu_20261027\assets\effect-blocks\effect-blocks-v1.sqlite3")
            wsl_eb = Path("/mnt/n/YGO-Kito/_local_cpu_20261027/assets/effect-blocks/effect-blocks-v1.sqlite3")
            eb_path = wsl_eb if wsl_eb.exists() else win_eb
        lflist = args.workspace / "lflist.conf"
        rec_provider = AxisCognitionRecognitionProvider.from_release_dir(
            args.axis_cognition_release,
            cards_cdb=args.workspace / "cards.cdb",
            effect_blocks_db=eb_path,
            lflist_path=lflist if lflist.exists() else None,
            device=dev,
            banlist_section=environment.get("banlist_section", "2022.7"),
        )
        status("recognition_loaded", release_id=rec_provider.release_id, device=dev)

    ref_cache_dir = args.output / "reference-cache"
    initial_opt_state = None
    if args.resume_dir is not None:
        trainer = StandaloneConstructionTrainer.load_standalone_checkpoint(
            args.resume_dir,
            args.resume_id,
            assets,
            device=args.device,
            recognition_provider=rec_provider,
            reference_cache_dir=ref_cache_dir,
        )
        task = trainer.task
        construction_request = trainer.construction_request
        status("resumed", resume_id=args.resume_id, round_cursor=trainer.round_cursor)
    else:
        construction_request = None
        if not args.no_formal_request and (
            args.request is not None or (args.period in ("2022-07", "2022-10", "2026-10") and setcode_val == 0x181)
        ):
            req_text = args.request if args.request is not None else course_construction_text(args.period)
            construction_request = parse_construction_request(req_text, expected_period=args.period)
        task = build_period_theme_task(
            assets,
            setcode=setcode_val,
            candidate_budget=args.candidate_budget,
            construction_request=construction_request,
        )
        model_cfg = GPU_BUILD_MODEL_CONFIG if args.model_profile == "gpu_128" else CPU_BUILD_MODEL_CONFIG
        trainer = StandaloneConstructionTrainer(
            task,
            assets,
            config=model_cfg,
            device=args.device,
            scoring_profile=args.scoring_profile,
            learning_rate=args.learning_rate,
            recognition_provider=rec_provider,
            recognition_mode=args.recognition_mode,
            construction_request=construction_request,
            reference_cache_dir=ref_cache_dir,
        )
        initial_opt_state = {
            k: v.detach().cpu().clone()
            for k, v in trainer.trainer.models["build_optimizer"].state_dict().items()
        }
        status(
            "initialized",
            task_id=task.task_id,
            task_sha256=task.sha256,
            construction_request=construction_request,
            model_profile=args.model_profile,
            model_config=asdict(model_cfg),
            device=str(trainer.trainer.device),
            pool_count=len(task.pool),
            param_counts={r: sum(p.numel() for p in m.parameters()) for r, m in trainer.trainer.models.items()},
        )

    data_index = DataIndex(args.output / "data-index")
    ckpt_dir = args.output / "checkpoints"
    round_logs = []
    restore_verified = None
    collected_train_pairs = []
    first_incumbent_deck = trainer.incumbent_deck
    consecutive_empty = 0
    stop_reason = "completed_rounds"
    portable_weights_path = None
    best_ratio_to_ref = None
    best_gate_passed = False
    first_gate_passed_round = None
    best_overall_score = None

    def _build_summary(*, status_label="running", held_out=None, held_out_opt=None, cross_theme=None, pairwise_eval=None):
        return {
            "schema_version": 1,
            "status": status_label,
            "stop_reason": stop_reason,
            "period": args.period,
            "setcode": hex(setcode_val),
            "task_id": task.task_id,
            "task_sha256": task.sha256,
            "construction_request": construction_request,
            "device": str(trainer.trainer.device),
            "scoring_profile": trainer.scoring_profile,
            "recognition_mode": trainer.recognition_mode,
            "model_config": asdict(trainer.config.model),
            "cb_run": False,
            "duel_run": False,
            "coordinator_run": False,
            "reference_used_in_training_pairs": False,
            "reference_evaluation_summary": trainer._reference_meta,
            "best_gate_passed": best_gate_passed,
            "first_gate_passed_round": first_gate_passed_round,
            "best_ratio_to_reference": best_ratio_to_ref,
            "last_reference_hint": trainer.last_reference_hint,
            "updates": dict(trainer.trainer.updates),
            "round_cursor": trainer.round_cursor,
            "model_hashes": {r: parameter_digest(m) for r, m in trainer.trainer.models.items()},
            "restore_verified": restore_verified,
            "portable_weights_path": str(portable_weights_path) if portable_weights_path is not None else None,
            "held_out_eval": held_out,
            "held_out_optimizer_eval": held_out_opt,
            "cross_theme_eval": cross_theme,
            "pairwise_eval": pairwise_eval,
            "rounds": round_logs,
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }

    for r_idx in range(args.rounds):
        if args.time_budget_seconds > 0 and r_idx > 0 and (time.monotonic() - started) >= args.time_budget_seconds:
            stop_reason = "time_budget_reached"
            status("stopping", reason=stop_reason, completed_rounds=r_idx)
            break

        data, collect_info = trainer.collect_round_supervision(
            max_pairs=args.max_pairs_per_round,
        )
        if first_incumbent_deck is None and trainer.incumbent_deck is not None:
            first_incumbent_deck = trainer.incumbent_deck
        if (
            collect_info.get("best_score") is not None
            and trainer.incumbent_deck is not None
            and (best_overall_score is None or float(collect_info["best_score"]) >= best_overall_score)
        ):
            best_overall_score = float(collect_info["best_score"])
            _export_deck_files(args.output, "best_deck", trainer.incumbent_deck)
        extra_pairs = collect_info.pop("extra_pairs", ())
        s5_gate = collect_info.get("s5_gate") or {}
        if s5_gate.get("ratio_to_reference") is not None:
            ratio_val = float(s5_gate["ratio_to_reference"])
            best_ratio_to_ref = ratio_val if best_ratio_to_ref is None else max(best_ratio_to_ref, ratio_val)
        if s5_gate.get("gate_status") == "passed":
            best_gate_passed = True
            if first_gate_passed_round is None:
                first_gate_passed_round = r_idx + 1
            if trainer.best_admitted_deck is not None:
                _export_deck_files(args.output, "best_admitted", trainer.best_admitted_deck)
                if trainer.best_handoff is not None:
                    _write_json(args.output / "best_admitted.handoff.json", trainer.best_handoff)
        status("collected", round=r_idx + 1, **collect_info)

        update_res = trainer.update_from_round(
            data,
            pair_keys=collect_info["pair_keys"],
            data_index=data_index,
            extra_pairs=extra_pairs,
        )
        round_entry = {"collect": collect_info, "update": update_res}
        if update_res.get("updated"):
            consecutive_empty = 0
            collected_train_pairs.extend(list((data or {}).get("pairs") or ()) + list(extra_pairs or ()))
            ckpt_id = f"round-{trainer.round_cursor}"
            w_path, s_path = trainer.save_standalone_checkpoint(ckpt_dir, ckpt_id)
            round_entry["checkpoint_weights"] = str(w_path)
            round_entry["checkpoint_state"] = str(s_path)
            if args.export_portable_weights:
                portable_weights_path = trainer.export_portable_weights(
                    ckpt_dir / "portable_latest.pt",
                    metadata={"round": r_idx + 1, "round_cursor": trainer.round_cursor},
                )
        else:
            consecutive_empty += 1
        round_logs.append(round_entry)
        status("round_done", round=r_idx + 1, update_status=update_res["status"], updates=update_res["updates"])

        if args.verify_restore and update_res.get("updated") and restore_verified is None:
            reloaded = StandaloneConstructionTrainer.load_standalone_checkpoint(
                ckpt_dir,
                f"round-{trainer.round_cursor}",
                assets,
                device=args.device,
                recognition_provider=rec_provider,
            )
            restore_verified = {
                "checkpoint_id": f"round-{trainer.round_cursor}",
                "updates": dict(reloaded.trainer.updates),
                "hashes_match": all(
                    parameter_digest(trainer.trainer.models[r]) == parameter_digest(reloaded.trainer.models[r])
                    for r in trainer.trainer.models
                ),
            }
            status("restore_verified", **restore_verified)

        _write_json(args.output / "summary_live.json", _build_summary(status_label="running"))
        if consecutive_empty >= max(1, args.max_consecutive_empty_rounds):
            stop_reason = "consecutive_empty_rounds"
            status("stopping", reason=stop_reason, completed_rounds=r_idx + 1)
            break

    if args.export_portable_weights:
        portable_weights_path = trainer.export_portable_weights(
            ckpt_dir / "portable_final.pt",
            metadata={"stop_reason": stop_reason, "round_cursor": trainer.round_cursor},
        )
        status("portable_weights_saved", path=str(portable_weights_path))

    held_out = None
    held_out_opt = None
    cross_theme = None
    pairwise_eval = None
    if args.eval_held_out:
        held_out = trainer.evaluate_held_out()
        status("held_out_eval", **held_out)
        if first_incumbent_deck is not None:
            held_out_opt = trainer.evaluate_held_out(base=first_incumbent_deck)
            status("held_out_optimizer_eval", **held_out_opt)

        step0_models = None
        if initial_opt_state is not None:
            step0_opt = BuildRanker(
                trainer.config.model,
                len(trainer.trainer.encoder.card_ids),
                len(trainer.trainer.encoder.tags),
            ).to(trainer.trainer.device)
            step0_opt.load_state_dict(initial_opt_state, strict=True)
            step0_models = {"build_optimizer": step0_opt}

        pairwise_eval = {
            "in_theme_train_pairs_final": trainer.evaluate_pairwise_accuracy(collected_train_pairs),
            "in_theme_train_pairs_step0": (
                trainer.evaluate_pairwise_accuracy(collected_train_pairs, models=step0_models)
                if step0_models is not None
                else None
            ),
        }

        if args.held_out_setcode is not None:
            held_sc = int(args.held_out_setcode, 16) if str(args.held_out_setcode).startswith("0x") else int(args.held_out_setcode)
            held_task = build_period_theme_task(assets, setcode=held_sc, candidate_budget=args.candidate_budget)
            cross_goal = trainer.evaluate_held_out(eval_task=held_task, eval_assets=assets)
            cross_fill, *_ = trainer._fill_once(
                held_task,
                assets,
                role="build_goal",
                base=None,
                models=trainer.trainer.models,
                encoder=trainer.trainer.encoder,
                retrieval_limit=128,
                recognition_provider=rec_provider,
                recognition_mode=args.recognition_mode,
            )
            cross_base, _ = _best_candidate_from_fill(cross_fill)
            cross_opt = (
                trainer.evaluate_held_out(eval_task=held_task, eval_assets=assets, base=cross_base)
                if cross_base is not None
                else None
            )
            cross_pairs = []
            if cross_base is not None:
                cross_opt_fill, *_ = trainer._fill_once(
                    held_task,
                    assets,
                    role="build_optimizer",
                    base=cross_base,
                    models=trainer.trainer.models,
                    encoder=trainer.trainer.encoder,
                    retrieval_limit=128,
                    recognition_provider=rec_provider,
                    recognition_mode=args.recognition_mode,
                )
                cross_lc = list(cross_opt_fill.get("learning_candidates") or ())
                if cross_lc:
                    cross_pairs = candidate_pairs(held_task, cross_lc)
            cross_theme = {
                "setcode": hex(held_sc),
                "goal_eval": cross_goal,
                "optimizer_eval": cross_opt,
                "pairwise_final": trainer.evaluate_pairwise_accuracy(cross_pairs, task=held_task),
                "pairwise_step0": (
                    trainer.evaluate_pairwise_accuracy(cross_pairs, task=held_task, models=step0_models)
                    if step0_models is not None
                    else None
                ),
            }
            status("cross_theme_eval", setcode=hex(held_sc), pair_count=len(cross_pairs))

    summary = _build_summary(
        status_label="completed",
        held_out=held_out,
        held_out_opt=held_out_opt,
        cross_theme=cross_theme,
        pairwise_eval=pairwise_eval,
    )
    _write_json(args.output / "summary.json", summary)
    status("finished", updates=summary["updates"], total_seconds=summary["elapsed_seconds"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
