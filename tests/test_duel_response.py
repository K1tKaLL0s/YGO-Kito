import unittest

from ygo_kito.duel_response import ResponseBelief, ResponseContext, ResponseEvidence, ResponseLikelihoods
from ygo_kito.duel_timing import ChainConfirmation, VIRTUAL_CLIENT, visible_timing
from ygo_kito.validation import ContractError


def context(phase="main1", operation="activate", slots=3):
    return ResponseContext("2022.7", VIRTUAL_CLIENT, phase, operation, slots)


class ResponseTimingTests(unittest.TestCase):
    def test_rendered_and_headless_evidence_stays_bound_to_the_observing_window(self):
        from tests.test_duel_planning import window
        from ygo_kito.duel_planning import DuelPlanner
        from ygo_kito.duel_timing import HEADLESS, RENDERED_CLIENT, SeatTimingJournal
        request = window()
        for platform, expected in ((HEADLESS, "not_collected"), (RENDERED_CLIENT, "waiting_shown")):
            journal = SeatTimingJournal(0, platform=platform)
            journal._submitted(request, request.actions[0])
            for seat, identity in ((1, request.decision_id), (0, "another-window")):
                with self.assertRaises(ContractError):
                    journal.record_rendered(seat, identity, waiting_message=True, rendered_frames=6)
            if platform == RENDERED_CLIENT:
                journal.record_rendered(0, request.decision_id, waiting_message=True, rendered_frames=0)
                journal.record_rendered(0, request.decision_id, waiting_message=True, rendered_frames=2)
                journal.record_rendered(0, request.decision_id, waiting_message=False, rendered_frames=1)
            else:
                with self.assertRaises(ContractError):
                    journal.record_rendered(0, request.decision_id, waiting_message=True, rendered_frames=2)
            journal._close()
            evidence, = journal.observed(request)
            self.assertEqual((evidence.context.platform, evidence.timing), (platform, expected))
            planner = DuelPlanner(response_likelihoods=ResponseLikelihoods(), response_platform=platform)
            planner.observe_responses(request, (evidence,))
            with self.assertRaises(ContractError):
                DuelPlanner(response_likelihoods=ResponseLikelihoods()).observe_responses(request, (evidence,))
            self.assertEqual(journal.observed(request), ())

    def test_wait_requires_a_rendered_frame_and_missing_is_distinct(self):
        self.assertEqual(visible_timing(collected=True, waiting_message=True, rendered_frames=24), "waiting_shown")
        self.assertEqual(visible_timing(collected=True, rendered_frames=24), "pause")
        self.assertEqual(visible_timing(collected=True, waiting_message=True, rendered_frames=0), "not_shown")
        self.assertEqual(visible_timing(collected=False), "not_collected")

    def test_locked_empty_optional_and_forced_chain_conditions(self):
        standard = ChainConfirmation()
        self.assertEqual(standard.automatic(0, 0, []), "pass")
        self.assertIsNone(standard.automatic(2, 0, []))
        self.assertIsNone(standard.automatic(1, 0x7f, []))
        self.assertIsNone(standard.automatic(1, 1, [0]))
        automatic = ChainConfirmation(chain_when_available=False, auto_chain=True)
        self.assertEqual(automatic.automatic(2, 1, [1]), "forced")


class BayesianResponseTests(unittest.TestCase):
    def test_sparse_fallback_preserves_platform_and_operation_when_possible(self):
        fit = [ResponseEvidence(str(i), 0, 1, context(), "waiting_shown", i % 2 == 0) for i in range(10)]
        fit.append(ResponseEvidence("a", 0, 1, context("end"), "not_shown", False))
        table = ResponseLikelihoods(fit, min_group=4)
        self.assertEqual((table.select(context("end"))[0].count, table.select(context("end"))[1]), (11, 1))
        self.assertEqual(table.select(context("battle", "attack"))[1], 2)
        foreign = ResponseContext("2022.7", "different-client", "main1", "activate", 3)
        self.assertEqual(table.select(foreign)[0].count, 0)

    def test_joint_update_marginalization_and_consumption_are_exact(self):
        fit = [ResponseEvidence(str(i), 0, 1, context(), "waiting_shown" if i < 4 else "not_shown", i < 4)
               for i in range(20)]
        model = ResponseLikelihoods(fit)
        learner = ResponseBelief(model, 0)
        initial = learner.probability(context(), 1)
        self.assertGreater(learner.probability(context(), 1, "waiting_shown")["probability"], initial["probability"])
        likelihood = model.select(context())[0]
        self.assertAlmostEqual(likelihood.joint(2, "not_collected", True), sum(
            likelihood.joint(2, s, True) for s in ("waiting_shown", "pause", "not_shown")))
        evidence = ResponseEvidence("owned-1", 0, 1, context(), "waiting_shown", True)
        self.assertTrue(learner.observe(evidence))
        after = learner.probability(context(), 1)
        self.assertEqual(after["weights"][3], 0.0)
        self.assertGreater(after["weights"][1], 0.0)
        self.assertFalse(learner.observe(evidence))
        self.assertEqual(after, learner.probability(context(), 1))
        with self.assertRaises(ContractError):
            learner.observe(ResponseEvidence("other-1", 1, 1, context(), "pause", False))
