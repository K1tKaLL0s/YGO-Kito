"""Unknown-masked S1/S2 trainers with strict formal-training guard and VRAM/CPU ledger."""
import argparse
import json
from pathlib import Path
import random
import time
from typing import Any, Optional

import torch
from torch import nn
from torch.nn import functional as F

from .contracts import RELATION_TYPES, canonical_digest
from .facts_and_index import CardFactStore, PredicateInvertedIndex
from .models import (
    FixedTwoHopGNN,
    ModelArchConfig,
    ResidualInductiveGraphEncoder,
    build_v132_graph_tensors,
)


class FormalTrainingGuardError(RuntimeError):
    """Raised when formal training is invoked without explicit --confirm-formal-training."""


def masked_bce_with_logits(
    logits: torch.Tensor,
    targets: torch.Tensor,
    known_mask: torch.Tensor,
    *,
    pos_weight: Optional[torch.Tensor] = None,
) -> tuple[torch.Tensor, int, int]:
    """Compute BCE loss strictly on known cells; unknown labels are masked out."""
    known_count = int(known_mask.sum().item())
    unknown_count = int((~known_mask).sum().item())
    if known_count == 0:
        return logits.sum() * 0.0, 0, unknown_count
    loss = F.binary_cross_entropy_with_logits(
        logits[known_mask],
        targets[known_mask],
        pos_weight=pos_weight,
        reduction="mean",
    )
    return loss, known_count, unknown_count


def _s2_balanced_loss(
    logits: torch.Tensor,
    targets: torch.Tensor,
    known_mask: torch.Tensor,
    *,
    pos_weight: Optional[torch.Tensor] = None,
    ranking_weight: float = 0.75,
    margin: float = 1.5,
) -> tuple[torch.Tensor, int, int]:
    """Balanced masked BCE + multi-positive pairwise margin ranking loss for multi-axis S2."""
    bce_loss, k_cnt, u_cnt = masked_bce_with_logits(
        logits, targets, known_mask, pos_weight=pos_weight
    )
    if k_cnt == 0 or logits.numel() < 2 or ranking_weight <= 0.0:
        return bce_loss, k_cnt, u_cnt
    pos_mask = known_mask & (targets > 0.5)
    neg_mask = known_mask & (targets <= 0.5)
    pos_logits = logits[pos_mask]
    neg_logits = logits[neg_mask]
    if pos_logits.numel() == 0 or neg_logits.numel() == 0:
        return bce_loss, k_cnt, u_cnt
    diff = pos_logits.unsqueeze(1) - neg_logits.unsqueeze(0)
    rank_loss = F.softplus(margin - diff).mean()
    return bce_loss + ranking_weight * rank_loss, k_cnt, u_cnt


def _build_model(arch: str, hidden_dim: int, num_layers: int, seed: int) -> nn.Module:
    if arch == "plan_b_fixed_2hop":
        return FixedTwoHopGNN(hidden_dim=hidden_dim, seed=seed)
    if arch == "plan_c_residual_inductive":
        return ResidualInductiveGraphEncoder(ModelArchConfig(arch=arch, hidden_dim=hidden_dim, num_layers=num_layers, seed=seed))
    raise ValueError(f"Unsupported neural architecture: {arch!r}")


def _extract_s1_pair_labels(sample: dict[str, Any], node_idx: dict[str, int]) -> tuple[list[tuple[int, int]], torch.Tensor, torch.Tensor]:
    """Extract (src_idx, dst_idx), target matrix [N, R], and known_mask [N, R] from supervision."""
    pairs = []
    targ_rows = []
    mask_rows = []
    targets = (sample.get("supervision") or {}).get("targets") or []
    for t in targets:
        for rel in t.get("relations") or ():
            a, b = rel.get("source"), rel.get("target")
            if a not in node_idx or b not in node_idx:
                continue
            r_vec = [0.0] * len(RELATION_TYPES)
            m_vec = [False] * len(RELATION_TYPES)
            rtype = rel.get("relation_type")
            status = rel.get("status", "unknown")
            if rtype in RELATION_TYPES and status in ("feasible", "infeasible"):
                r_idx = RELATION_TYPES.index(rtype)
                r_vec[r_idx] = 1.0 if status == "feasible" else 0.0
                m_vec[r_idx] = True
            if any(m_vec):
                pairs.append((node_idx[a], node_idx[b]))
                targ_rows.append(r_vec)
                mask_rows.append(m_vec)
    if not pairs:
        return [], torch.empty((0, len(RELATION_TYPES))), torch.empty((0, len(RELATION_TYPES)), dtype=torch.bool)
    return pairs, torch.tensor(targ_rows, dtype=torch.float32), torch.tensor(mask_rows, dtype=torch.bool)


