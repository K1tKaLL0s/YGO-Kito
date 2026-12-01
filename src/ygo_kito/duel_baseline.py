"""Host-only, replay-verified measurement against the locked Ice WindBot."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from functools import partial
import math
import secrets
from pathlib import Path
from statistics import median
import sys
from threading import Event
import time

from .agent_registry import identifier
from .bot_build_audit import file_sha
from .bot_deployment import BotSourceRegistry, PINS
from .build_contracts import DeckParts, digest
from .contracts import ActionSelection, Versions
from .match_runner import (GameResult, GameSpec, MatchParticipant, MatchRules, MatchRunner, MatchState,
                           keep_side, sideboard_candidates)
from .normal_duel import request_digest
from .opponent_pool import LOCAL_DRIVERS, PublicRulePolicy, replay_private
from .owned_runtime import run_owned_process
from .period_runtime import PeriodBuildAssets
from .validation import ContractError, array, canonical_json, fields, integer, member, parse_json, read_json
from .windbot_room import WindBotTransportError


ROOT = Path(__file__).resolve().parents[2]
RESULTS = ("win", "loss", "draw", "anomaly", "timeout")


def _write(path, value):
    temporary = path.with_suffix(".tmp")
    with temporary.open("x", encoding="utf-8") as output:
        output.write(canonical_json(value) + "\n")
    temporary.replace(path)


def _load(config):
    fields(config, {"schema_version", "native_root", "period_workspace", "period_id", "environment",
                    "bot_runtime", "actor", "opponents", "seeds", "case_seconds", "max_decisions"},
           {"case_randomness"})
    integer(config["schema_version"], "duel baseline schema", 1, 1)
    seeds = array(config["seeds"], "paired seeds")
    if len(seeds) != 4 or len({integer(s, "native seed", 0, 2**31 - 1) for s in seeds}) != 4:
        raise ContractError("baseline requires four distinct native seeds")
    if "case_randomness" in config:
        cases = array(config["case_randomness"], "private opponent and view randomness")
        if len(cases) != len(seeds):
            raise ContractError("each paired case needs its own private randomness")
        for case in cases:
            fields(case, {"bot_seed", "selection_key"})
            integer(case["bot_seed"], "independent opponent seed", 0, 2**31 - 1)
            key = case["selection_key"]
            if not isinstance(key, str) or len(key) != 32 or any(c not in "0123456789abcdef" for c in key):
                raise ContractError("private selection key must encode 16 bytes")
    integer(config["case_seconds"], "owned game and replay wall-clock limit", 1, 300)
    integer(config["max_decisions"], "native decision limit", 1, 10000)
    actor = fields(config["actor"], {"deck", "policy"})
    member(actor["policy"], "frozen rule actor", LOCAL_DRIVERS)
    DeckParts.from_dict(actor["deck"])
    opponents = array(config["opponents"], "Ice WindBot opponents")
    seen = {"actor"}
    for row in opponents:
        fields(row, {"opponent_id", "executor_id", "deck"})
        name = identifier(row["opponent_id"])
        if name in seen:
            raise ContractError("baseline opponent ids must be distinct and separate from actor")
        seen.add(name)
        DeckParts.from_dict(row["deck"])
    if not opponents:
        raise ContractError("an exact Ice WindBot opponent is required")
    bot = fields(config["bot_runtime"], {"installed_root", "workspace", "audit_path", "audit_sha256", "mono"})
    return bot


def _assets(config):
    return PeriodBuildAssets(config["native_root"], config["period_id"], config["environment"],
                             config["period_workspace"], adapter_revision=5)


def _profile(config, opponent, seat, assets):
    name = opponent["opponent_id"]
    players = (MatchParticipant("actor", DeckParts.from_dict(config["actor"]["deck"])),
               MatchParticipant(name, DeckParts.from_dict(opponent["deck"])))
    spec = GameSpec("external-baseline", 1, players, "actor" if seat == 0 else name, assets.adapter_revision)
    return assets.validate_profile(spec.profile())


def _registry(config):
    path = ROOT / "configs/bot-sources-v1.json"
    return BotSourceRegistry(read_json(path), config["bot_runtime"]["installed_root"])


def _freeze_randomness(config):
    if "case_randomness" in config:
        return config
    return dict(config, case_randomness=[
        {"bot_seed": secrets.randbelow(2**31), "selection_key": secrets.token_hex(16)} for _ in config["seeds"]])


def _adapter(config, registry, assets, opponent, profile, seat, *, seed, directory):
    bot = config["bot_runtime"]
    return registry.training_adapter(
        opponent["executor_id"], source_id="ice", native_root=assets.root, profile=profile, seat=1-seat,
        versions=Versions.from_dict(assets.environment["versions"]), environment_id=assets.environment["environment_id"],
        opponent_id=opponent["opponent_id"], source="engineering_fixture", build_audit_path=bot["audit_path"],
        build_audit_sha256=bot["audit_sha256"], mono=bot["mono"], workspace=bot["workspace"],
        session_seconds=config["case_seconds"], runtime_parent=directory,
        bot_seed=(config["case_randomness"][config["seeds"].index(seed)]["bot_seed"]
                  if "case_randomness" in config else None))


def _freeze(config, output):
    bot = _load(config)
    config = _freeze_randomness(config)
    assets, registry = _assets(config), _registry(config)
    audited = read_json(Path(bot["audit_path"]))
    qualifications = {}
    for opponent in config["opponents"]:
        profiles = [_profile(config, opponent, seat, assets) for seat in (0, 1)]
        bindings = [_adapter(config, registry, assets, opponent, profiles[seat], seat,
                             seed=config["seeds"][0], directory=output).binding for seat in (0, 1)]
        qualifications[opponent["opponent_id"]] = {
            "period_profile_legal": True, "deck_sizes": {z: len(cards) for z, cards in opponent["deck"].items()},
            "executor_id": opponent["executor_id"], "assembly_sha256": audited["assembly_sha256"],
            "audited_executor_count": len(audited["expected_bots"]), "bindings_by_actor_seat": bindings,
            "bo3_sideboarding": {"qualified": False, "room_mode": "BO1", "native_side_transition_tested": False,
                                 "locked_client_change_side": "resubmits_existing_deck_without_swaps"}}
    return {"schema_version": 1, "kind": "locked-ice-windbot-baseline-v1", "config": config,
            "period": assets.period_context, "versions": assets.environment["versions"],
            "native_receipt_sha256": digest(assets.receipt), "ice_pin": list(PINS["ice"]),
            "actor_policy_sha256": file_sha(ROOT / "src/ygo_kito/effect_duel.py"),
            "bot_rng": "seeded_ice_program_and_decks_manager_v1", "qualifications": qualifications}


def _game(config, opponent, seed, seat, assets, adapter):
    facts = {code: {"type": row["type"], "attack": row["atk"]} for code, row in assets.rows.items()}
    actor = PublicRulePolicy(config["actor"]["policy"], seat, adapter.versions, facts)
    responses, bot_actions = [], Counter()
    started = time.monotonic()
    randomness = config["case_randomness"][config["seeds"].index(seed)] if "case_randomness" in config else {}
    with adapter.managed_engine_factory(assets.engine_factory, assets.root, scenario="effect-duel",
                                        deck_profile=adapter.profile, seed=seed,
                                        selection_key=randomness.get("selection_key")) as engine:
        request = engine.next_decision()
        while request is not None:
            if len(responses) >= config["max_decisions"] or time.monotonic() - started >= config["case_seconds"]:
                raise TimeoutError("normal duel reached its declared decision or time limit")
            player = request.observation.observer
            is_bot = player == adapter.seat
            action = adapter.choose(request) if is_bot else actor.choose(request)
            if is_bot:
                bot_actions[action.kind] += 1
            responses.append({"player": player, "request_sha256": request_digest(request), "action_id": action.action_id})
            engine.submit(ActionSelection(request.context.run_id, request.duel_id, request.decision_id, action.action_id))
            if len(responses) % 100 == 0:
                print(canonical_json({"decisions": len(responses), "turn": engine.turn,
                                      "game_seconds": time.monotonic() - started}), flush=True)
            request = engine.next_decision()
        outcome = engine.outcome
        if not outcome or not engine.events or engine.events[-1]["kind"] != 5 or engine.callback_errors:
            raise ContractError("clean native terminal evidence is missing")
        if not bot_actions:
            raise ContractError("the audited external bot did not resolve any legal choice")
        first = next((event["player"] for event in engine.events if event["kind"] == 40), None)
        if first != 0:
            raise ContractError("actual first turn differs from the frozen seat pairing")
        winner = integer(outcome["winner"], "native winner", 0, 2)
        trace = {"schema_version": 1, "kind": "registered-opponent-private-replay-v1", "name": "external-baseline",
                 "profile": adapter.profile, "seed_audit_only": seed, "selection_key_audit_only": engine._selection_seed,
                 "resources": engine.receipt, "responses": responses, "events": engine.events, "outcome": outcome,
                 "final_observations": [parse_json(canonical_json(asdict(engine._observation(p)))) for p in (0, 1)],
                 "result": {"turns": engine.turn, "life_points": engine.life_points}, "opponent_binding": adapter.binding}
    return trace, {"opponent_id": opponent["opponent_id"], "seed": seed, "actor_seat": seat,
                   "bot_seed_audit_only": randomness.get("bot_seed"),
                   "status": "draw" if winner == 2 else "win" if winner == seat else "loss",
                   "first_core_seat": first, "outcome": outcome, "turns": trace["result"]["turns"],
                   "native_decisions": len(responses), "bot_actions": dict(bot_actions), "game_seconds": time.monotonic()-started}


def _verified_private_game(assets, directory, trace, row):
    _write(directory / "private-replay.json", trace)
    started = time.monotonic()
    replay = replay_private(assets.root, trace, engine_factory=assets.engine_factory)
    if replay["replay_verified"] is not True or replay["callback_errors"]:
        raise ContractError("native replay did not reproduce the terminal evidence")
    row.update(replay_verified=True, replay_seconds=time.monotonic() - started, trace_sha256=digest(trace))
    _write(directory / "result.json", row)


def _verify_frozen_plan(current, previous):
    if previous is None:
        return
    # Process concurrency changes only the scheduling of independent cases.
    expected = {key: value for key, value in previous.items() if key != "worker_count"}
    if digest(current) != digest(expected):
        raise ContractError("current resources or case configuration differ from the frozen plan")


def run_host_bo3(config, output, *, frozen_plan=None):
    """Run the pinned executor on each effective deck chosen by the host match."""
    _load(config)
    config = _freeze_randomness(config)
    if len(config["opponents"]) != 1:
        raise ContractError("host BO3 requires one explicit locked Ice executor")
    opponent, = config["opponents"]
    bot_id = opponent["opponent_id"]
    initial = DeckParts.from_dict(opponent["deck"])
    if not initial.side:
        raise ContractError("host BO3 qualification requires explicit legal Ice Side stock")
    assets, registry = _assets(config), _registry(config)
    rules = MatchRules(assets.rows, assets.limits, assets.allowed_card_ids)
    players = (MatchParticipant("actor", DeckParts.from_dict(config["actor"]["deck"])),
               MatchParticipant(bot_id, initial))
    state = MatchState("external-ice-host-bo3", players, rules, {"period": assets.period_context}, "actor")
    initial_driver = _adapter(config, registry, assets, opponent, _profile(config, opponent, 0, assets),
                              0, seed=config["seeds"][0], directory=output)
    plan = {"kind": "locked-ice-windbot-host-bo3-v1", "config": config,
           "native_receipt_sha256": digest(assets.receipt), "actor_policy_sha256": file_sha(ROOT / "src/ygo_kito/effect_duel.py"),
           "driver_implementation_sha256": initial_driver.binding["driver_implementation_sha256"],
           "period": assets.period_context, "ice_pin": list(PINS["ice"]), "executor": opponent["executor_id"],
           "source_audit_sha256": config["bot_runtime"]["audit_sha256"], "participants": [p.deck.to_dict() for p in players],
           "seeds": config["seeds"][:3], "case_randomness": config["case_randomness"][:3],
           "side_policy": "first stock-preserving host change"}
    _verify_frozen_plan(plan, frozen_plan)
    output.mkdir(parents=True, exist_ok=False)
    _write(output/"plan.json", plan)
    games = []

    def bot_side(request):
        candidates = sideboard_candidates(request, rules, max_swaps=1, candidate_limit=16)
        for candidate in candidates:
            if candidate != request.own_current_deck:
                return candidate
        raise ContractError("no legal change from the Ice Side stock")

    def play(spec):
        profile = assets.validate_profile(spec.profile())
        actor_seat, bot_seat = spec.seat_of("actor"), spec.seat_of(bot_id)
        deck = DeckParts(tuple(profile["decks"][bot_seat]), tuple(profile["extras"][bot_seat]),
                         tuple(profile["sides"][bot_seat]))
        directory = output/f"game-{spec.game_number}"
        directory.mkdir()
        adapter = _adapter(config, registry, assets, opponent, profile, actor_seat,
                           seed=config["seeds"][spec.game_number-1], directory=directory)
        if adapter.binding["opponent_deck_sha256"] != digest(deck.to_dict()):
            raise ContractError("Ice execution was bound to a different effective deck")
        try:
            trace, row = _game(config, opponent, config["seeds"][spec.game_number-1], actor_seat, assets, adapter)
            row.update(game_number=spec.game_number, effective_deck=deck.to_dict())
            _verified_private_game(assets, directory, trace, row)
        except Exception as error:
            _write(directory / "anomaly.json", {"type": type(error).__name__, "message": str(error)})
            raise
        games.append(row)
        return GameResult(spec.game_number, row["outcome"]["winner"], row["first_core_seat"], True,
                          "locked-native-ice", row["game_seconds"], row["native_decisions"])

    runner = MatchRunner(state, play, {"actor": keep_side, bot_id: bot_side},
                         {name: (lambda request: request.participant_id) for name in state.participant_ids})
    match = runner.run()
    changed = bool(len(games) > 1 and games[1]["effective_deck"] != games[0]["effective_deck"])
    result = {"verified": match["status"] == "complete" and changed, "game_count": len(games),
              "host_sideboard_verified": changed, "client_active_sideboard_qualified": False,
              "strength_qualified": False, "match": match, "games": games}
    _write(output/"results.json", result)
    return result


def _worker(plan_path, opponent_index, seed, seat, case_dir):
    plan = read_json(plan_path)
    config = plan["config"]
    opponent = config["opponents"][opponent_index]
    assets = _assets(config)
    profile = _profile(config, opponent, seat, assets)
    adapter = _adapter(config, _registry(config), assets, opponent, profile, seat, seed=seed, directory=case_dir)
    expected = plan["qualifications"][opponent["opponent_id"]]["bindings_by_actor_seat"][seat]
    if (assets.period_context != plan["period"] or assets.environment["versions"] != plan["versions"]
            or digest(assets.receipt) != plan["native_receipt_sha256"] or adapter.binding != expected
            or file_sha(ROOT / "src/ygo_kito/effect_duel.py") != plan["actor_policy_sha256"]):
        raise ContractError("effective actor, opponent or rules differ from the frozen plan")
    try:
        trace, row = _game(config, opponent, seed, seat, assets, adapter)
    except TimeoutError as error:
        _write(case_dir / "result.json", {"status": "timeout", "error": str(error)})
        return
    except WindBotTransportError as error:
        # The current locked room reports socket timeouts as transport errors.
        message = str(error)
        if (isinstance(error.__cause__, TimeoutError) or "timed out" in message
                or ("deadline" in message and "expired" in message)):
            _write(case_dir / "result.json", {"status": "timeout", "error": str(error)})
            return
        raise
    _verified_private_game(assets, case_dir, trace, row)


def outcome_statistics(games):
    """Report descriptive Wilson bounds over all actually attempted cases."""
    counts = Counter(member(row["status"], "baseline result", RESULTS) for row in games)
    n, w = sum(counts.values()), counts["win"]
    interval = rate = None
    if n:
        z = 1.959963984540054
        rate = w/n
        center = (rate + z*z/(2*n))/(1 + z*z/n)
        half = z*math.sqrt(rate*(1-rate)/n + z*z/(4*n*n))/(1 + z*z/n)
        interval = [0. if w == 0 else center-half, 1. if w == n else center+half]
    elapsed = [row["elapsed_seconds"] for row in games]
    return {"attempted": n, **{status: counts[status] for status in RESULTS}, "win_rate": rate,
            "wilson_95_interval": interval, "elapsed_seconds_sum": sum(elapsed),
            "elapsed_seconds_median": median(elapsed) if elapsed else None}


def _attempt(case, *, output, plan_path, seconds, cancellation):
    index, name, seed, seat = case
    case_dir = output / f"{name}-{seed}-{seat}"
    case_dir.mkdir()
    worker = run_owned_process(
        [sys.executable, "-B", str(ROOT / "scripts/duel_baseline.py"), "--worker",
         str(plan_path), str(index), str(seed), str(seat), str(case_dir)],
        cwd=ROOT, log_path=case_dir / "worker.log", seconds=seconds, cancel_requested=cancellation.is_set)
    row_path = case_dir / "result.json"
    if worker["stop_reason"] == "completed" and row_path.is_file():
        row = read_json(row_path)
    else:
        row = {"status": "timeout" if worker["stop_reason"] == "timeout" else "anomaly",
               "error": worker["stop_reason"] if worker["stop_reason"] != "completed" else "missing_worker_result"}
    row.update(opponent_id=name, seed=seed, actor_seat=seat, elapsed_seconds=worker["elapsed_seconds"],
               case_directory=case_dir.name, worker=worker)
    _write(case_dir / "attempt.json", row)
    return row


def run_baseline(config, output, *, workers=1, frozen_plan=None):
    """Freeze all cases, execute each in an owned process, and retain every outcome."""
    integer(workers, "concurrent isolated native processes", 1, 8)
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    plan = _freeze(config, output)
    _verify_frozen_plan(plan, frozen_plan)
    plan["worker_count"] = workers
    plan_path = output / "frozen-plan.json"
    _write(plan_path, plan)
    cases = [(index, opponent["opponent_id"], seed, seat) for index, opponent in enumerate(config["opponents"])
             for seed in config["seeds"] for seat in (0, 1)]
    cancellation = Event()
    attempt = partial(_attempt, output=output, plan_path=plan_path, seconds=config["case_seconds"], cancellation=cancellation)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        try:
            games = list(pool.map(attempt, cases))
        except BaseException:
            cancellation.set()
            raise
    opponents = {}
    for name, qualification in plan["qualifications"].items():
        attempts = [row for row in games if row["opponent_id"] == name]
        summary = outcome_statistics(attempts)
        opponents[name] = {**qualification, **summary,
                           "normal_terminal_replays": sum(row.get("replay_verified") is True for row in attempts),
                           "by_actor_seat": {str(seat): outcome_statistics([g for g in attempts if g["actor_seat"] == seat])
                                             for seat in (0, 1)},
                           "paired_outcomes": [{"seed": seed, "actor_seat_0": a["status"], "actor_seat_1": b["status"]}
                                               for seed, a, b in zip(config["seeds"], attempts[::2], attempts[1::2], strict=True)]}
    result = {"kind": plan["kind"], "plan_sha256": digest(plan), "games": games, "opponents": opponents,
              "elapsed_seconds": time.monotonic() - started, "game_count": len(games), "worker_count": workers,
              "verified": all(row.get("replay_verified") is True for row in games),
              "actor_policy": config["actor"]["policy"], "optimizer_steps": 0, "strength_qualified": False}
    _write(output / "results.json", result)
    return result
