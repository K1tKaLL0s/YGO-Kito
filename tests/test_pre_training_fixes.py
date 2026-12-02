from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import torch

from tests.fixtures import synthetic_cb_mainline
from ygo_kito import scenario_course_host as host_mod
from ygo_kito.basic_cb_inference import inference_requirements
from ygo_kito.build_contracts import BuildTask, DeckParts, digest
from ygo_kito.build_semantics import route_task, validate_counts
from ygo_kito.course_admission_policy import CourseAdmissionPolicy, load_course_admission_policy
from ygo_kito.course_game_adapter import CourseBotRuntime, CourseGameAdapter
from ygo_kito.course_models import CourseModels
from ygo_kito.cpu_training import CpuTrainingConfig
from ygo_kito.data_isolation import DataIndex
from ygo_kito.duel_model import DuelModelConfig
from ygo_kito.duel_planning import plans_from_construction
from ygo_kito.lora import AdapterConfig
from ygo_kito.match_runner import MatchParticipant, MatchRules, MatchState
from ygo_kito.period_runtime import PeriodBuildAssets
from ygo_kito.scenario_course import ScenarioCourse
from ygo_kito.training_admission import TrainingAdmissionDeferred, verified_conditional_basic_cb
from ygo_kito.validation import ContractError


REPO_ROOT = Path(__file__).resolve().parents[1]


def _course_task_and_fake_assets():
    versions = {key: "fixture-" + key for key in ("core", "scripts", "cards", "protocol", "card_pool", "banlist")}
    rows = {c: {"id": c, "alias": 0, "ot": 1, "type": 17, "level": 4, "atk": 1500, "def": 1200, "race": 1, "attribute": 1, "setcode": 0, "name": f"Card {c}", "desc": ""}
            for c in range(1, 30)}
    rows[100] = {"id": 100, "alias": 0, "ot": 1, "type": 0x800001, "level": 4, "atk": 2200, "def": 1800, "race": 1, "attribute": 1, "setcode": 0, "name": "Card 100", "desc": "4星怪兽×2"}
    rows[2].update(type=33, desc="这个卡名的①效果1回合只能使用1次。①：自己主要阶段才能发动。这张卡从手卡特殊召唤。")
    task = BuildTask.from_dict({
        "schema_version": 4,
        "task_id": "pretrain-course-fixture",
        "source": "engineering_fixture",
        "candidate_budget": 16,
        "environment": {"environment_id": "period-runtime-2022-07", "authority": "custom", "release_cutoff": "2022-09-30", "versions": versions},
        "goal": {
            "kind": "deck_constraints",
            "constraints": [{
                "id": "main-members",
                "zones": ["main"],
                "predicate": {"field": "card_ids", "value": list(range(1, 20))},
                "minimum": 40,
                "maximum": 40,
            }],
            "preferences": [],
        },
        "sizes": {"main": 40, "extra": 1, "side": 2},
        "pool": list(range(1, 25)) + [100],
        "requirements": [],
        "annotations": [{"tag": "fixture\u00b7controlled", "layer": "engineering_goal", "source": "unit-fixture", "subject": "self", "condition": "pure data"}],
    })
    main = tuple(c for c in range(1, 14) for _ in range(3)) + (14,)
    deck = DeckParts(main, (100,), (15, 16))
    assets = SimpleNamespace(
        rows=rows,
        limits={c: 3 for c in rows},
        allowed_card_ids=frozenset(rows),
        period_id="2022-07",
        adapter_revision=5,
        period_context={"period_id": "2022-07", "release_cutoff": "2022-09-30"},
        receipt={"resources": {"cards": "a" * 64, "banlist": "b" * 64, "scripts": "c" * 64, "client_protocol": "d" * 64}, "source_commits": {"core": "e" * 40}},
        environment={"environment_id": "period-runtime-2022-07", "versions": versions},
        validate=lambda t, d: None,
        check_task=lambda t: None,
        effect_lua_source=None,
        facts=lambda code: [
            rows[code]["atk"] / 10000,
            rows[code]["def"] / 10000,
            (rows[code]["level"] & 0xFF) / 12,
            float(bool(rows[code]["type"] & 1)),
            float(bool(rows[code]["type"] & 0x10)),
            float(bool(rows[code]["type"] & (0x40 | 0x2000 | 0x800000 | 0x4000000))),
        ],
        validate_counts=lambda t, d: validate_counts(t, d, SimpleNamespace(rows=rows)),
        root=REPO_ROOT,
        environment_for=lambda _: {"environment_id": "period-runtime-2022-07", "versions": versions, "authority": "custom", "release_cutoff": "2022-09-30"},
    )
    return task, deck, assets


