"""Schema v1.3.2 contracts for YGO-Kito Axis & Generic Cognition Module.

Implements strict tri-state evidence, five independent quantities, layered verdicts,
member boundary separation, replay event logs, sample records, and downstream output DTOs.
"""
from dataclasses import asdict, dataclass, field
import hashlib
import json
from typing import Any, Optional

SCHEMA_VERSION = "1.3.2"

TASK_MODES = ("open_discovery", "goal_search", "unit_evaluation")
QUERY_SCOPES = ("deck_only", "card_pool")
EVIDENCE_STATES = ("feasible", "infeasible", "unknown")
NECESSITY_STATUSES = ("proven_necessary", "replaceable", "unknown")
EVENT_TYPES = ("MOVE", "POS_CHANGE", "CHAIN_NEGATED", "CHAIN_DISABLED", "RESTRICTION")
ATTRIBUTION_MODES = ("mode_a_heuristic", "mode_b_direct")
SOURCE_TYPES = (
    "historical_mechanism",
    "counterfactual",
    "active_exploration",
    "hard_negative_and_correction",
)
SPLITS = ("train", "dev", "calibration", "frozen_regression", "test")

# Fixed non-answer-derived open-discovery function types (Section 3.1).
FUNCTION_VOCAB = (
    "resource_conversion",
    "search",
    "recover",
    "summon_extension",
    "response_disruption",
    "protection",
    "sustain_loop",
    "material_supply",
    "board_removal",
)

RELATION_TYPES = (
    "supply_demand",
    "trigger",
    "substitute",
    "conflict",
    "quantity_dependency",
)


class AxisContractError(ValueError):
    """Raised when an axis cognition v1.3.2 contract invariant is violated."""


