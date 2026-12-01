"""Static selection/supervision contracts; the real-model entry is separate."""
from types import SimpleNamespace
import unittest

from ygo_kito.construction_learning import candidate_pairs
from ygo_kito.construction_fill import construct_task
from tests.test_construction_functional_flow import functional_fill


class ConstructionSelectionTests(unittest.TestCase):
    def test_fixed_task_entry_uses_goal_skeleton_and_optimizer_with_resume(self):
        import json
        from unittest.mock import patch

        import torch

        from tests.test_autonomous_construction import fixture as model_fixture, deck_for
        from ygo_kito.build_contracts import DeckParts, digest
        from ygo_kito.construction_layer_flow import ConstructionLayerAdapter
        from ygo_kito.duel_model import parameter_digest

        task, assets, builder, _ = model_fixture()
        before = {role: parameter_digest(model) for role, model in builder.models.items()}
        paused = False
        evaluate_inventory = ConstructionLayerAdapter.evaluate_inventory

        def pause_after_evaluation(adapter, *args, **kwargs):
            nonlocal paused
            result = evaluate_inventory(adapter, *args, **kwargs)
            if result[0] is not None:
                paused = True
            return result

        with patch.object(torch.optim.AdamW, 'step', side_effect=AssertionError('updates forbidden')):
            with patch.object(ConstructionLayerAdapter, 'evaluate_inventory', pause_after_evaluation):
                result = construct_task(task, assets, builder.models, builder.encoder,
                    base=deck_for(task, assets), max_iterations=1, pause_requested=lambda: paused)
            saved = json.loads(json.dumps(result['session']))
            pending = saved['construction_progress']['pending_quality']
            completed, = pending['evaluations'].values()
            completed_id = completed['quality_evaluation']['evaluation_id']
            with patch('ygo_kito.build_pipeline.goal_candidates', side_effect=AssertionError('saved candidates required')):
                resumed = construct_task(task, assets, builder.models, builder.encoder,
                    continuation=saved, max_iterations=1)

        self.assertEqual(result['stop_reason'], 'user_pause')
        self.assertEqual([p['role'] for p in result['phases']], ['build_goal', 'build_optimizer'])
        self.assertTrue(result['phases'][0]['graph_model_selection'])
        self.assertEqual(result['phases'][0]['unfilled'], task.sizes)
        self.assertEqual(result['phases'][1]['stage_1']['status'], 'effect_draft_received')
        self.assertEqual([p['role'] for p in resumed['phases']], ['build_optimizer'])
        self.assertEqual(resumed['latest_logic_sha256'], result['latest_logic_sha256'])
        self.assertEqual(resumed['continuation']['candidate_cursor'], saved['construction_progress']['candidate_cursor'])
        self.assertEqual(resumed['continuation']['iteration'], 1)
        phase = resumed['phases'][0]['stage_3']
        self.assertIn(completed_id, {row['quality_evaluation_id'] for row in phase['candidate_trace']['candidates']})
        self.assertEqual(resumed['best_criterion'], 'versioned_pre_cb_construction_gate')
        candidate = resumed['construction_candidate']
        assets.validate(task, DeckParts.from_dict(candidate['deck']))
        self.assertTrue(candidate['graph_binding_unresolved'])
        self.assertIsNone(candidate['concrete_proposal'])
        layer = candidate['layer_evaluation']
        self.assertEqual(layer['validation'], 'list_constraints_verified')
        self.assertTrue(layer['axis']['logic_gaps'])
        self.assertEqual(layer['axis']['inventory'], candidate['deck'])
        quality = candidate['quality_evaluation']
        self.assertEqual(quality['deck_sha256'], digest(candidate['deck']))
        self.assertEqual(quality['task_sha256'], task.sha256)
        self.assertEqual(quality['logic_sha256'], resumed['latest_logic_sha256'])
        self.assertEqual(before, {role: parameter_digest(model) for role, model in builder.models.items()})
        self.assertFalse(resumed['graph_execution_verified'])
        self.assertEqual(resumed['basic_cb']['status'], 'not_run')

        # Before the optional-draft policy, legal fixed lists with no bound
        # graph were excluded. Recreate that checkpoint on the same portfolio.
        legacy = json.loads(json.dumps(saved))
        batch = legacy['construction_progress']['pending_quality']
        batch.pop('binding_policy', None)
        batch['binding_errors'] = batch.pop('unbound_graphs')
        self.assertTrue(batch['binding_errors'])
        for key in batch['binding_errors']:
            batch['evaluations'].pop(key, None)
        batch['pending_indices'] = [i for i in batch['pending_indices'] if str(i) not in batch['binding_errors']]
        with patch('ygo_kito.build_pipeline.goal_candidates', side_effect=AssertionError('regenerated old portfolio')):
            recovered = construct_task(task, assets, builder.models, builder.encoder,
                continuation=legacy, max_iterations=1)
        recovered_candidate = recovered['construction_candidate']
        self.assertEqual(recovered_candidate['layer_evaluation']['axis'], layer['axis'])
        self.assertEqual(recovered_candidate['layer_evaluation']['validation'], layer['validation'])
        self.assertEqual(recovered_candidate['quality_evaluation']['evaluation_id'], quality['evaluation_id'])
        self.assertEqual(recovered['construction_gate'], resumed['construction_gate'])
        self.assertEqual(recovered['stop_reason'], resumed['stop_reason'])

        from tests.test_construction_layer_flow import session_for
        from ygo_kito.construction_binding import CatalogBindingAdapter
        from ygo_kito.construction_fill import fill_with_existing
        from ygo_kito.construction_logic import ConstructionLogic
        strict_session = session_for(task, ConstructionLogic.from_dict(legacy['logic']))
        strict = fill_with_existing(strict_session, assets, role='build_optimizer', base=deck_for(task, assets),
            binding_provider=CatalogBindingAdapter(assets), pending_quality=batch,
            quality_policy=legacy['construction_progress']['quality_policy'])
        failed = strict['candidate_trace']['layers']['binding_failures']
        self.assertEqual(set(failed), {int(key) for key in batch['binding_errors']})
        self.assertIsNone(strict['best_deck'])

    def test_quality_preferences_enter_existing_semantic_learning_contract_without_updates(self):
        from ygo_kito.build_contracts import DeckParts,digest
        from ygo_kito.build_semantics import proof
        from ygo_kito.semantic_training import validate as validate_supervision,supervision_projection
        from ygo_kito.semantic_training import SOURCE
        task,assets,decks,result=functional_fill()
        pairs=candidate_pairs(task,result['learning_candidates'])
        data=dict(source=SOURCE,purpose='train',task_sha256=task.sha256,pairs=pairs,
            goals=[dict(deck=d.to_dict(),label=1.,source='pinned_catalog_constraint_check',
                        evidence=proof(task,d,assets)) for d in decks],
            unknown_routes_used_as_negative=False,competitive_quality_labels=False,
            public_effect_receipts=assets.effect_receipts(task))
        data['supervision_sha256']=digest(supervision_projection(data))
        validate_supervision(task,assets,data)
        self.assertTrue(pairs)

    def test_pre_cb_slice_ingests_strict_optimizer_samples_once_without_real_updates(self):
        from ygo_kito.construction_learning import consume_optimizer_slice
        from ygo_kito.semantic_training import validate as validate_supervision
        task,assets,_,fill=functional_fill()
        admitted=[];consumed=[]
        def ingest(dataset,artifact,t,a,data,**kwargs):
            validate_supervision(t,a,data);admitted.append(artifact)
        def consume(fid,aid,**kwargs):
            self.assertEqual(kwargs['roles'],('build_optimizer',))
            consumed.append(dict(feedback_id=fid,role='build_optimizer',fixture_only=True))
        course=SimpleNamespace(_task=lambda:task,assets=assets,config={'course_id':'synthetic-no-training'},
            models=SimpleNamespace(builder=SimpleNamespace(updates={'build_optimizer':0})),
            data_index=SimpleNamespace(freeze=lambda *a:None,ingest_construction=ingest),
            feedback=SimpleNamespace(consumed=consumed),apply_feedback=consume)
        result=dict(phases=[dict(role='build_optimizer',stage_3=fill)],continuation={'iteration':1})
        receipt=consume_optimizer_slice(course,result)
        self.assertGreater(receipt['eligible_pairs'],0)
        self.assertEqual(receipt['updates_after'],0)
        consume_optimizer_slice(course,result)
        self.assertEqual(len(consumed),1);self.assertEqual(admitted[0],admitted[1])

        # The live controller compacts its phase after calling the stage-3 hook.
        compact = dict(phases=[dict(role='build_optimizer', optimization_iteration=1,
                                    stage_3={'status': 'completed'})])
        receipt = consume_optimizer_slice(course, compact, inventories={1: fill['learning_candidates']})
        self.assertEqual(receipt['status'], 'consumed')
        self.assertNotIn('learning_candidates', compact['phases'][0]['stage_3'])

    def test_revision_preference_indexes_only_bound_training_comparisons(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock, patch
        from ygo_kito.build_feedback import compare_feedback_revision
        from ygo_kito.construction_learning import consume_revision_preference
        from ygo_kito.data_isolation import DataIndex
        from ygo_kito.scenario_course import ScenarioCourse
        from ygo_kito.validation import ContractError

        task, assets, decks, _ = functional_fill()
        active, revised = decks[:2]
        def synthetic_game(root, profile, *, replay=None, **kwargs):
            if replay is not None:
                return {"replay_verified": True}, replay
            winner = int(profile["decks"][1] == list(revised.main))
            return {"decisions": 1}, {"outcome": {"winner": winner, "reason_code": 1},
                                      "events": [{"kind": 5}], "turns": 1}

        with TemporaryDirectory() as directory, patch("ygo_kito.build_feedback.run_effect_duel", synthetic_game):
            assets.root = Path(directory)
            course = ScenarioCourse.__new__(ScenarioCourse)
            course.root = Path(directory)
            course.assets, course._task = assets, lambda: task
            course.config = {"course_id": "revision-contract"}
            course.data_index = DataIndex(course.root / "index")
            course.models = SimpleNamespace(builder=SimpleNamespace(updates={"build_optimizer": 0}))
            course.deck, course.records, course.events = active, [], []
            course.active_seconds, course.save = 0., Mock()
            course.pending = course.frozen_evaluation = None
            consumed = []
            def consume(fid, aid, bound_task, *, roles):
                artifact = course.data_index.artifact(aid, for_training=True)
                self.assertEqual(roles, ("build_optimizer",))
                self.assertEqual(artifact["payload"]["pairs"][0]["better"], revised.to_dict())
                consumed.append({"feedback_id": fid, "role": roles[0]})
                return list(consumed)
            course.feedback = SimpleNamespace(consumed=consumed, apply_construction=consume)
            def compare(purpose):
                return compare_feedback_revision(task, assets, active, revised, decks[2], purpose=purpose)
            with self.assertRaisesRegex(ContractError, "held-out"):
                consume_revision_preference(course, compare("construction_validation"), active)
            self.assertEqual(consume_revision_preference(course, {}, active)["status"],
                             "no_completed_feedback_comparison")
            comparison = compare("construction_train")
            with self.assertRaisesRegex(ContractError, "hard-checked revision"):
                consume_revision_preference(course, comparison, revised)
            for _ in range(2):
                receipt = consume_revision_preference(course, comparison, active)
                self.assertEqual(receipt["status"], "consumed")
            self.assertEqual(len(consumed), 1)
            self.assertEqual(course.events[0]["duel_card_use"]["completed_games"], 0)

            from contextlib import nullcontext
            course.selection, course.construction = {"id": "fixture"}, {"admitted": True}
            course.stage, course._frozen = lambda: "bots-bo1", nullcontext
            course.bots = {"training-bot": {"stage": "bots-bo1", "purpose": "train", "deck": decks[2]},
                           "held-out-bot": {"stage": "bots-bo1", "purpose": "validation", "deck": decks[3]}}
            course.rules = SimpleNamespace(validate=lambda deck: assets.validate(task, deck))
            def run_selected(selection, *, feedback_duel_verifier, **kwargs):
                check = feedback_duel_verifier(task, assets, active, revised)
                return {"feedback_duel_comparison": check, "construction_passed": True,
                        "best": {"deck": revised.to_dict()}}
            course.models.kernel = SimpleNamespace(run_selected=run_selected)
            with self.assertRaisesRegex(ContractError, "training-partition opponent"):
                course.revise_deck_from_feedback({}, opponent_bot_id="held-out-bot", learn_preference=True)
            revision = course.revise_deck_from_feedback({}, learn_preference=True, basic_cb_enabled=False)
            self.assertTrue(revision["adopted"])
            self.assertEqual(revision["optimizer_learning"]["feedback_id"], receipt["feedback_id"])
            self.assertEqual(len(consumed), 1)

    def test_feedback_before_first_admission_has_no_active_deck(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock
        from ygo_kito.scenario_course import ScenarioCourse
        with TemporaryDirectory() as directory:
            course = ScenarioCourse.__new__(ScenarioCourse)
            course.deck = course.pending = course.frozen_evaluation = None
            course.root, course.events, course.save = Path(directory), [], Mock()
            course.active_seconds = 0.
            course.feedback = Mock()
            course.feedback.apply_construction.return_value = [{"role": "build_optimizer"}]
            result = course.apply_feedback("slice", "slice", kind="construction", task=object(),
                                           roles=("build_optimizer",))
            self.assertEqual(result, [{"role": "build_optimizer"}])
            self.assertFalse((course.root / "feedback-in-flight.json").exists())


if __name__=='__main__':unittest.main()
