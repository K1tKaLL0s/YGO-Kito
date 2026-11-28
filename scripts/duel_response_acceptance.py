"""Observe locked native replays, then compare window forecasts and legal choices."""

import argparse
from collections import Counter
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from statistics import mean
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ygo_kito.cpu_training import CpuTrainer, CpuTrainingConfig
from ygo_kito.duel_baseline import _assets, _profile
from ygo_kito.duel_model import parameter_digest
from ygo_kito.duel_planning import PlanningBudget
from ygo_kito.duel_response import ResponseBelief, ResponseLikelihoods
from ygo_kito.duel_timing import SeatTimingJournal
from ygo_kito.normal_duel import request_digest
from ygo_kito.opponent_pool import replay_private
from ygo_kito.validation import ContractError, canonical_json, read_json


def replay_windows(config, baseline, assets, seed, seat):
    folder = f"{config['opponents'][0]['opponent_id']}-{seed}-{seat}"
    trace = read_json(baseline / folder / "private-replay.json")
    journal = SeatTimingJournal(seat)

    @contextmanager
    def engine_factory(root, **options):
        with assets.engine_factory(root, **options) as engine, journal.attach(engine):
            yield engine

    result = replay_private(assets.root, trace, engine_factory=engine_factory)
    if not journal.windows or not result["replay_verified"] or result["callback_errors"]:
        raise ContractError("calibration requires closed visible windows and exact native replay")
    return tuple(journal.windows)


def forecast_metrics(samples, likelihoods, fixed):
    rows = []
    for sample in samples:
        belief = ResponseBelief(likelihoods, sample[0].seat)
        for window in sample:
            blind = belief.probability(window.context, window.turn)
            timed = belief.probability(window.context, window.turn, window.timing)
            rows.append({"outcome": int(window.responded), "timing": window.timing,
                         "fixed": fixed, "bayesian_window": blind["probability"], "bayesian_timing": timed["probability"],
                         "fallback_depth": timed["fallback_depth"]})
            belief.observe(window)
    summaries = {}
    for policy in ("fixed", "bayesian_window", "bayesian_timing"):
        buckets = [[] for _ in range(5)]
        for row in rows:
            buckets[min(4, int(row[policy]*5))].append(row)
        summaries[policy] = {"brier": mean((r[policy]-r["outcome"])**2 for r in rows),
                             "reliability": [{"lower": i/5, "upper": (i+1)/5, "n": len(bucket),
                                              "mean_prediction": mean(r[policy] for r in bucket) if bucket else None,
                                              "observed_rate": mean(r["outcome"] for r in bucket) if bucket else None}
                                             for i, bucket in enumerate(buckets)]}
    return {"windows": len(rows), "responses": sum(row["outcome"] for row in rows),
            "rare_windows": sum(r["fallback_depth"] > 0 for r in rows),
            "fallback_depths": dict(Counter(str(r["fallback_depth"]) for r in rows)),
            "timing_counts": dict(Counter(r["timing"] for r in rows)), "policies": summaries}


