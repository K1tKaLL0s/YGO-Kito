"""Actual course/model/checkpoint wiring with an explicitly fake native/bot host.

The adapter performs its real neural inference, indexed admission and LoRA PPO
step. The engine and C# room come from the existing CPU fixture; these results
are not core/C# execution, historical qualification or training ability.
"""
from copy import deepcopy
from dataclasses import replace
import json
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import torch

from tests.test_autonomous_construction import fixture
import tests.test_course_game_adapter as adapter_fixtures
from ygo_kito.build_contracts import BuildTask, DeckParts, digest
from ygo_kito.contracts import DecisionRequest, validate_selection
from tests.fixtures import request as decision_payload
from ygo_kito.course_game_adapter import CourseTrainingConfig
from ygo_kito.course_models import CourseModels
from ygo_kito.duel_model import DuelModelConfig
from ygo_kito.lora import AdapterConfig
from ygo_kito.match_runner import GameResult
from ygo_kito.scenario_course import (ScenarioCourse, migrate_training_attempt_state,
    validate_training_attempt_state)
from ygo_kito.cpu_training import CpuTrainer
from ygo_kito.validation import ContractError


class ScenarioConstructionCompletionTests(unittest.TestCase):
    """Actual course admission with synthetic kernel results; no games/updates."""
    def course(self, status, *, completed=True, cb_verified=False):
        course = object.__new__(ScenarioCourse)
        deck = DeckParts((1,)*40)
        result = {'best': {'deck': deck.to_dict()}, 'task_verified': True, 'construction_passed': True,
            'cb_verified': cb_verified, 'basic_cb': {'status': status, 'inference_completed': completed,
                'routes': [{'fixture': 'synthetic-route-only'}] if cb_verified else []}}
        selection = {'status': 'model_selected_task', 'candidate_id': 'first-model-choice'}
        kernel = Mock()
        kernel.selections = {selection['candidate_id']: selection}
        kernel.archived_workflow = None
        kernel.propose_tasks.return_value = {'candidates': [selection, {'candidate_id': 'alternative'}]}
        kernel.select_task.return_value = selection
        kernel.run_selected.side_effect = lambda *args, **kwargs: deepcopy(result)
        course.models = SimpleNamespace(kernel=kernel)
        course.root=Path('synthetic-unused-root');course.save=Mock()
        course.rules = SimpleNamespace(validate=Mock())
        course.selection, course.deck, course.events = None, None, []
        return course, kernel, result, selection, deck

    def test_unknown_inference_preserves_the_goal_without_admitting_a_training_match(self):
        c, kernel, _, selection, _ = self.course('bounded_inference_unknown')
        with self.assertRaisesRegex(ContractError, 'Construction suspended'):
            c._construct()
        self.assertEqual(c.selection, selection)
        self.assertIsNone(c.deck)
        self.assertEqual(c.desired, 'paused')
        self.assertTrue(c.construction['task_verified']); self.assertFalse(c.construction['cb_verified'])
        self.assertEqual(c.construction['basic_cb']['routes'], [])
        self.assertEqual(kernel.run_selected.call_count,1)
        self.assertEqual(kernel.run_selected.call_args.args,(selection,))
        self.assertEqual(c.events, [])
        with self.assertRaisesRegex(ContractError, 'Construction suspended'):
            c._construct(feedback=({'source': 'duel', 'message': 'synthetic feedback'},))
        kernel.select_task.assert_called_once()
        self.assertIsNone(kernel.run_selected.call_args.kwargs['base'])
        self.assertEqual(c.selection, selection)

    def test_not_run_cannot_be_admitted_by_a_route_success_flag(self):
        for selected in (False, True):
            c, _, _, selection, _ = self.course('not_run', completed=False, cb_verified=True)
            if selected: c.selection = selection
            with self.subTest(selected=selected), self.assertRaisesRegex(ContractError, 'Construction suspended'):
                c._construct()
            self.assertIsNone(c.deck)

    def test_routes_found_remain_distinct_from_completed_unknown(self):
        c, _, _, _, deck = self.course('routes_inferred', cb_verified=True)
        c._construct()
        self.assertEqual(c.deck, deck); self.assertTrue(c.construction['cb_verified'])
        self.assertTrue(c.construction['basic_cb']['routes'])

    def test_task_validation_and_construction_gate_are_required_even_with_route_evidence(self):
        for missing in ('task_verified', 'construction_passed'):
            c, _, result, selection, _ = self.course('routes_inferred', cb_verified=True)
            c.selection = selection; result[missing] = False
            with self.subTest(missing=missing), self.assertRaises(ContractError): c._construct()
            self.assertIsNone(c.deck)

    def test_pending_learning_receipt_is_in_the_saved_construction(self):
        c,_,_,_,_=self.course('not_run',completed=False)
        def learn(course,result,**kwargs):result['optimizer_learning']={'status':'synthetic-consumed'}
        with patch('ygo_kito.construction_learning.consume_optimizer_slice',side_effect=learn):
            with self.assertRaises(ContractError):c._construct(learn=True)
        self.assertEqual(c.construction['optimizer_learning']['status'],'synthetic-consumed')
        c.save.assert_called_once()