def canonical_digest(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _check_non_neg_int_or_none(value: Any, name: str) -> Optional[int]:
    if value is None:
        return None
    if type(value) is not int or value < 0:
        raise AxisContractError(f"{name} must be non-negative int or None (got {value!r})")
    return value


@dataclass(frozen=True)
class QuantityState:
    """Five strictly independent quantities (Section 1.3.4).

    `None` means unknown/unobserved and is NEVER coerced to 0.
    """
    unit_required: dict[str, int] = field(default_factory=dict)
    unit_allocated: dict[str, int] = field(default_factory=dict)
    deck_inventory: Optional[dict[str, int]] = None
    state_accessible: Optional[dict[str, int]] = None
    reserved_resources: Optional[dict[str, int]] = None

    def __post_init__(self):
        for name in ("unit_required", "unit_allocated"):
            val = getattr(self, name)
            if not isinstance(val, dict):
                raise AxisContractError(f"{name} must be dict[str, int]")
            for k, v in val.items():
                if not isinstance(k, str) or type(v) is not int or v < 0:
                    raise AxisContractError(f"invalid entry in {name}: {k}={v!r}")
        for name in ("deck_inventory", "state_accessible", "reserved_resources"):
            val = getattr(self, name)
            if val is not None:
                if not isinstance(val, dict):
                    raise AxisContractError(f"{name} must be dict[str, int] or None")
                for k, v in val.items():
                    if not isinstance(k, str) or type(v) is not int or v < 0:
                        raise AxisContractError(f"invalid entry in {name}: {k}={v!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "unit_required": dict(self.unit_required),
            "unit_allocated": dict(self.unit_allocated),
            "deck_inventory": None if self.deck_inventory is None else dict(self.deck_inventory),
            "state_accessible": None if self.state_accessible is None else dict(self.state_accessible),
            "reserved_resources": None if self.reserved_resources is None else dict(self.reserved_resources),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "QuantityState":
        return cls(
            unit_required=dict(data.get("unit_required") or {}),
            unit_allocated=dict(data.get("unit_allocated") or {}),
            deck_inventory=None if data.get("deck_inventory") is None else dict(data["deck_inventory"]),
            state_accessible=None if data.get("state_accessible") is None else dict(data["state_accessible"]),
            reserved_resources=None if data.get("reserved_resources") is None else dict(data["reserved_resources"]),
        )


@dataclass(frozen=True)
class TriStateEvidence:
    """Tri-state judgment bound to scope, rule version, and evidence (Section 1.3.1)."""
    status: str
    evidence_refs: tuple[str, ...] = ()
    unknown_reason: Optional[str] = None
    certificate_ref: Optional[str] = None
    verification_scope: Optional[str] = None

    def __post_init__(self):
        if self.status not in EVIDENCE_STATES:
            raise AxisContractError(f"status must be in {EVIDENCE_STATES}, got {self.status!r}")
        if self.status == "feasible" and not self.evidence_refs:
            raise AxisContractError("feasible conclusion requires at least one witness/rule evidence_ref")
        if self.status == "infeasible" and not (self.certificate_ref or self.evidence_refs):
            raise AxisContractError("infeasible conclusion requires necessity violation or exhaustive certificate")
        if self.status == "unknown" and not self.unknown_reason:
            raise AxisContractError("unknown conclusion requires unknown_reason")

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "evidence_refs": list(self.evidence_refs),
            "unknown_reason": self.unknown_reason,
            "certificate_ref": self.certificate_ref,
            "verification_scope": self.verification_scope,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TriStateEvidence":
        return cls(
            status=data["status"],
            evidence_refs=tuple(data.get("evidence_refs") or ()),
            unknown_reason=data.get("unknown_reason"),
            certificate_ref=data.get("certificate_ref"),
            verification_scope=data.get("verification_scope"),
        )


@dataclass(frozen=True)
class LayeredVerdict:
    """Six independent output layers (Section 1.3.2)."""
    path_validity: TriStateEvidence
    unit_completeness: TriStateEvidence
    mechanism_feasibility: TriStateEvidence
    deck_compatibility: TriStateEvidence
    state_readiness: TriStateEvidence
    environment_value: dict[str, Any] = field(
        default_factory=lambda: {"status": "unverified", "score": None, "uncertainty": None}
    )

    def __post_init__(self):
        if not isinstance(self.environment_value, dict):
            raise AxisContractError("environment_value must be a dict")
        if self.environment_value.get("status") not in ("unverified", "verified_l0", "verified_l1", "verified_l2"):
            raise AxisContractError(f"invalid environment_value status: {self.environment_value.get('status')!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "path_validity": self.path_validity.to_dict(),
            "unit_completeness": self.unit_completeness.to_dict(),
            "mechanism_feasibility": self.mechanism_feasibility.to_dict(),
            "deck_compatibility": self.deck_compatibility.to_dict(),
            "state_readiness": self.state_readiness.to_dict(),
            "environment_value": dict(self.environment_value),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LayeredVerdict":
        return cls(
            path_validity=TriStateEvidence.from_dict(data["path_validity"]),
            unit_completeness=TriStateEvidence.from_dict(data["unit_completeness"]),
            mechanism_feasibility=TriStateEvidence.from_dict(data["mechanism_feasibility"]),
            deck_compatibility=TriStateEvidence.from_dict(data["deck_compatibility"]),
            state_readiness=TriStateEvidence.from_dict(data["state_readiness"]),
            environment_value=dict(data.get("environment_value") or {"status": "unverified", "score": None}),
        )


@dataclass(frozen=True)
class MemberBoundary:
    """Separated member roles and necessity boundaries (Section 1.3.5)."""
    verified_route_members: tuple[str, ...] = ()
    required_functional_slots: tuple[str, ...] = ()
    proven_necessary_cards: tuple[str, ...] = ()
    verified_alternatives: tuple[dict[str, Any], ...] = ()
    necessity_status: str = "unknown"
    cycle_bounds: Optional[dict[str, Any]] = None

    def __post_init__(self):
        if self.necessity_status not in NECESSITY_STATUSES:
            raise AxisContractError(f"invalid necessity_status: {self.necessity_status!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "verified_route_members": list(self.verified_route_members),
            "required_functional_slots": list(self.required_functional_slots),
            "proven_necessary_cards": list(self.proven_necessary_cards),
            "verified_alternatives": [dict(a) for a in self.verified_alternatives],
            "necessity_status": self.necessity_status,
            "cycle_bounds": None if self.cycle_bounds is None else dict(self.cycle_bounds),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MemberBoundary":
        return cls(
            verified_route_members=tuple(data.get("verified_route_members") or ()),
            required_functional_slots=tuple(data.get("required_functional_slots") or ()),
            proven_necessary_cards=tuple(data.get("proven_necessary_cards") or ()),
            verified_alternatives=tuple(dict(a) for a in (data.get("verified_alternatives") or ())),
            necessity_status=data.get("necessity_status", "unknown"),
            cycle_bounds=data.get("cycle_bounds"),
        )


@dataclass(frozen=True)
class EventRecord:
    """Section 4.2 minimal event record."""
    seq_id: int
    action_id: Optional[str]
    parent_event_id: Optional[str]
    turn: int
    phase: str
    chain_idx: Optional[int]
    event_type: str
    card_code: Optional[int]
    card_instance_id: Optional[str]
    from_loc: Optional[dict[str, Any]] = None
    to_loc: Optional[dict[str, Any]] = None
    reason_mask: Optional[int] = None
    move_classes: tuple[str, ...] = ()
    source: Optional[dict[str, Any]] = None
    state_delta_ref: Optional[str] = None
    decision_context_ref: Optional[str] = None
    payload: Optional[dict[str, Any]] = None

    def __post_init__(self):
        if self.event_type not in EVENT_TYPES:
            raise AxisContractError(f"unsupported event_type: {self.event_type!r}")
        if self.event_type != "MOVE" and (self.from_loc is not None or self.to_loc is not None):
            raise AxisContractError(f"non-MOVE event {self.event_type} must not force-fill move locations")

    def to_dict(self) -> dict[str, Any]:
        d = {
            "seq_id": self.seq_id,
            "action_id": self.action_id,
            "parent_event_id": self.parent_event_id,
            "turn": self.turn,
            "phase": self.phase,
            "chain_idx": self.chain_idx,
            "event_type": self.event_type,
            "card_code": self.card_code,
            "card_instance_id": self.card_instance_id,
            "from_loc": self.from_loc,
            "to_loc": self.to_loc,
            "reason_mask": self.reason_mask,
            "move_classes": list(self.move_classes),
            "source": self.source,
            "state_delta_ref": self.state_delta_ref,
            "decision_context_ref": self.decision_context_ref,
        }
        if self.payload is not None:
            d["payload"] = self.payload
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EventRecord":
        return cls(
            seq_id=data["seq_id"],
            action_id=data.get("action_id"),
            parent_event_id=data.get("parent_event_id"),
            turn=data["turn"],
            phase=data["phase"],
            chain_idx=data.get("chain_idx"),
            event_type=data["event_type"],
            card_code=data.get("card_code"),
            card_instance_id=data.get("card_instance_id"),
            from_loc=data.get("from_loc"),
            to_loc=data.get("to_loc"),
            reason_mask=data.get("reason_mask"),
            move_classes=tuple(data.get("move_classes") or ()),
            source=data.get("source"),
            state_delta_ref=data.get("state_delta_ref"),
            decision_context_ref=data.get("decision_context_ref"),
            payload=data.get("payload"),
        )


@dataclass(frozen=True)
class ReplayEventLog:
    schema_version: str
    replay_meta: dict[str, Any]
    events: tuple[EventRecord, ...]

    def __post_init__(self):
        if self.schema_version != SCHEMA_VERSION:
            raise AxisContractError(f"schema_version must be {SCHEMA_VERSION}")
        if self.replay_meta.get("attribution_mode") not in ATTRIBUTION_MODES:
            raise AxisContractError("invalid attribution_mode in replay_meta")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "replay_meta": dict(self.replay_meta),
            "events": [e.to_dict() for e in self.events],
        }


@dataclass(frozen=True)
class NaturalCandidate:
    """Single natural candidate produced strictly from natural inputs (Section 4.3)."""
    candidate_id: str
    derived_function: str
    members: tuple[str, ...]
    unit_required: dict[str, int]
    unit_allocated: dict[str, int]
    evidence_refs: tuple[str, ...]
    source_channel: str
    score_prior: float = 0.0
    is_exploration_quota: bool = False
    is_low_freq_or_zero_cooccur: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "derived_function": self.derived_function,
            "members": list(self.members),
            "unit_required": dict(self.unit_required),
            "unit_allocated": dict(self.unit_allocated),
            "evidence_refs": list(self.evidence_refs),
            "source_channel": self.source_channel,
            "score_prior": self.score_prior,
            "is_exploration_quota": self.is_exploration_quota,
            "is_low_freq_or_zero_cooccur": self.is_low_freq_or_zero_cooccur,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "NaturalCandidate":
        return cls(
            candidate_id=data["candidate_id"],
            derived_function=data["derived_function"],
            members=tuple(data["members"]),
            unit_required=dict(data["unit_required"]),
            unit_allocated=dict(data["unit_allocated"]),
            evidence_refs=tuple(data.get("evidence_refs") or ()),
            source_channel=data["source_channel"],
            score_prior=float(data.get("score_prior", 0.0)),
            is_exploration_quota=bool(data.get("is_exploration_quota", False)),
            is_low_freq_or_zero_cooccur=bool(data.get("is_low_freq_or_zero_cooccur", False)),
        )


@dataclass(frozen=True)
class SupervisionTarget:
    """Isolated supervision target for evaluation/training loss only (Section 4.3)."""
    target_id: str
    goal: str
    path_validity: str
    mechanism_feasibility: str
    verified_route_members: tuple[str, ...]
    hard_requirements: dict[str, int]
    alternatives: tuple[tuple[str, ...], ...] = ()
    necessity_status: str = "unknown"
    proof_scope: str = "deck_only"
    allowed_candidate_refs: tuple[str, ...] = ()
    relations: tuple[dict[str, Any], ...] = ()
    deck_compatibility: Optional[str] = None
    unit_completeness: Optional[str] = None
    state_readiness: Optional[str] = None
    unknown_reason: Optional[str] = None

    def __post_init__(self):
        for f in ("path_validity", "mechanism_feasibility"):
            val = getattr(self, f)
            if val not in EVIDENCE_STATES:
                raise AxisContractError(f"{f} must be tri-state, got {val!r}")
        if self.necessity_status not in NECESSITY_STATUSES:
            raise AxisContractError(f"invalid necessity_status: {self.necessity_status!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_id": self.target_id,
            "goal": self.goal,
            "path_validity": self.path_validity,
            "mechanism_feasibility": self.mechanism_feasibility,
            "verified_route_members": list(self.verified_route_members),
            "hard_requirements": dict(self.hard_requirements),
            "alternatives": [list(a) for a in self.alternatives],
            "necessity_status": self.necessity_status,
            "proof_scope": self.proof_scope,
            "allowed_candidate_refs": list(self.allowed_candidate_refs),
            "relations": [dict(r) for r in self.relations],
            "deck_compatibility": self.deck_compatibility,
            "unit_completeness": self.unit_completeness,
            "state_readiness": self.state_readiness,
            "unknown_reason": self.unknown_reason,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SupervisionTarget":
        return cls(
            target_id=data["target_id"],
            goal=data["goal"],
            path_validity=data["path_validity"],
            mechanism_feasibility=data["mechanism_feasibility"],
            verified_route_members=tuple(data["verified_route_members"]),
            hard_requirements=dict(data["hard_requirements"]),
            alternatives=tuple(tuple(a) for a in (data.get("alternatives") or ())),
            necessity_status=data.get("necessity_status", "unknown"),
            proof_scope=data.get("proof_scope", "deck_only"),
            allowed_candidate_refs=tuple(data.get("allowed_candidate_refs") or ()),
            relations=tuple(dict(r) for r in (data.get("relations") or ())),
            deck_compatibility=data.get("deck_compatibility"),
            unit_completeness=data.get("unit_completeness"),
            state_readiness=data.get("state_readiness"),
            unknown_reason=data.get("unknown_reason"),
        )


@dataclass
class SampleRecord:
    """Section 4.3 minimal sample contract."""
    schema_version: str
    sample_id: str
    source_group_id: str
    split: str
    source_type: str
    as_of: str
    versions: dict[str, Any]
    query: dict[str, Any]
    candidate_generation: dict[str, Any]
    supervision: dict[str, Any]

    def __post_init__(self):
        if self.schema_version != SCHEMA_VERSION:
            raise AxisContractError(f"sample schema_version must be {SCHEMA_VERSION}")
        if self.split not in SPLITS:
            raise AxisContractError(f"invalid split: {self.split!r}")
        if self.source_type not in SOURCE_TYPES:
            raise AxisContractError(f"invalid source_type: {self.source_type!r}")
        mode = self.query.get("task_mode")
        if mode not in TASK_MODES:
            raise AxisContractError(f"invalid task_mode: {mode!r}")
        scope = self.query.get("scope")
        if scope not in QUERY_SCOPES:
            raise AxisContractError(f"invalid scope: {scope!r}")
        if mode == "open_discovery" and self.query.get("goal") is not None:
            raise AxisContractError("open_discovery query.goal must be None (Section 3.1)")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "sample_id": self.sample_id,
            "source_group_id": self.source_group_id,
            "split": self.split,
            "source_type": self.source_type,
            "as_of": self.as_of,
            "versions": dict(self.versions),
            "query": dict(self.query),
            "candidate_generation": dict(self.candidate_generation),
            "supervision": dict(self.supervision),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SampleRecord":
        return cls(
            schema_version=data["schema_version"],
            sample_id=data["sample_id"],
            source_group_id=data["source_group_id"],
            split=data["split"],
            source_type=data["source_type"],
            as_of=data["as_of"],
            versions=dict(data["versions"]),
            query=dict(data["query"]),
            candidate_generation=dict(data["candidate_generation"]),
            supervision=dict(data["supervision"]),
        )


@dataclass(frozen=True)
class VersionManifest:
    """Atomic release/rollback binding manifest (Section 8.1)."""
    manifest_id: str
    code_version: str
    base_model_sha256: Optional[str]
    env_head_sha256: Optional[str]
    card_db_sha256: str
    scripts_sha256: Optional[str]
    rule_version: str
    index_sha256: Optional[str]
    split_sha256: Optional[str]
    interface_version: str = SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DownstreamOutput:
    """Section 8.1 minimal downstream output contract."""
    task_mode: str
    query_scope: str
    goal: Optional[str]
    unit_members: tuple[str, ...]
    required_constraints: dict[str, Any]
    verified_route_members: tuple[str, ...]
    necessity_status: str
    alternatives: tuple[dict[str, Any], ...]
    functional_roles: dict[str, str]
    completeness: TriStateEvidence
    compatibility: TriStateEvidence
    state_readiness: TriStateEvidence
    environment_value: dict[str, Any]
    evidence_refs: tuple[str, ...]
    unknown_reason: Optional[str]
    budget_used: dict[str, Any]
    version_manifest: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_mode": self.task_mode,
            "query_scope": self.query_scope,
            "goal": self.goal,
            "unit_members": list(self.unit_members),
            "required_constraints": dict(self.required_constraints),
            "verified_route_members": list(self.verified_route_members),
            "necessity_status": self.necessity_status,
            "alternatives": [dict(a) for a in self.alternatives],
            "functional_roles": dict(self.functional_roles),
            "completeness": self.completeness.to_dict(),
            "compatibility": self.compatibility.to_dict(),
            "state_readiness": self.state_readiness.to_dict(),
            "environment_value": dict(self.environment_value),
            "evidence_refs": list(self.evidence_refs),
            "unknown_reason": self.unknown_reason,
            "budget_used": dict(self.budget_used),
            "version_manifest": dict(self.version_manifest),
        }