def _make_verified_cb(task, deck, assets, *, opening=(1, 2), derived_task=None):
    if derived_task is None:
        raw = task.to_dict()
        raw["task_id"] = "basic-cb-" + digest(deck.to_dict())[:8]
        raw["goal"]["route_goal"] = {
            "kind": "xyz_summon",
            "card_id": 100,
            "starting_conditions": {"player": 0, "turn": 1, "requires_opening_hand": list(opening)},
        }
        raw["requirements"] = inference_requirements(task, deck, raw["goal"])
        derived = BuildTask.from_dict(raw)
    else:
        derived = derived_task
        opening = tuple(((derived.goal.get("route_goal") or {}).get("starting_conditions") or {}).get("requires_opening_hand") or opening)
    target_card_id = (derived.goal.get("route_goal") or {}).get("card_id", 100)
    mat_a = opening[0] if opening else 1
    mat_b = opening[1] if len(opening) > 1 else (opening[0] if opening else 2)
    native_task = route_task(derived)
    subject = digest(deck.to_dict())
    assumption = {
        "mode": "hypothetical_exact_hand_v1",
        "player": 0,
        "hand": list(opening),
        "unspecified_hand_resources": 0,
        "opening_probability_evaluated": False,
    }
    responses = [{"player": 0, "request_sha256": "a" * 64, "action_id": "offered-action-fixture"}]
    events = [{"kind": 62, "public_summoning_card": target_card_id, "player": 0}, {"kind": 63}]
    observation = {
        "observer": 0, "turn_player": 0, "turn": 1, "phase": "main1",
        "life_points": [8000, 8000], "hand_counts": [0, 5], "deck_counts": [38, 35],
        "cards": [
            {"ref": "target", "owner": 0, "controller": 0, "zone": "monster", "visibility": "public", "card_id": target_card_id, "material_count": 2},
            {"ref": "material-a", "owner": 0, "controller": 0, "zone": "overlay", "visibility": "public", "card_id": mat_a, "attached_to": "target"},
            {"ref": "material-b", "owner": 0, "controller": 0, "zone": "overlay", "visibility": "public", "card_id": mat_b, "attached_to": "target"},
        ],
    }
    discovered_intents = [
        {"operation": "select", "card_ids": list(opening) if opening else [mat_a, mat_b]},
        {"operation": "special_summon", "card_ids": [target_card_id]},
    ]
    scope = synthetic_cb_mainline(discovered_intents)
    native = {
        "status": "verified_success",
        "card_list_legal": True,
        "task_sha256": native_task.sha256,
        "deck_sha256": subject,
        "starting_condition": native_task.goal["starting_conditions"],
        "random_dependency": "controlled own hand",
        "core_attempts": [{"seed_audit_only": 7, "declared_opening_condition_met": True, "opening_assumption": deepcopy(assumption)}],
        "responses": responses,
        "core_event_kinds": [62, 63],
        "trajectory_sha256": digest(responses),
        "elapsed_seconds": 0.1,
        "unmet": [],
        "route_evidence": {
            "driver": "bounded-public-dto-route-search-v1",
            "opponent": "neutral-pass-engineering-only",
            "conditional_only": True,
            "opening_assumption": assumption,
            "material_preference": "public-fact-ranked",
            "sum_choices": [],
            "final_observation": observation,
            "core_event_audit_not_policy_input": events,
            "versions": native_task.environment["versions"],
            "basic_cb_scope": deepcopy(scope),
            "exploration": {
                "branches_executed": 1,
                "branch_budget": 24,
                "nodes_expanded": 1,
                "intent_schema_version": 2,
                "prewritten_route_supplied": False,
                "failed_branches": [],
                "discovered_intents": [{"operation": "select", "card_ids": list(opening)}, {"operation": "special_summon", "card_ids": [100]}],
            },
        },
    }
    proof = {
        "status": "constraints_and_route_verified",
        "task_sha256": derived.sha256,
        "deck_sha256": subject,
        "effect_execution_verified": True,
        "competitive_strength_verified": False,
        "constraints": {
            "status": "constraints_satisfied",
            "task_sha256": derived.sha256,
            "deck_sha256": subject,
            "versions": derived.environment["versions"],
            "counts": validate_counts(derived, deck, assets),
        },
        "native_route": native,
    }
    cb = {
        "scope_version": scope["version"],
        "status": "routes_inferred",
        "task_sha256": task.sha256,
        "subject_deck_sha256": subject,
        "inference_completed": True,
        "initial_state_mode": "hypothetical_exact_hand_v1",
        "opening_probability_evaluated": False,
        "routes": [{"task": derived.to_dict(), "proof": proof, "mainline": deepcopy(scope)}],
    }
    return cb, proof