class TrainingAttemptMigrationTests(unittest.TestCase):
    def legacy(self):
        observed = {"training_cursor": 45, "model_sha256": "a"*64, "lora": None,
                    "observed_optimizer_step_max": 45}
        receipt = {"before": deepcopy(observed), "after": deepcopy(observed), "status": "failed_or_uncertain",
            "sample_completed": False, "model_update_started": False, "model_update_completed": False,
            "retry_allowed": False, "observations": {"constructor_completed": True},
            "observed_sampler_cursor": 45, "observed_sampler_updates": 45,
            "error": {"type": "NativeError", "message": "CPU sample budget exhausted; no terminal reward/update claimed"}}
        return {"models": {"adapters": {}, "cursors": {"duel_episodes": 45, "duel_updates": 45}}, "pending": None,
            "records": [{"match_id": "legacy-train-46", "purpose": "train", "complete": False, "winner": None,
                "games": [{"terminal": False, "completed": False, "winner_participant_id": None}], "receipts": [receipt]}]}

    def test_legacy_known_no_update_budget_requires_exact_acknowledgment_and_keeps_original_record(self):
        saved = self.legacy(); original = deepcopy(saved)
        with self.assertRaisesRegex(ContractError, "exact explicit acknowledgments"):
            migrate_training_attempt_state(saved)
        migrated = migrate_training_attempt_state(saved, acknowledged_compute_truncations=("legacy-train-46",))
        self.assertEqual(saved, original)
        self.assertEqual(migrated["next_cursor"], 46)
        ack = migrated["legacy_acknowledgments"][0]
        self.assertEqual(ack["record_sha256"], digest(saved["records"][0]))
        self.assertFalse(ack["partial_game_available"]); self.assertFalse(ack["automatic_replay"])

    def test_uncertain_or_changed_optimizer_transaction_cannot_be_acknowledged_as_compute_truncation(self):
        for mutation in ("model_update_started", "error", "optimizer"):
            saved = self.legacy(); receipt = saved["records"][0]["receipts"][0]
            if mutation == "model_update_started": receipt[mutation] = True
            elif mutation == "error": receipt[mutation]["message"] = "unrelated native protocol failure"
            else: receipt["after"]["observed_optimizer_step_max"] = 46
            with self.subTest(mutation=mutation), self.assertRaisesRegex(ContractError, "not a proven"):
                migrate_training_attempt_state(saved, acknowledged_compute_truncations=("legacy-train-46",))

    def test_corrected_flow_offset_keeps_archived_anomaly_and_only_acknowledges_current_46(self):
        saved = self.legacy(); last = saved["records"][0]
        prior = [{"match_id": "legacy-train-"+str(i), "purpose": "train", "complete": True}
                 for i in range(1, 25)]
        prior.append({"match_id": "legacy-train-25", "purpose": "train", "complete": False,
                      "status": "aborted", "receipts": []})
        active = [{"match_id": "legacy-train-"+str(i), "purpose": "train", "complete": True}
                  for i in range(26, 46)]
        saved["records"] = prior + active + [last]
        saved["binding"] = {"config": {"training_record_offset": 25}}
        original = deepcopy(saved)
        attempts = migrate_training_attempt_state(saved, acknowledged_compute_truncations=("legacy-train-46",))
        validate_training_attempt_state(saved, attempts, max_attempts=100)
        self.assertEqual(sum(not r["complete"] for r in saved["records"]), 2)
        self.assertEqual(attempts["next_cursor"], 46)
        self.assertEqual([a["match_id"] for a in attempts["legacy_acknowledgments"]], ["legacy-train-46"])
        self.assertEqual(saved, original)
        saved["records"][25]["complete"] = False
        with self.assertRaisesRegex(ContractError, "exact explicit acknowledgments"):
            migrate_training_attempt_state(saved, acknowledged_compute_truncations=("legacy-train-46",))

    def test_corrected_flow_offset_cannot_hide_records_beyond_the_saved_boundary(self):
        saved = self.legacy(); saved["binding"] = {"config": {"training_record_offset": 2}}
        with self.assertRaisesRegex(ContractError, "corrected-flow record offset"):
            migrate_training_attempt_state(saved)

    def test_sample_cursor_without_an_actual_update_is_not_a_resumable_boundary(self):
        saved = self.legacy(); saved['models']['cursors']['duel_episodes'] = 46
        with self.assertRaisesRegex(ContractError, 'actual update boundary'):
            migrate_training_attempt_state(saved, acknowledged_compute_truncations=('legacy-train-46',))

    def host_receipt(self, cursor, successful, game, *, truncated):
        before = {"training_cursor": successful, "model_sha256": "a"*64, "lora": None,
                  "observed_optimizer_step_max": successful}
        after = deepcopy(before)
        if not truncated:
            after.update(training_cursor=successful+1, model_sha256="b"*64, observed_optimizer_step_max=successful+1)
        return {"kind": "course-small-game-host-receipt", "game_number": game,
            "sampling_attempt_cursor": cursor, "next_sampling_attempt_cursor": cursor+1,
            "status": "compute_truncated" if truncated else "completed",
            "termination_kind": "compute_budget" if truncated else None,
            "sample_completed": not truncated, "model_update_started": not truncated,
            "model_update_completed": not truncated, "before": before, "after": after,
            "observed_sampler_cursor": successful, "observed_sampler_updates": successful,
            "resource_boundary": {"kind": "compute_budget"},
            "partial_game": {"path": "partial-game-"+"a"*40+".json", "bytes": 1, "sha256": "0"*64,
                "training_eligible": False, "native_continuation_available": False} if truncated else None}

    def test_next_cursor_requires_successes_and_exact_acknowledgments_without_silent_seed_skip(self):
        saved = self.legacy()
        attempts = migrate_training_attempt_state(saved, acknowledged_compute_truncations=("legacy-train-46",))
        attempts["next_cursor"] += 1
        with self.assertRaisesRegex(ContractError, "not proven"):
            validate_training_attempt_state(saved, attempts, max_attempts=100)

    def test_pending_bo3_counts_only_truncated_attempt_beyond_actual_successful_update(self):
        saved = self.legacy()
        attempts = migrate_training_attempt_state(saved, acknowledged_compute_truncations=("legacy-train-46",))
        saved["models"]["cursors"]["duel_episodes"] = 46
        saved["models"]["cursors"]["duel_updates"] = 46
        saved["pending"] = {"purpose": "train", "state": {"match_id": "pending-bo3"}, "receipts": [
            self.host_receipt(46, 45, 1, truncated=False), self.host_receipt(47, 46, 2, truncated=True)]}
        attempts["next_cursor"] = 48
        validate_training_attempt_state(saved, attempts, max_attempts=100)
        attempts["next_cursor"] = 49
        with self.assertRaisesRegex(ContractError, "not proven"):
            validate_training_attempt_state(saved, attempts, max_attempts=100)

    def test_archiving_new_compute_receipt_does_not_erase_its_consumed_attempt(self):
        saved = {"models": {"adapters": {}, "cursors": {"duel_episodes": 1, "duel_updates": 1}}, "pending": None,
            "binding": {"config": {"training_record_offset": 2}}, "records": [
                {"match_id": "new-train-1", "purpose": "train", "complete": False,
                 "receipts": [self.host_receipt(0, 0, 1, truncated=True)]},
                {"match_id": "new-train-2", "purpose": "train", "complete": True,
                 "receipts": [self.host_receipt(1, 0, 1, truncated=False)]}]}
        validate_training_attempt_state(saved, {"schema_version": 1, "next_cursor": 2,
            "legacy_acknowledgments": []}, max_attempts=100)


