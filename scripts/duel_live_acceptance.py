"""Run isolated native BO3 and paired selection checks, then one fresh PPO step."""

import argparse
from dataclasses import replace
from math import ceil, floor
from pathlib import Path
from statistics import mean
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ygo_kito.build_contracts import DeckParts, digest
from ygo_kito.cpu_training import CpuTrainer, CpuTrainingConfig, load_checkpoint, save_checkpoint
from ygo_kito.duel_baseline import _assets, _profile
from ygo_kito.duel_model import parameter_digest
from ygo_kito.duel_planning import PlanningBudget
from ygo_kito.duel_usage import construction_card_use
from ygo_kito.match_runner import GameResult, MatchParticipant, MatchRules, MatchState, sideboard_candidates
from ygo_kito.validation import ContractError, canonical_json, read_json


def write(path, value):
    path.write_text(canonical_json(value)+"\n", encoding="utf-8")


def quantiles(values):
    values = sorted(values)
    out = {}
    for label, p in (("p50", .5), ("p95", .95), ("p99", .99)):
        i = p*(len(values)-1)
        out[label] = values[floor(i)]*(1-i%1) + values[ceil(i)]*(i%1)
    return out


def sample(trainer, assets, profile, seat, *, seed=None, planning_mode, budget):
    trainer.config = replace(trainer.config, actor_seat=seat)
    opponent = assets.bind_rule_opponent(profile, "frozen-visible-rule", seat=1-seat)
    options = {"purpose": "validation", "seed": seed, "policy_seed": seed+913} if seed is not None else {"purpose": "train"}
    episode = trainer.sample_episode(assets.root, profile, opponent_adapter=opponent, engine_factory=assets.engine_factory,
                                     planning_mode=planning_mode, planning_budget=budget, **options)
    worker = episode["summary"].get("inference_worker")
    if not worker or worker["device"] != str(trainer.device) or worker["seat"] != seat:
        raise ContractError("real decision path did not use its isolated seat inference lease")
    return episode


def pair_checks(trainer, assets, config, cases, budget, output):
    rows, modes = [], {"direct": [], "bounded": []}
    for seed, seat in cases:
        profile = _profile(config, config["opponents"][0], seat, assets)
        pair = {"seed": seed, "seat": seat}
        for mode in modes:
            episode = sample(trainer, assets, profile, seat, seed=seed, planning_mode=mode, budget=budget)
            data = episode["summary"]
            modes[mode].extend(data["decision_timings"])
            pair[mode] = {"outcome": data["outcome"], "reward": data["terminal_reward"],
                          "native_decisions": data["native_decisions"], "card_use": data["card_use"],
                          "inference_worker": data["inference_worker"], "trajectory_sha256": data["trajectory_sha256"]}
            write(output/f"pair-{seed}-{seat}-{mode}.private-replay.json", episode["_private_audit"])
        pair["same_native_trajectory"] = pair["direct"]["trajectory_sha256"] == pair["bounded"]["trajectory_sha256"]
        rows.append(pair)
        print(canonical_json({"pair_finished": [seed, seat]}), flush=True)
    summaries = {}
    for mode, decisions in modes.items():
        searched = [r for r in decisions if r["status"] == "bounded_search"]
        summaries[mode] = {"actions": len(decisions), "searched_windows": len(searched),
                           "changed_top": sum(r["direct_top"] != r["effective_top"] for r in searched),
                           "response_ms": quantiles([r["end_to_end_ms"] for r in decisions]),
                           "searched_response_ms": quantiles([r["end_to_end_ms"] for r in searched]) if searched else None,
                           "projection_nodes": sum(r["projection_nodes"] for r in decisions),
                           "outcome_observations": sum(r["outcome_observations"] for r in searched),
                           "extra_engine_advances": sum(r["extra_engine_advances"] for r in decisions),
                           "terminal_wins": sum(row[mode]["reward"] == 1. for row in rows),
                           "actual_engine_decisions": sum(row[mode]["native_decisions"] for row in rows)}
        if searched:
            summaries[mode]["changed_top_rate"] = summaries[mode]["changed_top"]/len(searched)
    if not summaries["bounded"]["searched_windows"] or not summaries["bounded"]["projection_nodes"]:
        raise ContractError("bounded search was never applied to a real key window")
    if summaries["bounded"]["outcome_observations"] <= summaries["bounded"]["searched_windows"]:
        raise ContractError("the outcome model never scored distinct projected boards in real search")
    write(output/"paired-response-timings.json", modes)
    return {"pairs": rows, "metrics": summaries, "paired_reward_delta": mean(r["bounded"]["reward"]-r["direct"]["reward"] for r in rows)}


