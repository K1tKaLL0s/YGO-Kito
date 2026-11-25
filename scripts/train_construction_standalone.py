"""Standalone CLI for GPU/CPU Construction-only base training (no CB, no Duel, no Coordinator)."""
import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import time

from ygo_kito.build_model import BuildModelConfig
from ygo_kito.construction_recognition import AxisCognitionRecognitionProvider
from ygo_kito.construction_standalone_training import (
    CPU_BUILD_MODEL_CONFIG,
    GPU_BUILD_MODEL_CONFIG,
    StandaloneConstructionTrainer,
    build_period_theme_task,
)
from ygo_kito.data_isolation import DataIndex
from ygo_kito.device import resolve_device
from ygo_kito.duel_model import parameter_digest
from ygo_kito.period_runtime import PeriodBuildAssets
from ygo_kito.validation import canonical_json


def _write_json(path: Path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(canonical_json(payload) + "\n", encoding="utf-8")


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
    parser.add_argument("--scoring-profile", choices=("v11p", "legacy"), default="v11p")
    parser.add_argument("--model-profile", choices=("gpu_128", "cpu_32"), default="gpu_128")
    parser.add_argument("--learning-rate", type=float, default=1e-3)
    parser.add_argument("--recognition-mode", choices=("off", "observe", "assist"), default="assist")
    parser.add_argument("--axis-cognition-release", type=Path)
    parser.add_argument("--axis-cognition-effect-blocks", type=Path)
    parser.add_argument("--verify-restore", action="store_true")
    parser.add_argument("--eval-held-out", action="store_true")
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

    if args.resume_dir is not None:
        trainer = StandaloneConstructionTrainer.load_standalone_checkpoint(
            args.resume_dir,
            args.resume_id,
            assets,
            device=args.device,
            recognition_provider=rec_provider,
        )
        task = trainer.task
        status("resumed", resume_id=args.resume_id, round_cursor=trainer.round_cursor)
    else:
        task = build_period_theme_task(assets, setcode=setcode_val, candidate_budget=args.candidate_budget)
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
        )
        status(
            "initialized",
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

    for r_idx in range(args.rounds):
        role = "build_goal" if r_idx == 0 and trainer.incumbent_deck is None else "build_optimizer"
        data, collect_info = trainer.collect_round_supervision(role=role)
        status("collected", round=r_idx + 1, **collect_info)
        update_res = trainer.update_from_round(
            data,
            pair_keys=collect_info["pair_keys"],
            data_index=data_index,
        )
        round_entry = {"collect": collect_info, "update": update_res}
        if update_res.get("updated"):
            ckpt_id = f"round-{trainer.round_cursor}"
            w_path, s_path = trainer.save_standalone_checkpoint(ckpt_dir, ckpt_id)
            round_entry["checkpoint_weights"] = str(w_path)
            round_entry["checkpoint_state"] = str(s_path)
        round_logs.append(round_entry)
        status("round_done", round=r_idx + 1, update_status=update_res["status"], updates=update_res["updates"])

        if args.verify_restore and update_res.get("updated") and restore_verified is None:
            # Verify bit-exact continuation by running next round twice from restored vs live trainer?
            # Here verify checkpoint loads cleanly with matching parameter digests on the same device.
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

    held_out = trainer.evaluate_held_out() if args.eval_held_out else None
    if held_out is not None:
        status("held_out_eval", **held_out)

    summary = {
        "schema_version": 1,
        "status": "completed",
        "period": args.period,
        "setcode": hex(setcode_val),
        "device": str(trainer.trainer.device),
        "scoring_profile": trainer.scoring_profile,
        "recognition_mode": trainer.recognition_mode,
        "model_config": asdict(trainer.config.model),
        "cb_run": False,
        "duel_run": False,
        "coordinator_run": False,
        "updates": dict(trainer.trainer.updates),
        "round_cursor": trainer.round_cursor,
        "model_hashes": {r: parameter_digest(m) for r, m in trainer.trainer.models.items()},
        "restore_verified": restore_verified,
        "held_out_eval": held_out,
        "rounds": round_logs,
        "elapsed_seconds": round(time.monotonic() - started, 3),
    }
    _write_json(args.output / "summary.json", summary)
    status("finished", updates=summary["updates"], total_seconds=summary["elapsed_seconds"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