def _make_course_models(task, assets, *, duel_terminal_outcomes=True, root=None):
    adapters = {
        r: AdapterConfig(
            "course-" + r,
            r,
            ("head.0",) if r.startswith("build_") else ("value_head.2",) if r == "duel" else ("route_head",),
            rank=1,
            max_updates=8,
        )
        for r in ("build_goal", "build_optimizer", "duel", "coordinator")
    }
    cfg = CpuTrainingConfig(
        model=DuelModelConfig(width=8, card_width=4, heads=2, feedforward=16),
        game_seeds=tuple(range(100, 130)),
        batch_size=1,
        episode_seconds=30,
    )
    binding = {
        "kind": "synthetic-fresh-course-not-trained",
        "learning_stage": "base",
        "duel_terminal_outcomes": duel_terminal_outcomes,
        "construction_theme_ids": ["setcode-181"],
    }
    return CourseModels.initialize(task, assets, cfg, adapters, root or REPO_ROOT, None, tuple(assets.rows), binding), binding


def _dummy_bot_runtime(root):
    reg = SimpleNamespace(lock={"bots": []}, inventory={"inventory_sha256": "a" * 64})
    obj = object.__new__(CourseBotRuntime)
    object.__setattr__(obj, "registry", reg)
    object.__setattr__(obj, "workspace", Path(root).resolve())
    object.__setattr__(obj, "source_id", "ice")
    object.__setattr__(obj, "executor_id", "TearlamentsExecutor")
    object.__setattr__(obj, "audit", {"path": "audit.json", "sha256": "a" * 64})
    object.__setattr__(obj, "qualification", {"path": "qual.json", "sha256": "b" * 64})
    object.__setattr__(obj, "qualification_profile", {"path": "prof.json", "sha256": "c" * 64})
    object.__setattr__(obj, "mono", "/usr/bin/mono")
    object.__setattr__(obj, "opponent_id", "bot")
    object.__setattr__(obj, "source", "engineering_fixture")
    object.__setattr__(obj, "variant_root", None)
    object.__setattr__(obj, "session_seconds", 60.0)
    return obj