def compare_choices(config, assets, likelihoods, fixed, device, cases):
    opponent_deck = config["opponents"][0]
    base = CpuTrainingConfig(episode_seconds=60., native_decision_limit=2000)
    trainer = CpuTrainer(base, sorted(assets.allowed_card_ids), device=device)
    before = parameter_digest(trainer.model)
    budget = PlanningBudget(nodes=64, depth=3, seconds=.15)
    results = []
    for seed, seat in cases:
        trainer.config = replace(base, actor_seat=seat)
        active = _profile(config, opponent_deck, seat, assets)
        opponent = assets.bind_rule_opponent(active, "observed-response-comparison", seat=1-seat)
        game = {"seed": seed, "seat": seat}
        episodes = []
        for name, model in (("fixed", None), ("bayesian", likelihoods)):
            journal = SeatTimingJournal(seat)
            episode = trainer.sample_episode(assets.root, active, purpose="validation", seed=seed,
                policy_seed=seed+10000, opponent_adapter=opponent, engine_factory=assets.engine_factory,
                planning_budget=budget, timing_journal=journal, response_likelihoods=model, fixed_response_probability=fixed)
            summary = episode["summary"]
            game[name] = {"outcome": summary["outcome"], "terminal_reward": summary["terminal_reward"],
                          "decisions": summary["native_decisions"], "observed_windows": len(journal.windows),
                          "bayesian_root_windows": sum(bool(s["planning"]["belief"].get("window_estimates")) for s in episode["steps"])}
            episodes.append(episode)
        comparable = 0
        divergent = None
        for a, b in zip(*(ep["steps"] for ep in episodes)):
            if request_digest(a["request"]) != request_digest(b["request"]):
                break
            comparable += 1
            if a["action_index"] != b["action_index"]:
                divergent = a["request"].decision_id
                break
        game.update(comparable_windows=comparable, first_changed_window=divergent)
        results.append(game)
    if parameter_digest(trainer.model) != before or trainer.updates or trainer.episode_cursor:
        raise ContractError("held-out response comparison changed learner state")
    return {"games": results, "optimizer_steps": 0, "actor": "frozen_initial_neural_policy", "model_sha256": before,
            "fixed_wins": sum(g["fixed"]["terminal_reward"] == 1 for g in results),
            "bayesian_wins": sum(g["bayesian"]["terminal_reward"] == 1 for g in results),
            "changed_games": sum(g["first_changed_window"] is not None for g in results),
            "paired_reward_delta": mean(g["bayesian"]["terminal_reward"]-g["fixed"]["terminal_reward"] for g in results)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--baseline", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--device", required=True)
    args = p.parse_args()
    config = read_json(args.baseline/"frozen-plan.json")["config"]
    runs = read_json(args.baseline/"results.json")
    if runs["verified"] is not True or len(config["opponents"]) != 1:
        raise ContractError("acceptance requires the complete single-opponent seed matrix")
    args.output.mkdir(parents=True, exist_ok=False)
    seeds = config["seeds"]
    fit, holdout = seeds[:2], seeds[2:]
    choice_cases = [(seed+100000, seat) for seed in holdout for seat in (0, 1)]
    plan = {"fit_seeds": fit, "forecast_holdout_seeds": holdout, "choice_holdout": choice_cases,
            "fixed_probability": .25, "device": args.device, "minimum_group": 12, "source_plan": runs["plan_sha256"]}
    (args.output/"plan.json").write_text(canonical_json(plan)+"\n", encoding="utf-8")
    assets = _assets(config)
    fit_samples = [replay_windows(config, args.baseline, assets, seed, seat) for seed in fit for seat in (0, 1)]
    likelihoods = ResponseLikelihoods((row for sample in fit_samples for row in sample), min_group=plan["minimum_group"])
    held = [replay_windows(config, args.baseline, assets, seed, seat) for seed in holdout for seat in (0, 1)]
    forecasts = forecast_metrics(held, likelihoods, plan["fixed_probability"])
    (args.output/"forecasts.json").write_text(canonical_json(forecasts)+"\n", encoding="utf-8")
    choices = compare_choices(config, assets, likelihoods, plan["fixed_probability"], args.device, choice_cases)
    result = {"plan": plan, "fit_windows": sum(map(len, fit_samples)), "forecast": forecasts, "choice": choices,
              "likelihoods": likelihoods.to_dict()}
    (args.output/"results.json").write_text(canonical_json(result)+"\n", encoding="utf-8")
    print(canonical_json({"windows": forecasts["windows"], "rare": forecasts["rare_windows"],
                          "brier": {k: v["brier"] for k, v in forecasts["policies"].items()},
                          "choice_pairs": len(choices["games"]), "changed": choices["changed_games"],
                          "paired_reward_delta": choices["paired_reward_delta"]}))


if __name__ == "__main__":
    main()