class PartialEvidenceRestoreTests(unittest.TestCase):
    def test_restore_rejects_missing_or_changed_partial_before_restoring_any_model(self):
        for state in ("missing", "changed", "escaped_path"):
            with self.subTest(state=state), TemporaryDirectory() as temporary:
                root = Path(temporary); raw = b"private partial fixture\n"
                name = "partial-game-"+"a"*40+".json"
                artifact = {"path": name, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
                    "training_eligible": False, "native_continuation_available": False}
                if state == "changed": (root/name).write_bytes(b"X"+raw[1:])
                if state == "escaped_path": artifact["path"] = "../"+name
                checkpoint = root/"checkpoint-1.weights"; checkpoint.write_bytes(b"synthetic metadata fixture")
                pointer = {"path": checkpoint.name, "sha256": hashlib.sha256(checkpoint.read_bytes()).hexdigest(),
                           "revision": 1, "active_seconds": 0.}
                (root/"latest.json").write_text(json.dumps(pointer), encoding="utf-8")
                saved = {"kind": "ordered-course-game-boundary-v1", "binding": {}, "revision": 1,
                    "active_seconds": 0., "data_index_sha256": "fixture-index", "pending": None,
                    "models": {"adapters": {}, "cursors": {"duel_episodes": 0, "duel_updates": 0}},
                    "training_attempts": {"schema_version": 1, "next_cursor": 0, "legacy_acknowledgments": []},
                    "records": [{"purpose": "validation", "receipts": [{"partial_game": artifact}]}]}
                course = object.__new__(ScenarioCourse)
                course.root, course.binding, course.config = root, {}, {"training_seeds": [100, 101]}
                course.models = SimpleNamespace(binding={}, restore_state=Mock())
                course.data_index = SimpleNamespace(); course._restored_entries = Mock(return_value=[])
                with patch("ygo_kito.scenario_course.torch.load", return_value=saved), \
                        patch("ygo_kito.scenario_course.index_identity", return_value="fixture-index"):
                    with self.assertRaisesRegex(ContractError, "private partial-game evidence"):
                        course.restore_latest()
                course.models.restore_state.assert_not_called()


