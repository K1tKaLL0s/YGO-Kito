"""Cross-module contract regressions. The saved-proof examples are synthetic."""
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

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
        self.release.manifest = {"reference_id": "fixture", "build_models": {"build_goal": "a"*64, "build_optimizer": "b"*64}}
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

    def test_only_public_opponent_ids_reach_cognition(self):
        cards = (CardView("a", 0, 0, "hand", "observer", 12), CardView("b", 1, 1, "hand", "hidden", None),
                 CardView("c", 1, 1, "monster", "public", 42), CardView("d", 0, 0, "monster", "public", 21))
        observation = Observation(0, 0, 1, "main1", (8000, 8000), (1, 1), (35, 35), cards)
        result = self.release.analyze_observation(observation)
        self.release.analyze_cards.assert_called_once_with({42: 1})
        self.assertEqual(result["visible_opponent_cards"], {42: 1})
