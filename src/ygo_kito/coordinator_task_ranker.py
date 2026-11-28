"""Shared scoring network for concrete, eligible coordinator tasks."""

from copy import deepcopy
import math

import torch
from torch import nn
from torch.nn import functional as F

from .agent_registry import identifier
from .build_contracts import digest
from .coord_contracts import CYCLE_UNITS, SOURCES, sha256
from .coordinator_model import (MECHANISM_SCOPE_WIDTH, SCOPE_IDENTITY_WIDTH, SCOPE_WIDTH,
                                context_tensor, scope_input)
from .coordinator_work import KINDS
from .device import resolve_device
from .duel_model import parameter_digest
from .validation import ContractError, array, fields, integer, member, strings

FEATURE_VERSION = "coordinator-cycle-task-v1"
WORK_FEATURE_VERSION = "coordinator-work-task-v1"
INPUT_WIDTH = 14 + SCOPE_WIDTH - SCOPE_IDENTITY_WIDTH + 1 + MECHANISM_SCOPE_WIDTH + len(CYCLE_UNITS) + 2
WORK_INPUT_WIDTH = len(KINDS) + 4


def cycle_candidates(limits):
    return [{"route": route, "units": units, "unit": CYCLE_UNITS[route]}
            for route, cap in limits.items()
            for units in sorted({1, (cap + 1) // 2, cap})]


def _task_features(context, scope, task):
    aggregate = context_tensor(context)
    fields(task, {"route", "units", "unit"})
    route = member(task["route"], "cycle task", tuple(CYCLE_UNITS))
    if task["unit"] != CYCLE_UNITS[route]:
        raise ContractError("cycle task budget unit differs from its route")
    units = integer(task["units"], "cycle task allocation", 1, context["remaining_tasks"])
    facts, mechanisms = scope_input(scope)
    return [*aggregate, *facts[:-SCOPE_IDENTITY_WIDTH],
            float(mechanisms is not None), *(mechanisms if mechanisms is not None else [0.] * MECHANISM_SCOPE_WIDTH),
            *(float(kind == route) for kind in CYCLE_UNITS), math.log1p(units), units / context["remaining_tasks"]]


def _work_task_features(context, task):
    fields(context, {"priority", "completed", "total", "remaining"})
    fields(task, {"route", "units", "unit", "ordinal", "focused"})
    route = member(task["route"], "work kind", tuple(KINDS))
    if task["unit"] != KINDS[route] or type(task["focused"]) is not bool:
        raise ContractError("invalid work proposal")
    total = integer(context["total"], "work goal task count", 1, 128)
    completed = integer(context["completed"], "completed tasks", 0, total - 1)
    integer(task["ordinal"], "work declaration order", 0, total - 1)
    priority = integer(context["priority"], "work goal priority", 0, 100)
    remaining = fields(context["remaining"], set(), set(KINDS.values()))
    cap = integer(remaining.get(task["unit"]), "remaining work units", 1, 10000)
    units = integer(task["units"], "work allocation", 1, cap)
    return [*(float(kind == route) for kind in KINDS), priority / 100, completed / total,
            units / cap, float(task["focused"])]


def _comparison(value):
    fields(value, {"comparison_id", "preferred_result_id", "other_result_id",
                   "budget_seconds", "preferred_seconds", "other_seconds"},
           {"evidence_sha256", "cohort_sha256", "observations"})
    for key in ("comparison_id", "preferred_result_id", "other_result_id"):
        identifier(value[key])
    if value["preferred_result_id"] == value["other_result_id"]:
        raise ContractError("pair requires two distinct executed results")
    if "evidence_sha256" in value:
        sha256(value["evidence_sha256"])
    if "cohort_sha256" in value:
        sha256(value["cohort_sha256"])
    budget, preferred, other = (value[key] for key in ("budget_seconds", "preferred_seconds", "other_seconds"))
    if any(type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0
           for seconds in (budget, preferred, other)) or max(preferred, other) > budget:
        raise ContractError("paired results must have observed costs within the same time budget")
    return value["comparison_id"]


def compare_heldout(training, heldout, *, fixed_order, steps):
    if training["schema_version"] != heldout["schema_version"]:
        raise ContractError("training and holdout must use the same feature protocol")
    work = training["schema_version"] == 2
    strings(fixed_order, "fixed schedule route")
    if work and fixed_order:
        raise ContractError("fixed work schedule uses the declared task order")
    if not work and set(fixed_order) != CYCLE_UNITS.keys():
        raise ContractError("fixed schedule must give a predetermined order of all positive-budget routes")
    if training["source"] != heldout["source"]:
        raise ContractError("training and holdout must use the same evidence source")
    train_cohorts = {p["evidence"]["cohort_sha256"] for p in training["pairs"]}
    test_cohorts = {p["evidence"]["cohort_sha256"] for p in heldout["pairs"]}
    if not test_cohorts or train_cohorts & test_cohorts:
        raise ContractError("holdout must exclude every training hard-goal cohort")
    ranker = CoordinatorTaskRanker.fit(training, steps=steps)
    totals = {name: {"correct_choices": 0, "resolved_problems": 0, "elapsed_seconds": 0., "wait_seconds": 0.}
              for name in ("ranker", "fixed")}
    choices = []
    for pair in heldout["pairs"]:
        evidence = pair["evidence"]
        if "observations" not in evidence:
            raise ContractError("holdout outcomes require adjudicated resolved problems and measured waits")
        arms = ("preferred", "other")
        tasks = [pair[arm] for arm in arms]
        fixed = min(range(2), key=lambda i: tasks[i]["ordinal"] if work else
                    (fixed_order.index(tasks[i]["route"]), tasks[i]["units"]))
        scores = ranker.score(pair["context"], pair["scope_features"], tasks)
        ranked = fixed if scores[0] == scores[1] else int(scores[1] > scores[0])
        for method, index in (("ranker", ranked), ("fixed", fixed)):
            arm = arms[index]
            observed = evidence["observations"][arm]
            totals[method]["correct_choices"] += int(arm == "preferred")
            totals[method]["resolved_problems"] += observed["resolved_problems"]
            totals[method]["elapsed_seconds"] += evidence[arm + "_seconds"]
            totals[method]["wait_seconds"] += observed["wait_seconds"]
        choices.append({"comparison_id": evidence["comparison_id"], "ranker": arms[ranked], "fixed": arms[fixed]})
    for total in totals.values():
        total["selection_quality"] = total["correct_choices"] / len(choices)
        total["problems_per_hour"] = 3600 * total["resolved_problems"] / (total["elapsed_seconds"] + total["wait_seconds"])
        total["mean_wait_seconds"] = total["wait_seconds"] / len(choices)
    report = {"source": ranker.source, "training_pairs": len(training["pairs"]), "holdout_pairs": len(choices),
              "training_cohorts": len(train_cohorts), "holdout_cohorts": len(test_cohorts), "fixed_order": fixed_order,
              "trained_model_sha256": parameter_digest(ranker.model), "totals": totals, "choices": choices}
    return ranker, report


class CoordinatorTaskRanker:
    def __init__(self, source, *, device="cpu", feature_version=FEATURE_VERSION):
        self.source = member(source, "ranker evidence source", SOURCES)
        self.feature_version = member(feature_version, "task ranking feature version", (FEATURE_VERSION, WORK_FEATURE_VERSION))
        self.device = resolve_device(device)
        width = WORK_INPUT_WIDTH if self.feature_version == WORK_FEATURE_VERSION else INPUT_WIDTH
        with torch.random.fork_rng(devices=[]):
            torch.random.default_generator.manual_seed(1357)
            self.model = nn.Sequential(nn.Linear(width, 16, dtype=torch.float32), nn.Tanh(),
                                       nn.Linear(16, 1, dtype=torch.float32)).to(self.device)
        self.training = None

    def _batch(self, rows):
        batch = torch.tensor(rows, dtype=torch.float32, device=self.device)
        if not torch.isfinite(batch).all():
            raise ContractError("task ranker requires finite float32 features")
        return batch

    def _features(self, context, scope, task):
        if self.feature_version == WORK_FEATURE_VERSION:
            if scope is not None:
                raise ContractError("work ranking takes a work-goal snapshot")
            return _work_task_features(context, task)
        return _task_features(context, scope, task)

    def score(self, context, scope, candidates):
        if self.training is None:
            raise ContractError("task ranking requires a fitted checkpoint")
        rows = [self._features(context, scope, task) for task in candidates]
        if not rows:
            return []
        self.model.eval()
        with torch.inference_mode():
            values = self.model(self._batch(rows)).flatten().tolist()
        if not all(math.isfinite(value) for value in values):
            raise ContractError("task ranker returned a non-finite score")
        return values

    @classmethod
    def fit(cls, dataset, *, steps=1, device="cpu"):
        """Fit explicitly labelled comparisons supplied by a trusted evaluation host."""
        fields(dataset, {"schema_version", "source", "pairs"})
        schema = integer(dataset["schema_version"], "ranker dataset schema", 1, 2)
        ranker = cls(dataset["source"], device=device, feature_version=WORK_FEATURE_VERSION if schema == 2 else FEATURE_VERSION)
        pairs = array(dataset["pairs"], "task ranking pairs")
        integer(len(pairs), "task ranking pair count", 1, 4096)
        integer(steps, "task ranking update count", 1, 1000)
        rows, seen = [], set()
        for pair in pairs:
            fields(pair, {"context", "scope_features", "preferred", "other", "evidence"})
            comparison = _comparison(pair["evidence"])
            preferred, other = pair["preferred"], pair["other"]
            values = [ranker._features(pair["context"], pair["scope_features"], task)
                      for task in (preferred, other)]
            distinct = (values[0] != values[1] if schema == 2 else
                        (preferred["unit"], preferred["units"]) != (other["unit"], other["units"]))
            if comparison in seen or not distinct:
                raise ContractError("task ranking requires unique comparisons of distinct tasks")
            seen.add(comparison)
            rows.extend(values)
        batch = ranker._batch(rows)
        optimizer = torch.optim.AdamW(ranker.model.parameters(), lr=.003, weight_decay=0.)
        before = parameter_digest(ranker.model)
        for _ in range(steps):
            optimizer.zero_grad(set_to_none=True)
            scores = ranker.model(batch).view(-1, 2)
            loss = F.softplus(scores[:, 1] - scores[:, 0]).mean()
            loss.backward()
            nn.utils.clip_grad_norm_(ranker.model.parameters(), .5, error_if_nonfinite=True)
            optimizer.step()
        if before == parameter_digest(ranker.model):
            raise ContractError("task ranker parameters did not update")
        ranker.training = {"steps": steps, "pair_count": len(pairs), "pairs_sha256": digest(pairs)}
        return ranker

    def state(self):
        if self.training is None:
            raise ContractError("cannot save an unfitted task ranker")
        return {"feature_version": self.feature_version, "source": self.source, "training": dict(self.training),
                "weights": deepcopy(self.model.state_dict()), "model_sha256": parameter_digest(self.model)}

    @classmethod
    def restore(cls, state, *, source, device="cpu"):
        fields(state, {"feature_version", "source", "training", "weights", "model_sha256"})
        if state["source"] != source:
            raise ContractError("task ranker feature version or evidence source differs")
        training = fields(state["training"], {"steps", "pair_count", "pairs_sha256"})
        integer(training["steps"], "task ranking update count", 1, 1000)
        integer(training["pair_count"], "task ranking pair count", 1, 4096)
        sha256(training["pairs_sha256"])
        ranker = cls(source, device=device, feature_version=state["feature_version"])
        expected = ranker.model.state_dict()
        weights = fields(state["weights"], set(expected))
        for name, value in weights.items():
            if (not isinstance(value, torch.Tensor) or value.dtype != torch.float32
                    or value.layout != torch.strided or value.shape != expected[name].shape
                    or not torch.isfinite(value).all()):
                raise ContractError("invalid task ranker weights")
        ranker.model.load_state_dict(weights)
        if parameter_digest(ranker.model) != sha256(state["model_sha256"]):
            raise ContractError("task ranker parameter identity differs")
        ranker.training = dict(training)
        return ranker