def _cand_matches_supervision_target(
    cand_id: str,
    cand_mems: set[str],
    target: dict[str, Any],
) -> bool:
    if cand_id in set(target.get("allowed_candidate_refs") or ()):
        return True
    t_mems = set(target.get("verified_route_members") or ())
    if not t_mems or not cand_mems:
        return False
    if t_mems == cand_mems:
        return True
    inter = len(t_mems & cand_mems)
    union = len(t_mems | cand_mems)
    return (union > 0 and (inter / union) >= 0.67)


def _extract_s2_candidate_labels(
    sample: dict[str, Any],
    cand_ids: list[str],
    cand_members: Optional[list[list[str]]] = None,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Extract per-candidate feasibility target & known_mask; unknown targets stay masked."""
    if not cand_ids:
        return torch.empty((0,)), torch.empty((0,), dtype=torch.bool)
    t_vals = [0.0] * len(cand_ids)
    m_vals = [False] * len(cand_ids)
    sup = sample.get("supervision") or {}
    targets = sup.get("targets") or []

    pos_targets = [t for t in targets if isinstance(t, dict) and t.get("mechanism_feasibility") == "feasible"]
    neg_targets = [t for t in targets if isinstance(t, dict) and t.get("mechanism_feasibility") == "infeasible"]
    allowed_feasible = set()
    for t in pos_targets:
        allowed_feasible.update(t.get("allowed_candidate_refs") or ())

    exhaustive_sample = (sup.get("scope_exhaustive") is True) or (
        pos_targets and all(t.get("scope_exhaustive") for t in pos_targets)
    )
    hard_neg_refs = set(sup.get("open_discovery_hard_negatives") or ())
    task_mode = (sample.get("query") or {}).get("task_mode")

    pos_union_mems: set[str] = set()
    for t in pos_targets:
        pos_union_mems.update(t.get("verified_route_members") or ())

    for i, cid in enumerate(cand_ids):
        cmems = set(cand_members[i]) if (cand_members and i < len(cand_members)) else set()
        if any(_cand_matches_supervision_target(cid, cmems, t) for t in pos_targets):
            t_vals[i] = 1.0
            m_vals[i] = True
        elif any(_cand_matches_supervision_target(cid, cmems, t) for t in neg_targets) or (cid in hard_neg_refs):
            t_vals[i] = 0.0
            m_vals[i] = True
        elif pos_targets and exhaustive_sample and task_mode != "unit_evaluation":
            t_vals[i] = 0.0
            m_vals[i] = True
        elif pos_targets and cmems and pos_union_mems and not (cmems & pos_union_mems) and task_mode != "unit_evaluation":
            # Disjoint pair outside every annotated playable axis on clean decks -> safe negative (distractor/generic pair)
            if not (sup.get("unknown_reason")):
                t_vals[i] = 0.0
                m_vals[i] = True

    if (
        task_mode != "unit_evaluation"
        and sup.get("scope_exhaustive") is True
        and not pos_targets
    ):
        for i in range(len(cand_ids)):
            t_vals[i] = 0.0
            m_vals[i] = True
    return torch.tensor(t_vals, dtype=torch.float32), torch.tensor(m_vals, dtype=torch.bool)


def train_stage(
    *,
    stage: str,
    arch: str,
    train_samples: list[dict[str, Any]],
    dev_samples: list[dict[str, Any]],
    store: CardFactStore,
    predicate_index: PredicateInvertedIndex,
    out_dir: Path,
    mode: str = "smoke",
    confirm_formal_training: bool = False,
    epochs: int = 2,
    max_batches_per_epoch: Optional[int] = 16,
    hidden_dim: int = 96,
    num_layers: int = 3,
    lr: float = 1e-3,
    weight_decay: float = 1e-4,
    seed: int = 20261124,
    device: str = "cpu",
    max_vram_gb: float = 7.0,
    init_checkpoint: Optional[Path] = None,
) -> dict[str, Any]:
    """Run S1 or S2 training with explicit formal-training guard and VRAM/CPU ledger."""
    if mode not in ("smoke", "formal"):
        raise ValueError(f"mode must be 'smoke' or 'formal', got {mode!r}")
    if mode == "formal" and not confirm_formal_training:
        raise FormalTrainingGuardError(
            "Formal training is blocked without explicit --confirm-formal-training (Section 1 & user rules)."
        )
    if mode == "smoke":
        epochs = min(epochs, 2)
        if max_batches_per_epoch is None:
            max_batches_per_epoch = 16
        else:
            max_batches_per_epoch = min(max_batches_per_epoch, 16)
        print("=== SMOKE_RUN_ONLY (bounded <=2 epochs, <=16 batches; NOT formal training) ===")

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    random.seed(seed)
    torch.manual_seed(seed)
    model = _build_model(arch, hidden_dim, num_layers, seed).to(device)
    init_loaded_from = None
    if init_checkpoint is not None:
        ckpt_path = Path(init_checkpoint)
        ckpt = torch.load(ckpt_path, map_location=device, weights_only=False)
        model.load_state_dict(ckpt["model_state_dict"], strict=True)
        init_loaded_from = str(ckpt_path)
    if device.startswith("cuda") and torch.cuda.is_available():
        torch.cuda.init()
        torch.cuda.reset_peak_memory_stats(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=weight_decay)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=max(1, epochs), eta_min=lr * 0.05)

    t0 = time.perf_counter()
    cpu_t0 = time.process_time()
    history = []
    grad_nonzero = False
    best_dev_loss = None
    best_ckpt_path = out_dir / f"{stage}_{arch}_best.pt"

    # Pre-encode graphs via whitelist projection (natural inputs only)
    train_graphs = [(s, build_v132_graph_tensors(s, store, predicate_index, device=device)) for s in train_samples]
    dev_graphs = [(s, build_v132_graph_tensors(s, store, predicate_index, device=device)) for s in dev_samples]

    s2_pos_weight = None
    if stage == "s2":
        pos_tot = 0
        neg_tot = 0
        for s, g in train_graphs:
            t_vec, m_vec = _extract_s2_candidate_labels(s, g["cand_ids"], g.get("cand_members"))
            if int(m_vec.sum().item()) > 0:
                pos_tot += int((t_vec[m_vec] > 0.5).sum().item())
                neg_tot += int((t_vec[m_vec] <= 0.5).sum().item())
        pw_val = min(6.0, max(1.0, float(neg_tot) / max(1.0, float(pos_tot))))
        s2_pos_weight = torch.tensor([pw_val], dtype=torch.float32, device=device)

    init_param_norm = sum(p.detach().float().norm().item() for p in model.parameters())

    for ep in range(1, epochs + 1):
        model.train()
        order = list(range(len(train_graphs)))
        random.Random(seed + ep).shuffle(order)
        if max_batches_per_epoch is not None:
            order = order[:max_batches_per_epoch]

        ep_loss = 0.0
        ep_known = 0
        ep_unknown = 0
        steps = 0

        for idx in order:
            s, g = train_graphs[idx]
            optimizer.zero_grad(set_to_none=True)
            out = model.forward_sample(g)
            if stage == "s1":
                pairs, t_mat, m_mat = _extract_s1_pair_labels(s, g["node_idx"])
                if not pairs:
                    continue
                logits = model.score_pair_relations(out["node_h"], pairs)
                loss, k_cnt, u_cnt = masked_bce_with_logits(logits, t_mat.to(device), m_mat.to(device))
            elif stage == "s2":
                t_vec, m_vec = _extract_s2_candidate_labels(s, g["cand_ids"], g.get("cand_members"))
                if int(m_vec.sum().item()) == 0 or out["cand_logits"].numel() == 0:
                    continue
                loss, k_cnt, u_cnt = _s2_balanced_loss(
                    out["cand_logits"],
                    t_vec.to(device),
                    m_vec.to(device),
                    pos_weight=s2_pos_weight,
                    ranking_weight=0.75,
                )
            else:
                raise ValueError(f"Unsupported stage: {stage!r}")

            if k_cnt == 0:
                ep_unknown += u_cnt
                continue
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            for p in model.parameters():
                if p.grad is not None and p.grad.abs().sum().item() > 0:
                    grad_nonzero = True
                    break
            optimizer.step()
            ep_loss += float(loss.detach().item())
            ep_known += k_cnt
            ep_unknown += u_cnt
            steps += 1

        scheduler.step()

        # Dev evaluation
        model.eval()
        dev_loss = 0.0
        dev_steps = 0
        dev_known = 0
        with torch.no_grad():
            for s, g in dev_graphs:
                out = model.forward_sample(g)
                if stage == "s1":
                    pairs, t_mat, m_mat = _extract_s1_pair_labels(s, g["node_idx"])
                    if not pairs:
                        continue
                    logits = model.score_pair_relations(out["node_h"], pairs)
                    l_val, k_cnt, _ = masked_bce_with_logits(logits, t_mat.to(device), m_mat.to(device))
                else:
                    t_vec, m_vec = _extract_s2_candidate_labels(s, g["cand_ids"], g.get("cand_members"))
                    if int(m_vec.sum().item()) == 0 or out["cand_logits"].numel() == 0:
                        continue
                    l_val, k_cnt, _ = _s2_balanced_loss(
                        out["cand_logits"],
                        t_vec.to(device),
                        m_vec.to(device),
                        pos_weight=s2_pos_weight,
                        ranking_weight=0.75,
                    )
                if k_cnt > 0:
                    dev_loss += float(l_val.item())
                    dev_known += k_cnt
                    dev_steps += 1

        mean_train = ep_loss / max(1, steps)
        mean_dev = dev_loss / max(1, dev_steps) if dev_steps else mean_train
        history.append({
            "epoch": ep,
            "train_loss": round(mean_train, 6),
            "dev_loss": round(mean_dev, 6),
            "train_steps": steps,
            "known_labels": ep_known,
            "unknown_masked": ep_unknown,
            "dev_known_labels": dev_known,
        })
        if best_dev_loss is None or mean_dev <= best_dev_loss:
            best_dev_loss = mean_dev
            torch.save({
                "schema_version": "1.3.2",
                "mode": mode,
                "stage": stage,
                "arch": arch,
                "hidden_dim": hidden_dim,
                "num_layers": num_layers,
                "seed": seed,
                "epoch": ep,
                "dev_loss": mean_dev,
                "model_state_dict": model.state_dict(),
                "optimizer_state_dict": optimizer.state_dict(),
            }, best_ckpt_path)
        print(
            f"[{stage}/{arch}] ep={ep}/{epochs} train_loss={mean_train:.4f} "
            f"dev_loss={mean_dev:.4f} best_dev={best_dev_loss:.4f}",
            flush=True,
        )

    final_param_norm = sum(p.detach().float().norm().item() for p in model.parameters())
    peak_vram_mb = 0.0
    if device.startswith("cuda") and torch.cuda.is_available():
        peak_vram_mb = round(torch.cuda.max_memory_allocated(device) / (1024 ** 2), 2)
        if peak_vram_mb > max_vram_gb * 1024:
            raise RuntimeError(f"Peak VRAM {peak_vram_mb} MB exceeded {max_vram_gb} GB cap!")

    wall_s = round(time.perf_counter() - t0, 3)
    cpu_s = round(time.process_time() - cpu_t0, 3)
    gpu_hours = round((wall_s / 3600.0) if device.startswith("cuda") else 0.0, 6)

    report = {
        "schema_version": "1.3.2",
        "mode": mode,
        "formal_training_started": (mode == "formal"),
        "stage": stage,
        "arch": arch,
        "device": device,
        "parameter_count": sum(p.numel() for p in model.parameters()),
        "grad_nonzero": grad_nonzero,
        "param_norm_delta": round(abs(final_param_norm - init_param_norm), 6),
        "best_dev_loss": best_dev_loss,
        "init_loaded_from": init_loaded_from,
        "checkpoint_path": str(best_ckpt_path),
        "history": history,
        "resource_ledger": {
            "wall_seconds": wall_s,
            "cpu_seconds": cpu_s,
            "gpu_hours": gpu_hours,
            "peak_vram_mb": peak_vram_mb,
            "vram_limit_mb": max_vram_gb * 1024,
        },
    }
    (out_dir / f"{stage}_{arch}_train_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report


def main():
    parser = argparse.ArgumentParser(description="Axis Cognition v1.3.2 S1/S2 Trainer")
    parser.add_argument("--config", required=True)
    parser.add_argument("--mode", choices=["smoke", "formal"], required=True)
    parser.add_argument("--confirm-formal-training", action="store_true")
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args()

    if args.mode == "formal" and not args.confirm_formal_training:
        raise SystemExit("REFUSED: --mode formal requires explicit --confirm-formal-training flag.")
    cfg = json.loads(Path(args.config).read_text("utf-8"))
    print(f"Loaded config {args.config} in mode={args.mode} -> out_dir={args.out_dir}")


if __name__ == "__main__":
    main()