class PreTrainingFixesTests(unittest.TestCase):
    def test_host_spec_validates_new_fields_and_run_binds_admission_policy(self):
        template = json.loads((REPO_ROOT / "configs/scenario-course-template-v1.json").read_text(encoding="utf-8"))
        for key in ("active_environment", "bootstrap_task", "duel_config", "adapter_configs", "available_cards", "course"):
            template[key] = {"path": "explicit-fixture.json", "sha256": "a" * 64}
        template["native_root"] = "native-fixture"
        template["source_group"] = None
        template["initialization_mode"] = "fresh"
        template["learning_stage"] = "base"
        template["duel_terminal_outcomes"] = True
        template["required_stages"] = ["bots-bo1"]
        for b in template["bots"]:
            b.update(executor_id="TearlamentsExecutor", installed_root="sources-fixture", mono="/usr/bin/mono", weight=5, cross_era_sparring=True)
            for key in ("lock", "audit", "qualification", "qualification_profile", "deck"):
                b[key] = {"path": key + "-fixture.json", "sha256": "d" * 64}
        host_mod.validate_host_spec(template)

        bad_stages = deepcopy(template)
        bad_stages["required_stages"] = ["common-decks-bo3"]
        with self.assertRaises(ContractError):
            host_mod.validate_host_spec(bad_stages)

        bad_weight = deepcopy(template)
        bad_weight["bots"][0]["weight"] = 0
        with self.assertRaises(ContractError):
            host_mod.validate_host_spec(bad_weight)

        # Verify ScenarioCourseHost.run() attaches CourseAdmissionPolicy rather than leaving comparison_policy=None.
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state"
            state.mkdir()
            h = object.__new__(host_mod.ScenarioCourseHost)
            h.spec = {"resume": False}
            h.spec_sha256 = "e" * 64
            h._storage_envelope = None
            fake_models = SimpleNamespace()
            fake_assets = SimpleNamespace()
            fake_cfg = {"course_id": "c-1", "data_index_storage": None}
            bound = []
            fake_course = SimpleNamespace(
                bind_admission_policy=lambda policy: bound.append(policy),
                restore_latest=lambda: None,
                run=lambda max_matches=None, purpose="train": {"desired": "ready", "matches": 0},
            )
            h.preflight = lambda: {"status": "ready"}
            h._prepared = (fake_models, fake_assets, fake_cfg, {}, state, [])
            with patch("ygo_kito.scenario_course.ScenarioCourse", return_value=fake_course):
                out = h.run(max_matches=1)
            self.assertEqual(out["status"], "bounded_invocation_finished")
            self.assertEqual(len(bound), 1)
            self.assertIsInstance(bound[0], CourseAdmissionPolicy)

    def test_course_models_explicit_terminal_outcomes_init_and_roundtrip(self):
        task, _, assets = _course_task_and_fake_assets()
        models, binding = _make_course_models(task, assets, duel_terminal_outcomes=True)
        self.assertIsNotNone(models.duel.model.terminal_outcome_head)
        saved = models.save_state()
        restored = CourseModels.from_state(saved, assets=assets, expected_binding=binding)
        self.assertIsNotNone(restored.duel.model.terminal_outcome_head)
        models.restore_state(saved, assets=assets, expected_binding=binding)
        self.assertEqual(restored.versions(), models.versions())

        wrong_binding = dict(binding, duel_terminal_outcomes=False)
        with self.assertRaises(ContractError):
            CourseModels.from_state(saved, assets=assets, expected_binding=wrong_binding)

    def test_weighted_paired_scheduling_covers_both_first_seats_fairly(self):
        task, deck, assets = _course_task_and_fake_assets()
        models, _ = _make_course_models(task, assets, duel_terminal_outcomes=True)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rt = _dummy_bot_runtime(root)
            bots = {
                "bot-heavy": {"runtime": rt, "deck": deck, "stage": "bots-bo1", "purpose": "train",
                              "first_order": "always_first", "source": "engineering_fixture",
                              "coverage_label": "modern", "weight": 5},
                "bot-light": {"runtime": rt, "deck": deck, "stage": "bots-bo1", "purpose": "train",
                              "first_order": "always_first", "source": "engineering_fixture",
                              "coverage_label": "legacy", "weight": 1},
            }
            cfg = {
                "course_id": "weighted-schedule-test", "period_id": "2022-07", "mode": "fixed_theme",
                "pilot_mean_seconds": 60, "training_seeds": list(range(100, 130)),
                "evaluation_pairs": {"validation": [[200, 201]], "final_eval": [[300, 301]]},
                "matches_per_invocation": 12, "wall_seconds": 3600, "allocated_gpu_count": 0,
                "fixed_deck": None, "construction_theme_ids": ["setcode-181"], "initial_first": "alternate",
                "evaluation_matches": 1, "opponent_side": "keep_original_baseline",
            }
            course = ScenarioCourse(models, assets=assets, data_index=DataIndex(root / "idx"),
                                    config=cfg, state_root=root / "state", bots=bots)
            course.deck = deck
            course.construction = {"construction_passed": True, "best": {"deck": deck.to_dict(), "basic_cb": None}}
            seen = []
            with patch.object(course, "_require_training_admission", return_value={"status": "admitted"}):
                for idx in range(12):
                    course._start_match("train")
                    match = course.pending["state"]
                    seen.append((course.pending["bot_id"], match.initial_first_participant_id))
                    course.pending = None
                    course.records.append({"purpose": "train", "complete": True, "format": "bo1", "match_id": f"m-{idx}"})

            counts = Counter(seen)
            self.assertEqual(counts[("bot-heavy", "actor")], 5)
            self.assertEqual(counts[("bot-heavy", "opponent")], 5)
            self.assertEqual(counts[("bot-light", "actor")], 1)
            self.assertEqual(counts[("bot-light", "opponent")], 1)

    def test_cross_era_sparring_allows_unrestricted_opponent_while_keeping_actor_strict(self):
        task, actor_deck, assets = _course_task_and_fake_assets()
        rules = MatchRules(assets.rows, {**assets.limits, 19: 1, 20: 0}, frozenset(range(1, 20)) | {100})
        opp_deck = DeckParts((20,) * 3 + actor_deck.main[3:], actor_deck.extra, actor_deck.side)

        with self.assertRaises(ContractError):
            MatchState("m-bad-actor", (MatchParticipant("actor", opp_deck), MatchParticipant("opponent", actor_deck)),
                       rules, {"purpose": "train"}, "actor", unrestricted_opponent_ids=("opponent",))
        state = MatchState("m-cross-era", (MatchParticipant("actor", actor_deck), MatchParticipant("opponent", opp_deck)),
                           rules, {"purpose": "train", "cross_era_opponent": True}, "actor",
                           unrestricted_opponent_ids=("opponent",))
        state.record_game(state.issue_game_spec(),
                          SimpleNamespace(game_number=1, winner_core_seat=0, actual_first_core_seat=0,
                                          terminal=True, evidence_source="fixture", elapsed_seconds=1.0,
                                          native_decisions=1, anomaly=None)
                          if False else __import__("ygo_kito.match_runner", fromlist=["GameResult"]).GameResult(
                              1, 0, 0, True, "fixture", 1.0, 1))
        state.submit_sideboards({"actor": actor_deck, "opponent": opp_deck})
        restored = MatchState.from_dict(state.to_dict(), rules=rules, expected_binding=state.binding)
        self.assertEqual(restored.summary()["game_attempts"], 1)

    def test_bo3_sideboard_resolves_verified_cb_and_passes_real_admission(self):
        task, deck, assets = _course_task_and_fake_assets()
        assets.validate = lambda t, d: None
        cb1, _ = _make_verified_cb(task, deck, assets, opening=(1, 2))
        self.assertTrue(verified_conditional_basic_cb(task, deck, cb1, assets=assets))

        from ygo_kito.construction_layer_flow import normalize_function_uses
        from ygo_kito.construction_progress import host_construction_quality
        from ygo_kito.construction_quality import evaluate_functional_quality
        from ygo_kito.effect_mechanisms import MechanismCatalog

        models, _ = _make_course_models(task, assets, duel_terminal_outcomes=True)
        catalog = MechanismCatalog(assets, task.pool)
        q_policy = host_construction_quality(task, catalog=catalog)[0]
        models.kernel.quality_for_task = lambda _t: (q_policy, "unit-test-policy")
        layers = {"axis": {"task": task.to_dict(), "inventory": deck.to_dict(), "logic": None}}
        facts = normalize_function_uses(task, deck, catalog, policy=q_policy)
        quality = evaluate_functional_quality(layers, policy=q_policy, facts=facts)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rt = _dummy_bot_runtime(root)
            bots = {
                "bots-bo1": {"runtime": rt, "deck": deck, "stage": "bots-bo1", "purpose": "train",
                             "first_order": "always_first", "source": "engineering_fixture", "coverage_label": "bo1"},
                "common-decks-bo3": {"runtime": rt, "deck": deck, "stage": "common-decks-bo3", "purpose": "train",
                                     "first_order": "always_first", "source": "engineering_fixture", "coverage_label": "bo3"},
            }
            cfg = {
                "course_id": "bo3-sideboard-real-cb", "period_id": "2022-07", "mode": "fixed_theme",
                "pilot_mean_seconds": 60, "training_seeds": list(range(100, 130)),
                "evaluation_pairs": {"validation": [[200, 201]], "final_eval": [[300, 301]]},
                "matches_per_invocation": 1, "wall_seconds": 3600, "allocated_gpu_count": 0,
                "fixed_deck": None, "construction_theme_ids": ["setcode-181"], "initial_first": "alternate",
                "evaluation_matches": 1, "opponent_side": "keep_original_baseline",
            }
            course = ScenarioCourse(models, assets=assets, data_index=DataIndex(root / "idx"),
                                    config=cfg, state_root=root / "state", bots=bots)
            policy = load_course_admission_policy(course)
            course.bind_admission_policy(policy)
            course.deck = deck
            course.construction = {
                "construction_passed": True,
                "task_verified": True,
                "task_goal_sha256": digest(task.goal),
                "best": {
                    "deck": deck.to_dict(),
                    "basic_cb": cb1,
                    "layer_evaluation": layers,
                    "quality_evaluation": quality,
                    "construction_gate": {"version": "construction-before-cb-v3", "status": "passed", "candidate_version": 1},
                },
                "basic_cb": cb1,
            }
            # Fast-forward counters to BO3 stage cleanly.
            course.records = [{"complete": True, "purpose": "train", "format": "bo1", "games": []} for _ in range(1000)]

            def side_verifier(derived_task, target_deck, current_assets, **limits):
                _, proof = _make_verified_cb(task, target_deck, current_assets, derived_task=derived_task)
                return proof

            course._sideboard_cb_verifier = side_verifier
            course._start_match("train")
            match = course.pending["state"]

            # Game 1 admits original deck.
            v1 = course._require_training_admission(match._current["actor"], "train")
            self.assertEqual(v1["status"], "admitted")
            g1 = match.issue_game_spec()
            from ygo_kito.match_runner import GameResult
            match.record_game(g1, GameResult(1, g1.seat_of("actor"), 0, True, "fixture", 1.0, 2))

            # Legal sideboard swap changes actor main[0] -> side[0].
            swapped_main = (deck.side[0],) + deck.main[1:]
            swapped_side = (deck.main[0],) + deck.side[1:]
            swapped_deck = DeckParts(swapped_main, deck.extra, swapped_side)
            match.submit_sideboards({"actor": swapped_deck, "opponent": deck})
            match.choose_next_first("opponent", "opponent")

            # Game 2 real admission WITHOUT any mock on require_training_admission!
            with patch("ygo_kito.extra_routes.engine_for_goal", return_value=None):
                v2 = course._require_training_admission(match._current["actor"], "train")
            self.assertEqual(v2["status"], "admitted")
            self.assertEqual(v2["admission_mode"], "bo3_sideboard")
            resolved_cb = course._resolve_deck_basic_cb(swapped_deck)
            self.assertEqual(resolved_cb["subject_deck_sha256"], digest(swapped_deck.to_dict()))
            plan_c = {"best": {"deck": swapped_deck.to_dict(), "basic_cb": resolved_cb}, "basic_cb": resolved_cb, "task_goal_sha256": digest(task.goal)}
            self.assertGreater(len(plans_from_construction(task, plan_c, deck=swapped_deck)), 0)

            # Fail closed if sideboard CB inference is missing/blocked for another swap.
            swapped_deck_2 = DeckParts((deck.side[1],) + deck.main[1:], deck.extra, (deck.main[0], deck.side[0]))
            course._sideboard_cb_verifier = lambda t, d, a, **k: {"status": "failed"}
            with self.assertRaises(TrainingAdmissionDeferred):
                course._require_training_admission(swapped_deck_2, "train")

    def test_windbot_71_distribution_and_cloud_training_scripts_dry_run(self):
        dist = json.loads((REPO_ROOT / "configs/windbot-opponent-distribution-v1.json").read_text(encoding="utf-8"))
        bots = dist["opponents"]
        self.assertEqual(len(bots), 71)
        self.assertEqual(len({b["executor_id"] for b in bots}), 71)
        self.assertAlmostEqual(dist["bo3_self_play_mix_ratio"], 0.25)

        tier_counts = Counter(b["tier"] for b in bots)
        tier_weights = Counter()
        for b in bots:
            tier_weights[b["tier"]] += b["weight"]
        self.assertEqual(dict(tier_counts), {"modern_2207_plus": 23, "mid_era_competitive": 23, "legacy_classic": 25})
        self.assertEqual(dict(tier_weights), {"modern_2207_plus": 115, "mid_era_competitive": 46, "legacy_classic": 25})
        self.assertEqual(sum(tier_weights.values()), 186)

        with tempfile.TemporaryDirectory() as tmp:
            trial_out = Path(tmp) / "trial.json"
            proc1 = subprocess.run(
                [sys.executable, str(REPO_ROOT / "cloud_training/trial_10_games.py"), "--dry-run", "--output", str(trial_out)],
                capture_output=True, text=True, check=False, timeout=30,
            )
            self.assertEqual(proc1.returncode, 0, msg=proc1.stdout + proc1.stderr)
            t_payload = json.loads(trial_out.read_text(encoding="utf-8"))
            self.assertTrue(t_payload["ok"])
            self.assertEqual(t_payload["plan"]["schedule"]["scheduled_matches"], 10)
            for seat in t_payload["plan"]["schedule"]["per_bot_seat_balance"].values():
                self.assertEqual(seat["actor_first"], 1)
                self.assertEqual(seat["opponent_first"], 1)

            full_out = Path(tmp) / "full.json"
            proc2 = subprocess.run(
                [sys.executable, str(REPO_ROOT / "cloud_training/full_formal_training.py"), "--dry-run", "--period", "2022-07", "--output", str(full_out)],
                capture_output=True, text=True, check=False, timeout=30,
            )
            self.assertEqual(proc2.returncode, 0, msg=proc2.stdout + proc2.stderr)
            f_payload = json.loads(full_out.read_text(encoding="utf-8"))
            self.assertTrue(f_payload["ok"])
            self.assertEqual(f_payload["plan"]["stages"][0]["schedule"]["eligible_bot_count"], 71)
            self.assertEqual(f_payload["plan"]["stages"][0]["schedule"]["scheduled_matches"], 600)
            self.assertEqual(f_payload["plan"]["stages"][1]["self_play_target_matches"], 100)
            self.assertEqual(f_payload["plan"]["stages"][1]["windbot_target_matches"], 300)

            proc_deferred = subprocess.run(
                [sys.executable, str(REPO_ROOT / "cloud_training/full_formal_training.py"), "--dry-run", "--period", "2026-10"],
                capture_output=True, text=True, check=False, timeout=30,
            )
            self.assertNotEqual(proc_deferred.returncode, 0)

            proc_held = subprocess.run(
                [sys.executable, str(REPO_ROOT / "cloud_training/trial_10_games.py")],
                capture_output=True, text=True, check=False, timeout=30,
            )
            self.assertNotEqual(proc_held.returncode, 0)


if __name__ == "__main__":
    unittest.main()
