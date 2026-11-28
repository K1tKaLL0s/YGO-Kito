"""Cross-module contract regressions. The saved-proof examples are synthetic."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from tests.test_training_admission import receipt_fixture
from ygo_kito.build_contracts import digest
from ygo_kito.construction_progress import FUNCTIONAL_GATE_VERSION
from ygo_kito.contracts import CardView, Observation
from ygo_kito.published_construction import PublishedConstruction
from ygo_kito.validation import ContractError


class PublishedConstructionTests(TestCase):
    def setUp(self):
        task, deck, assets, cb = receipt_fixture()
        self.release = PublishedConstruction.__new__(PublishedConstruction)
        self.release.assets = assets
        self.release.standalone = SimpleNamespace(task=task, scoring_profile="v11p", recognition_mode="assist")
        self.release.recognition = SimpleNamespace(release_id="test-axis")
        self.release.manifest = {"release_id": "test-axis", "reference_id": "fixture", "build_models": {"build_goal": "a"*64, "build_optimizer": "b"*64}}
        self.release.analyze_cards = Mock(return_value={"shadow_only": True})
        gate = dict(version=FUNCTIONAL_GATE_VERSION, status="passed", reasons=[], evaluation_complete=True,
                    candidate_version=1, task_sha256=task.sha256, deck_sha256=digest(deck.to_dict()),
                    quality_binding={"complete": True, "evaluation_id": "fixture-eval"},
                    metrics=[{"status": "passed", "reference_id": "fixture", "candidate_evaluation_id": "fixture-eval"}])
        self.source = dict(schema="construction-handoff-v1", task=task.to_dict(), deck=deck.to_dict(),
                           build_models=self.release.manifest["build_models"], construction_gate=gate,
                           scoring_profile="v11p", recognition_mode="assist", recognition_release="test-axis")
        self.cb = dict(cb, construction_gate=deepcopy(gate), candidate_version=1)

    def test_matching_proof_and_partial_gate(self):
        self.assertEqual(self.release.duel_review(self.source)["status"], "waiting_evidence")
        approved = self.release.duel_review(self.source, self.cb)
        self.assertEqual(approved["status"], "ready")
        self.assertEqual(approved["segments"], 1)
        altered = deepcopy(self.source)
        del altered["construction_gate"]["metrics"]
        with self.assertRaises(ContractError):
            self.release.check_handoff(altered)
        changed = dict(self.cb, candidate_version=2)
        self.assertEqual(self.release.duel_plans(self.source, changed)[2], ())
        self.assertEqual(self.release.duel_plans(self.source, dict(self.cb, subject_deck_sha256="c"*64))[2], ())

    def test_different_model_and_recognition_are_rejected(self):
        for key, value in (("recognition_release", "old-axis"), ("build_models", {}), ("scoring_profile", "legacy")):
            with self.subTest(key=key), self.assertRaises(ContractError):
                self.release.check_handoff(dict(self.source, **{key: value}))

    def test_coordinator_dispatch_requires_its_completed_host_execution(self):
        from ygo_kito.build_semantics import accepted_status
        from ygo_kito.coord_contracts import FeedbackPolicy
        from ygo_kito.coordinator import Coordinator
        from ygo_kito.coordinator_work import WorkGoals
        from ygo_kito.coordinator_work_runner import check_route
        from ygo_kito.model_group import call

        task, deck, assets, _ = receipt_fixture()
        self.release.manifest["task_sha256"] = task.sha256
        self.release.standalone.trainer = Mock()
        with TemporaryDirectory() as directory:
            host = Coordinator(Path(directory) / "coord.sqlite3", FeedbackPolicy(), role="coordinator", create=True,
                release=self.release, assets=assets, candidate_verifier=lambda *_: {"status": accepted_status(task)})
            candidate = dict(candidate_id="released-test", parent_candidate_id=None, task=task.to_dict(),
                             deck=deck.to_dict(), build_models=self.source["build_models"], duel_execution_id="route-test")
            with self.assertRaisesRegex(ContractError, "completed duel readiness"):
                call(host, "handoff.submit", candidate)
            subject = dict(task_sha256=task.sha256, deck_sha256=digest(deck.to_dict()), input_sha256=digest(self.source))
            WorkGoals(host).submit(dict(goal_id="test-goal", priority=1, revision=1, request="Review fixture",
                success_condition="Verify its saved receipt", budget={"route_checks": 1},
                tasks=[dict(task_id="cb", kind="route_check", subject=subject, after=[])]))
            with patch("ygo_kito.basic_cb_inference.infer_basic_cb", return_value=self.cb):
                checked = check_route(host, "route-test", self.source, lambda: assets, resource_binding="fixture",
                                      run_native=True)
            self.assertEqual(checked["status"], "completed")
            registered = call(host, "handoff.submit", candidate)
            self.assertEqual(registered["duel_readiness"]["handoff_sha256"], digest(self.source))
            scope = dict(actor_policy_sha256="e"*64, duel_lora=None, versions=task.environment["versions"],
                opponents=[dict(opponent_id="fixture", deck_sha256=digest(deck.to_dict()), driver_sha256="c"*64,
                                weight=1.)], initiative_weights=[1., 0.], unit="BO1", prediction_target="win_rate")
            call(host, "forecast.register", dict(forecast_id="forecast", candidate_id="released-test", scope=scope,
                 origin_role="build_goal", model_sha256=self.source["build_models"]["build_goal"],
                 probability=.5, calibration="pending"))
            job = call(host, "job.schedule", dict(job_id="duel", forecast_id="forecast", seed=12, purpose="evaluation"))
            self.assertEqual((job["deck"], job["duel_execution_id"]), (deck.to_dict(), "route-test"))
            self.assertEqual(job["duel_readiness"]["inference_sha256"], digest(self.cb))

    def test_period_digits_do_not_identify_a_named_card(self):
        self.release.deck = receipt_fixture()[1]
        self.release.assets.rows = {7: {"name": "7"}}
        original = {"theme": "tearlaments", "period_id": "2022-07", "objective": "competitive", "text": "2207珠泪"}
        self.release.standalone.construction_request = original
        self.assertEqual(self.release.analyze_request("2207珠泪", {"formal_request": original})["basis"],
                         "published_candidate_for_request")
        self.assertEqual(self.release.analyze_request("2207", {})["card_ids"], [])
        self.assertEqual(self.release.analyze_request("指定卡「7」", {})["card_ids"], [7])

    def test_only_public_opponent_ids_reach_cognition(self):
        cards = (CardView("a", 0, 0, "hand", "observer", 12), CardView("b", 1, 1, "hand", "hidden", None),
                 CardView("c", 1, 1, "monster", "public", 42), CardView("d", 0, 0, "monster", "public", 21))
        observation = Observation(0, 0, 1, "main1", (8000, 8000), (1, 1), (35, 35), cards)
        result = self.release.analyze_observation(observation)
        self.release.analyze_cards.assert_called_once_with({42: 1})
        self.assertEqual(result["visible_opponent_cards"], {42: 1})
