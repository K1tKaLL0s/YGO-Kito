"""Bounded asynchronous search over a seat DTO and an isolated planner state."""

from concurrent.futures import ThreadPoolExecutor, TimeoutError
from copy import copy, deepcopy
from dataclasses import asdict, dataclass
import time

from .build_contracts import digest
from .contracts import DecisionRequest
from .duel_usage import REASON_COST, REASON_MATERIAL
from .validation import ContractError


KEY_PROMPTS = frozenset((10, 11, 12, 15, 16, 20, 23, 26))


def window_binding(request, planner, policy_identity):
    if not isinstance(request, DecisionRequest) or request.context.seed is not None:
        raise ContractError("search requires the current seed-free legal seat window")
    obs = request.observation
    commitments = [asdict(e) for e in obs.public_history if e.details is not None and e.details.reason is not None
                   and e.details.reason & (REASON_COST | REASON_MATERIAL)]
    return digest({"run": request.context.run_id, "duel": request.duel_id, "request": request.decision_id,
                   "view": asdict(obs), "versions": asdict(request.context.versions), "policy": policy_identity,
                   "menu": [asdict(a) for a in request.actions], "selection": request.to_dict(),
                   "paid": commitments, "shared_counts": planner.limits.view(),
                   "selected": list(planner.memory.selected), "pending": planner.memory.pending,
                   "cb": planner.live_cb.binding() if planner.live_cb is not None else None})


@dataclass(frozen=True)
class SearchProposal:
    binding: str
    receipt: dict
    planner: object


class AsyncDuelSearch:
    def __init__(self, planner, policy_identity):
        self.planner, self.policy_identity = planner, policy_identity
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="duel-search")
        self.pending = None
        self.turn, self.turn_spent = None, 0.

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        if self.pending is not None:
            self.pending.cancel()
        self.pool.shutdown(wait=True, cancel_futures=True)

    def search(self, request, direct_logits, *, response_windows=(), leaf_evaluator=None):
        if not isinstance(request, DecisionRequest) or request.context.seed is not None:
            raise ContractError("search requires the current seed-free legal seat window")
        self.planner._observe(request)
        if (len(request.actions) < 2 or request.prompt is None or request.prompt.message not in KEY_PROMPTS):
            self.planner.observe_responses(request, response_windows)
            return None, "ordinary_window"
        if self.pending is not None and not self.pending.done():
            self.planner.observe_responses(request, response_windows)
            return None, "previous_search_running"
        if request.observation.turn != self.turn:
            self.turn, self.turn_spent = request.observation.turn, 0.
        remaining_turn = self.planner.budget.turn_seconds - self.turn_spent
        if remaining_turn <= 0:
            self.planner.observe_responses(request, response_windows)
            return None, "turn_budget"
        started = time.perf_counter()
        deadline = started + min(self.planner.budget.seconds, remaining_turn)
        binding = window_binding(request, self.planner, self.policy_identity)
        snapshot = copy(self.planner)
        snapshot.memory = deepcopy(snapshot.memory)
        snapshot.limits = deepcopy(snapshot.limits)
        snapshot.response_belief = deepcopy(snapshot.response_belief)
        snapshot.live_cb = deepcopy(snapshot.live_cb)
        frozen_request = deepcopy(request)
        frozen_logits = direct_logits.detach().cpu().clone()

        def calculate():
            _, receipt = snapshot.evaluate(frozen_request, frozen_logits, response_windows=response_windows,
                                           leaf_evaluator=leaf_evaluator, deadline=deadline)
            return SearchProposal(binding, receipt, snapshot)

        remaining = deadline-time.perf_counter()
        if remaining <= 0:
            self.turn_spent += time.perf_counter()-started
            self.planner.observe_responses(request, response_windows)
            return None, "time_budget"
        self.pending = self.pool.submit(calculate)
        try:
            return self.pending.result(timeout=remaining), "prepared"
        except TimeoutError:
            self.pending.cancel()
            self.planner.observe_responses(request, response_windows)
            return None, "time_budget"
        finally:
            self.turn_spent += time.perf_counter()-started

    def apply(self, proposal, current, current_logits):
        if proposal is None or proposal.binding != window_binding(current, self.planner, self.policy_identity):
            return current_logits, None
        receipt = proposal.receipt
        self.planner.memory = proposal.planner.memory
        self.planner.limits = proposal.planner.limits
        self.planner.response_belief = proposal.planner.response_belief
        self.planner.live_cb = proposal.planner.live_cb
        self.planner._response_identity = proposal.planner._response_identity
        self.planner.last_receipt = receipt
        return current_logits + current_logits.new_tensor(receipt["bias"]), receipt