def actual_bo3(trainer, assets, config, budget):
    deck = DeckParts.from_dict(config["actor"]["deck"])
    opposing = DeckParts.from_dict(config["opponents"][0]["deck"])
    rules = MatchRules(assets.rows, assets.limits, assets.allowed_card_ids)
    state = MatchState("usage-bo3", (MatchParticipant("actor", deck), MatchParticipant("opponent", opposing)), rules,
                       {"period": assets.period_context}, "actor")
    version = digest(deck.to_dict())
    cards = []
    active = deck
    for seed in (821640, 821641, 821642):
        spec = state.issue_game_spec()
        seat = spec.seat_of("actor")
        episode = sample(trainer, assets, spec.profile(), seat, seed=seed, planning_mode="direct", budget=budget)
        summary = episode["summary"]
        trace = episode["_private_audit"]
        first = next((row["player"] for row in trace["events"] if row["kind"] == 40), None)
        state.record_game(spec, GameResult(spec.game_number, summary["outcome"]["winner"], first, True,
                                         "locked-native", summary["elapsed_seconds"], summary["native_decisions"]))
        evidence = summary["card_use"]
        if evidence["effective_deck_sha256"] != digest(active.to_dict()):
            raise ContractError("card-use record differs from the effective BO3 list")
        cards.append({"match_id": state.match_id, "game_number": spec.game_number, "status": "completed",
                      "card_use": dict(evidence, construction_sha256=version)})
        if state.status != "awaiting_sideboards":
            break
        if spec.game_number == 1:
            active = next(candidate for candidate in sideboard_candidates(state.intermission_request("actor"), rules,
                                                                           max_swaps=1, candidate_limit=24)
                          if set(candidate.main+candidate.extra) - set(deck.main+deck.extra))
        state.submit_sideboards({"actor": active, "opponent": opposing})
        decider = "opponent" if summary["outcome"]["winner"] == seat else "actor"
        state.choose_next_first(decider, decider)
    if state.status != "complete" or len(cards) < 2:
        raise ContractError("real BO3 ended without a completed sideboard transition")
    entered = sorted(set(cards[1]["card_use"]["listed"]) - set(cards[0]["card_use"]["listed"]))
    aggregate = construction_card_use([*cards, cards[1]], version)
    if not entered or aggregate["completed_games"] != len(cards):
        raise ContractError("effective Side entry and game deduplication were not observed")
    return {"result": state.summary(), "new_listed_after_side": entered, "game_receipts": cards,
            "deduplicated_use": aggregate}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--baseline-config", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--device", required=True)
    p.add_argument("--search-seconds", type=float, default=.075)
    args = p.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    config = read_json(args.baseline_config)
    assets = _assets(config)
    train_seed = 821670
    trainer = CpuTrainer(CpuTrainingConfig(episode_seconds=60., native_decision_limit=2300, game_seeds=(train_seed,)),
                         sorted(assets.allowed_card_ids), device=args.device, terminal_outcomes=True)
    budget = PlanningBudget(nodes=96, depth=4, seconds=args.search_seconds)
    pairs = [(seed, seat) for seed in (821601, 821602) for seat in (0, 1)]
    before = parameter_digest(trainer.model)
    write(args.output/"plan.json", {"paired_cases": pairs, "isolated_update_seed": train_seed,
                                   "device": str(trainer.device), "model_sha256": before, "search_seconds": budget.seconds})
    comparison = pair_checks(trainer, assets, config, pairs, budget, args.output)
    write(args.output/"paired-results.json", comparison)
    board = actual_bo3(trainer, assets, config, budget)
    write(args.output/"bo3-card-use.json", board)
    if parameter_digest(trainer.model) != before or trainer.updates:
        raise ContractError("paired and BO3 inference changed the frozen actor")
    profile = _profile(config, config["opponents"][0], 0, assets)
    episode = sample(trainer, assets, profile, 0, planning_mode="bounded", budget=budget)
    update = trainer.update(episode)
    optimizer_steps = [int(s["step"].item()) for s in trainer.optimizer.state.values() if "step" in s]
    if not optimizer_steps or max(optimizer_steps) != 1 or update["terminal_head_delta_l2"] <= 0 or update["parameter_delta_l2"] <= 0:
        raise ContractError("one actual optimizer step must change model and terminal head parameters")
    try:
        trainer.update(episode)
    except ContractError:
        stale_rejected = True
    else:
        raise ContractError("PPO consumed a stale live trajectory")
    binding = {"period": assets.period_context, "acceptance": "isolated-single-update"}
    checkpoint = save_checkpoint(trainer, args.output, "isolated-duel-update", binding)
    loaded = load_checkpoint(checkpoint, binding, device=args.device)
    if parameter_digest(loaded.model) != parameter_digest(trainer.model) or loaded.updates != 1:
        raise ContractError("terminal outcome head was lost on checkpoint reload")
    write(args.output/"training-proof.json", dict(update, observed_optimizer_step=max(optimizer_steps),
                                                   stale_trajectory_rejected=stale_rejected, checkpoint_reload=True,
                                                   inference_worker=episode["summary"]["inference_worker"],
                                                   device=str(trainer.device), direct_update_steps=0, evaluation_update_steps=0))
    trainer.close_inference()
    print(canonical_json({"pairs": len(pairs), "bo3_games": len(board["game_receipts"]), "update": update["optimizer_step"],
                          "metrics": comparison["metrics"], "head_delta_l2": update["terminal_head_delta_l2"]}))


if __name__ == "__main__":
    main()