class ScenarioCourseTests(unittest.TestCase):
    def setUp(self):
        self.host = adapter_fixtures.CourseGameAdapterTests('test_base_two_fresh_ppo_games_sideboards_and_actual_seat_swap')
        self.host.setUp(); self.addCleanup(self.host.doCleanups)
        h = self.host
        task, catalog, _, _ = fixture(41, initialize=False)
        h.assets.rows = deepcopy(catalog.rows)
        for row in h.assets.rows.values(): row['setcode'] = 0x181
        # Source-bound theme cooperation for the static gate.
        h.assets.rows[1].update(type=33, desc='这个卡名的①效果1回合只能使用1次。'
            '①：自己主要阶段才能发动。从自己卡组上面把2张卡送去墓地。')
        h.assets.rows[2].update(type=33, desc='这个卡名的①效果1回合只能使用1次。'
            '①：这张卡被效果送去墓地的场合才能发动。抽1张。'
            '②：自己主要阶段才能发动。这张卡从手卡特殊召唤。')
        h.assets.rows[42] = dict(h.assets.rows[3], id=42, type=0x800001,
                                name='synthetic-xyz-contract-only', desc='4星怪兽×2')
        # Exercise model generation and the normal discovery/replay contract.
        # This is an explicitly fake offered-action engine, never native CB proof.
        h.assets.receipt = deepcopy(h.assets.receipt)
        h.assets.receipt['engineering_fixture'] = True
        cards_sha256 = digest(h.assets.rows)
        h.assets.receipt['resources']['cards'] = cards_sha256
        h.assets.environment['versions']['cards'] = cards_sha256
        q = json.loads((h.root/h.qualification['path']).read_text())
        q['resources'] = deepcopy(h.assets.receipt)
        h.qualification = h.helper.write_json('scenario-qualification-fixture.json', q)
        h.runtime = replace(h.runtime, qualification=h.qualification)
        assets = h.assets
        class SyntheticGoalEngine:
            def __init__(self, *args, **kwargs):
                self.turn, self.events, self.done = 1, [], False
                # A deterministic offered-action fixture over this constructed
                # deck, not a native shuffle or a preassigned construction CB.
                opening = kwargs.get('cb_opening_hand', kwargs['deck_profile']['decks'][0][:5])
                self.extra = kwargs['deck_profile']['extras'][0]
                assert self.extra == [42], 'synthetic target must belong to the constructed extra deck'
                payload = decision_payload()
                payload['context']['seed'] = None
                payload['context']['versions'] = assets.environment_for('deck_constraints')['versions']
                payload['observation']['cards'] = [
                    dict(ref='fixture-opening-'+str(i), owner=0, controller=0,
                         zone='hand', visibility='observer', card_id=c) for i, c in enumerate(opening)] + [
                    dict(ref='fixture-target', owner=0, controller=0, zone='extra',
                         visibility='observer', card_id=42)]
                payload['prompt'] = {'message': 11}
                payload['actions'] = [dict(action_id='fixture-special', kind='special_summon', card_refs=['fixture-target'])]
                self.request = DecisionRequest.from_dict(payload)
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def _observation(self, player):
                if not self.done: return self.request.observation
                payload = json.loads(json.dumps(self.request.to_dict()))
                payload['observation']['cards'] = [dict(ref='fixture-result', owner=0, controller=0,
                    zone='monster', visibility='public', card_id=42)]
                payload['actions'] = [dict(action_id='fixture-pass', kind='pass', card_refs=[])]
                return DecisionRequest.from_dict(payload).observation
            def next_decision(self): return None if self.done else self.request
            def submit(self, selection):
                validate_selection(self.request, selection)
                self.done = True
                self.events = [
                    {'kind': 62, 'player': 0, 'public_summoning_card': 42},
                    {'kind': 50, 'player': 0, 'public_card': 42, 'from_zone': 64, 'to_zone': 4},
                    {'kind': 63},
                ]
        h.assets.engine_factory = SyntheticGoalEngine
        h.assets.period_id = '2022-07'
        h.assets.period_context = {'kind': 'synthetic-period-not-historical', 'period_id': '2022-07'}
        h.assets.adapter_revision = 5
        raw = task.to_dict()
        raw.update(pool=list(range(1, 43)), sizes={'main': 40, 'extra': 1, 'side': 1},
                   environment=h.assets.environment_for('deck_constraints'))
        task = BuildTask.from_dict(raw)
        adapters = {r: AdapterConfig('course-' + r, r,
            ('head.0',) if r.startswith('build_') else ('value_head.2',) if r == 'duel' else ('route_head',),
            rank=1, max_updates=8) for r in ('build_goal', 'build_optimizer', 'duel', 'coordinator')}
        cfg = CourseTrainingConfig(model=DuelModelConfig(width=8, card_width=4, heads=2, feedforward=16),
            game_seeds=(100, 101, 102), batch_size=1, episode_seconds=30)
        self.models = CourseModels.initialize(task, h.assets, cfg, adapters, h.root, None,
            h.assets.rows, {'kind': 'synthetic-fresh-course-not-trained', 'fixture': 'actual-models-fake-core',
                            'basic_cb_stage': 'after_construction',
                            'construction_theme_ids': ['setcode-181']})
        self.deck = h.parts(h.helper.profile, 0)
        self.config = {'course_id': 'synthetic-course-test', 'period_id': '2022-07', 'mode': 'fixed_theme',
            'pilot_mean_seconds': 60, 'training_seeds': [100, 101, 102],
            'evaluation_pairs': {'validation': [[200, 201], [202, 203]], 'final_eval': [[300, 301], [302, 303]]},
            'matches_per_invocation': 3, 'wall_seconds': 3600, 'allocated_gpu_count': 0,
            'fixed_deck': None, 'construction_theme_ids': ['setcode-181'], 'initial_first': 'alternate', 'evaluation_matches': 1,
            'opponent_side': 'keep_original_baseline'}
        self.bots = {stage: {'runtime': h.runtime, 'deck': self.deck, 'stage': stage, 'purpose': 'train',
            'first_order': 'always_first', 'source': 'engineering_fixture', 'coverage_label': 'fake-room-only'}
            for stage in ('bots-bo1', 'common-decks-bo3')}
        self.bots['heldout-common'] = dict(self.bots['common-decks-bo3'], purpose='final_eval')
        # These fake-engine lifecycle tests isolate formal admission. The real
        # CB/policy rejection paths have dedicated training_admission tests.
        self.enterContext(patch('ygo_kito.training_admission.require_training_admission',
            return_value={'status':'admitted','fixture':'synthetic-engine-only'}))
        self.course = self.new_course()

    def new_course(self):
        return ScenarioCourse(self.models, assets=self.host.assets, data_index=self.host.index,
            config=self.config, state_root=self.host.root/'scenario-state', bots=self.bots)

    def install_sampling_deck_fixture(self):
        # These tests isolate attempt accounting, not construction/CB search.
        # The admission seam is explicitly patched by each caller. No success
        # receipt is fabricated and this data cannot satisfy the real guard.
        self.course.deck = DeckParts(self.deck.main, (42,), self.deck.side)
        self.host.assets.validate(self.models.builder.task, self.course.deck)
        self.course.construction = {'best': {'deck': self.course.deck.to_dict(), 'basic_cb': None}}

    @patch('ygo_kito.training_admission.require_training_admission',new=lambda **kwargs:{'status':'admitted'})
    def test_compute_truncation_is_saved_once_and_restore_uses_next_declared_attempt_without_extra_update(self):
        self.install_sampling_deck_fixture()
        original = CpuTrainer.sample_episode; seen = []
        def sample(trainer, *args, **kwargs):
            seen.append(kwargs.get("training_attempt_cursor"))
            if kwargs.get("training_attempt_cursor") == 0:
                trainer.config = replace(trainer.config, native_decision_limit=1)
            return original(trainer, *args, **kwargs)
        with self.host.fake_execution(), patch.object(CpuTrainer, "sample_episode", sample):
            status = self.course.run(1)
        self.assertEqual(status["desired"], "ready")
        self.assertEqual(status["compute_truncated_matches"], 1)
        self.assertEqual(self.course.counts(), {"bo1": 0, "bo3": 0})
        self.assertEqual(self.course.training_attempt_cursor, 1)
        self.assertEqual(self.models.sessions["duel"].updates, 0)
        record = self.course.records[0]; preserved = digest(record)
        self.assertEqual(record["status"], "compute_truncated"); self.assertIsNone(record["winner"])
        receipt = record["receipts"][-1]; artifact = receipt["partial_game"]
        raw = (self.course.root/artifact["path"]).read_bytes()
        import hashlib
        self.assertEqual(hashlib.sha256(raw).hexdigest(), artifact["sha256"])
        partial = json.loads(raw)["partial"]
        self.assertEqual(partial["seed_audit_only"], 100)
        self.assertFalse(partial["training_eligible"]); self.assertFalse(partial["terminal"])
        resumed = self.new_course(); resumed.restore_latest()
        self.assertEqual(resumed.training_attempt_cursor, 1)
        with self.host.fake_execution(), patch.object(CpuTrainer, "sample_episode", sample): resumed.run(1)
        self.assertEqual(seen, [0, 1]); self.assertEqual(digest(resumed.records[0]), preserved)
        self.assertEqual(resumed.training_attempt_cursor, 2)
        self.assertEqual(self.models.sessions["duel"].updates, 1)
        self.assertEqual(resumed.counts(), {"bo1": 1, "bo3": 0})

    @patch('ygo_kito.training_admission.require_training_admission',new=lambda **kwargs:{'status':'admitted'})
    def test_repeated_compute_truncations_are_bounded_by_invocation_and_declared_seed_schedule(self):
        self.install_sampling_deck_fixture()
        original = CpuTrainer.sample_episode; seen = []
        def sample(trainer, *args, **kwargs):
            seen.append(kwargs["training_attempt_cursor"])
            trainer.config = replace(trainer.config, native_decision_limit=1)
            return original(trainer, *args, **kwargs)
        with self.host.fake_execution(), patch.object(CpuTrainer, "sample_episode", sample):
            self.course.run(3)
            status = self.course.run(1)
        self.assertEqual(seen, [0, 1, 2])
        self.assertEqual(status["desired"], "training_seed_schedule_exhausted")
        self.assertEqual(self.course.training_attempt_cursor, 3)
        self.assertEqual(self.models.sessions["duel"].updates, 0)
        self.assertEqual(self.course.counts(), {"bo1": 0, "bo3": 0})


    def test_real_adapter_updates_same_lora_and_pause_restore_resumes_next_bo1(self):
        base = self.models.sessions['duel'].verify_base()
        with self.host.fake_execution():
            status = self.course.run(1)
        self.assertEqual(status['complete_training_matches'], {'bo1': 1, 'bo3': 0})
        self.assertEqual(self.models.duel.episode_cursor, 0)  # LoRA owns this course's training cursor.
        self.assertEqual(self.models.sessions['duel'].updates, 1)
        self.assertEqual(self.models.sessions['duel'].verify_base(), base)
        policy = self.course.records[0]['receipts'][-1]['before']['planning']
        self.assertGreater(policy['combo_plan_count'],0)
        from collections import Counter
        inferred=self.course.construction['basic_cb']
        self.assertEqual(inferred['status'],'routes_inferred')
        self.assertNotIn('route_goal',self.course._task().goal)
        self.assertEqual(self.course._task().requirements,())
        needed=Counter(inferred['routes'][0]['task']['goal']['route_goal']['starting_conditions']['requires_opening_hand'])
        self.assertFalse(needed-Counter(self.course.deck.main))
        self.assertEqual(inferred['initial_state_mode'],'hypothetical_exact_hand_v1')
        self.assertFalse(inferred['opening_probability_evaluated'])
        self.assertEqual(policy['version'],'player-view-cb-expectimax-v1')
        self.assertEqual(self.course.records[0]['games'][0]['actual_first_participant_id'], 'actor')
        self.assertFalse((self.course.root/'in-flight.json').exists())
        before, seconds = self.models.fingerprint(), self.course.active_seconds
        resumed = self.new_course(); resumed.restore_latest()
        self.assertEqual(self.models.fingerprint(), before)
        self.assertEqual(resumed.active_seconds, seconds)
        (resumed.root/'pause.request').write_text('host pause')
        self.assertEqual(resumed.run(1)['desired'], 'paused')
        self.assertEqual(self.models.sessions['duel'].updates, 1)
        (resumed.root/'pause.request').unlink()
        with self.host.fake_execution():
            resumed.run(1)
        self.assertEqual(resumed.counts(), {'bo1': 2, 'bo3': 0})
        self.assertEqual(self.models.duel.episode_cursor, 0)
        self.assertEqual(self.models.sessions['duel'].updates, 2)
        self.assertEqual(self.models.sessions['build_optimizer'].updates, 1)
        self.assertEqual([r['role'] for r in resumed.feedback.consumed], ['build_optimizer'])
        self.assertEqual(resumed.records[1]['games'][0]['actual_first_participant_id'], 'opponent')
        self.assertEqual(self.host.index.summary()['by_purpose']['train'], 3)

    def test_already_checkpointed_bo1_draw_closes_once_without_sampling_again(self):
        c = self.course; c._start_match('train')
        state = c.pending['state']; spec = state.issue_game_spec()
        state.record_game(spec, GameResult(1, 2, 0, True, 'synthetic_contract_fixture', 1., 2))
        c.save()  # Crash boundary after game commit, before match-close projection.
        resumed = self.new_course(); resumed.restore_latest()
        with patch('ygo_kito.scenario_course.CourseGameAdapter', side_effect=AssertionError('must not replay')):
            resumed.run(1)
        self.assertEqual(resumed.counts(), {'bo1': 1, 'bo3': 0})
        self.assertEqual(len(resumed.records), 1)
        self.assertIsNone(resumed.records[0]['winner'])
        self.assertTrue(resumed.records[0]['games'][0]['draw'])
        self.assertEqual(self.models.duel.episode_cursor, 0)

    def test_bo3_requires_two_wins_and_draw_is_pending_not_completed_match(self):
        c = self.course
        # Explicit counter fixture only: no claim these minima were played.
        c.records = [{'complete': True, 'purpose': 'train', 'format': 'bo1'} for _ in range(1000)]
        self.assertEqual(c.stage(), 'common-decks-bo3')
        c._start_match('train'); state = c.pending['state']
        first = state.issue_game_spec()
        state.record_game(first, GameResult(1, first.seat_of('actor'), 0, True, 'synthetic_contract_fixture', 1., 2))
        self.assertFalse(c._close())
        self.assertEqual(c.counts()['bo3'], 0)
        state.submit_sideboards({'actor': c.deck, 'opponent': self.deck})
        state.choose_next_first('opponent', 'opponent')
        second = state.issue_game_spec()
        state.record_game(second, GameResult(2, 2, 0, True, 'synthetic_contract_fixture', 1., 2))
        self.assertTrue(c._close())
        self.assertEqual(c.records[-1]['status'], 'pending_draw_policy')
        self.assertFalse(c.records[-1]['complete'])
        self.assertEqual(c.counts()['bo3'], 0)
        self.assertEqual(c.desired, 'needs_inspection')

    def test_actual_model_side_ranking_and_two_adapter_games_close_only_one_bo3(self):
        c = self.course
        c.records = [{'complete': True, 'purpose': 'train', 'format': 'bo1', 'games': []}
                     for _ in range(1000)]  # Counter fixture; not played volume.
        with self.host.fake_execution():
            status = c.run(1)
        self.assertEqual(status['complete_training_matches'], {'bo1': 1000, 'bo3': 1})
        self.assertEqual(len(c.records[-1]['games']), 2)
        self.assertEqual([g['actual_first_participant_id'] for g in c.records[-1]['games']], ['actor', 'opponent'])
        receipts = c.records[-1]['receipts']
        side = next(r['receipt'] for r in receipts if r.get('kind') == 'actor_side_selection')
        self.assertGreater(side['candidate_count'], 1)
        self.assertEqual(self.models.sessions['duel'].updates, 2)
        self.assertEqual(self.models.sessions['build_optimizer'].updates, 1)
        self.assertEqual([r['role'] for r in c.feedback.consumed], ['build_optimizer'])
        self.assertEqual(self.host.index.summary()['by_purpose']['train'], 3)

    def test_frozen_context_restores_actual_model_rng_modes_and_rejects_weight_update(self):
        before = self.models.fingerprint()
        with self.course._frozen():
            self.assertTrue(all(not m.training for m in self.models.models().values()))
            torch.rand(4); torch.rand(4, generator=self.models.policy_rng)
        self.assertEqual(self.models.fingerprint(), before)
        with self.assertRaises(ContractError):
            with self.course._frozen():
                with torch.no_grad(): next(self.models.duel.model.parameters()).add_(.01)

    def test_actual_frozen_adapter_evaluation_has_separate_data_and_zero_training_credit(self):
        c = self.course
        c.records = [{'complete': True, 'purpose': 'train', 'format': kind, 'games': []}
                     for kind, count in (('bo1', 1000), ('bo3', 100)) for _ in range(count)]
        c._construct()  # Counter fixture, not a claim that these minima were played.
        before = self.models.fingerprint()
        with self.host.fake_execution():
            status = c.run(1, purpose='final_eval')
        self.assertEqual(self.models.fingerprint(), before)
        self.assertEqual(status['complete_training_matches'], {'bo1': 1000, 'bo3': 100})
        self.assertEqual(c.records[-1]['purpose'], 'final_eval')
        self.assertTrue(c.records[-1]['complete'])
        self.assertEqual(c.evaluation_cursor['final_eval'], 2)
        self.assertEqual(self.host.index.summary()['by_purpose']['final_eval'], 2)
        self.assertTrue(all(s.updates == 0 for s in self.models.sessions.values()))
        self.assertEqual(c.rates()['completed_first_games'], 1)
        self.assertEqual(c.rates()['completed_second_games'], 1)
        with self.assertRaisesRegex(ContractError, 'frozen evaluation has begun'):
            c.run(1, purpose='train')

    def test_uncertain_half_game_and_stale_index_refuse_automatic_resume(self):
        self.course.save()
        (self.course.root/'in-flight.json').write_text('{}')
        with self.assertRaisesRegex(ContractError, 'uncertain'):
            self.new_course().restore_latest()
        with self.assertRaisesRegex(ContractError, 'in-flight'):
            self.course.run(1)
        (self.course.root/'in-flight.json').unlink()
        with patch('ygo_kito.scenario_course.index_identity', return_value='changed'):
            with self.assertRaisesRegex(ContractError, 'stale'):
                self.new_course().restore_latest()

    def test_rates_use_observed_first_and_heldout_only_no_training_credit(self):
        common = {'purpose': 'final_eval', 'stage': 'common-decks-bo3', 'format': 'bo3', 'complete': True,
                  'bot_id': 'common-decks-bo3', 'winner': 'actor'}
        game = {'completed': True, 'actual_first_participant_id': 'actor', 'winner_participant_id': 'actor', 'draw': False}
        self.course.records = [dict(common, games=[game, dict(game, actual_first_participant_id='opponent', winner_participant_id='opponent')]),
            dict(common, purpose='train', games=[game])]
        rates = self.course.rates()
        self.assertEqual((rates['completed_first_games'], rates['completed_second_games']), (1, 1))
        self.assertEqual((rates['first_wins'], rates['second_wins']), (1, 0))
        self.assertEqual(self.course.counts(), {'bo1': 0, 'bo3': 1})


if __name__ == '__main__': unittest.main()
