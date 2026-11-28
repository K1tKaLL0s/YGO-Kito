"""Bounded building DTOs. Well-formed lists require separate rule validation."""

from dataclasses import asdict, dataclass
from collections import Counter
import hashlib
import json

from .agent_registry import identifier
from .contracts import Versions
from .validation import ContractError, array, canonical_json, fields, integer, member, text

ZONES = ("main", "extra", "side")
SUMMON_ROUTE_TYPES = {'fusion_summon': 0x40, 'synchro_summon': 0x2000, 'xyz_summon': 0x800000,
                      'link_summon': 0x4000000, 'ritual_summon': 0x80}
DISCOVERY_GOALS = (*SUMMON_ROUTE_TYPES, 'effect_resolution')
EXTRA_ROUTE_GOALS = ('fusion_summon', 'synchro_summon', 'xyz_summon', 'link_summon')


def digest(value):
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


@dataclass(frozen=True)
class DeckParts:
    main: tuple[int, ...]
    extra: tuple[int, ...] = ()
    side: tuple[int, ...] = ()

    def __post_init__(self):
        for zone in ZONES:
            cards = getattr(self, zone)
            if not isinstance(cards, tuple) or len(cards) > (60 if zone == "main" else 15):
                raise ContractError("deck parts exceed DTO bounds")
            for code in cards:
                integer(code, "deck card ID", 1, 2**32 - 1)

    @classmethod
    def from_dict(cls, value):
        d = fields(value, set(ZONES))
        return cls(*(tuple(array(d[zone], zone)) for zone in ZONES))

    def to_dict(self):
        return {zone: list(getattr(self, zone)) for zone in ZONES}


@dataclass(frozen=True)
class BuildTask:
    task_id: str
    environment: dict
    goal: dict
    sizes: dict
    pool: tuple[int, ...]
    requirements: tuple[dict, ...]
    annotations: tuple[dict, ...]
    candidate_budget: int = 16
    source: str = "engineering_fixture"
    schema_version: int = 1

    @property
    def is_formal_construction(self):
        return (self.schema_version == 4 and self.source == "user_provided"
                and self.task_id.startswith("formal-"))

    def __post_init__(self):
        integer(self.schema_version, "build schema", 1, 4)
        identifier(self.task_id)
        member(self.source, "build task source", ("engineering_fixture", "user_provided"))
        env = fields(self.environment, {"environment_id", "versions", "authority", "release_cutoff"})
        identifier(env["environment_id"])
        Versions.from_dict(env["versions"])
        member(env["authority"], "environment authority", ("custom", "community", "official"))
        # A descriptor is not historical-rule approval. Period-aware assets must
        # still match the exact environment and validate every allowed card.
        if env["authority"] != "custom":
            raise ContractError("official/community authority requires separately verified runtime evidence")
        if env["release_cutoff"] is not None:
            from datetime import date
            try:
                if date.fromisoformat(env["release_cutoff"]).isoformat()!=env["release_cutoff"]:
                    raise ValueError()
            except (TypeError,ValueError) as error:
                raise ContractError("explicit release cutoff must be YYYY-MM-DD") from error
        semantic = self.goal.get("kind") == "deck_constraints" if isinstance(self.goal,dict) else False
        if semantic:
            if self.schema_version != 4:raise ContractError("semantic goals require schema 4")
            from .build_semantics import validate_goal
            validate_goal(self.goal,self.pool)
            goal=self.goal
        else:
            goal = fields(self.goal, {"kind", "card_id", "starting_conditions"}, {"route", "fusion_witness", "effect_objective"})
            member(goal["kind"], "building goal", ('normal_summon', *DISCOVERY_GOALS))
            integer(goal["card_id"], "goal card", 1, 2**32 - 1)
            if goal['kind'] in ('link_summon', 'ritual_summon', 'effect_resolution') and (self.schema_version < 3 or 'route' in goal):
                raise ContractError('this objective uses bounded v3 discovery')
            if goal['kind'] == 'effect_resolution':
                objective = fields(goal.get('effect_objective'), {'kind', 'effect_index', 'minimum'})
                member(objective['kind'], 'observable effect objective', ('draw', 'mill'))
                integer(objective['effect_index'], 'printed effect index', 0, 10)
                integer(objective['minimum'], 'public effect quantity', 1, 30)
            elif 'effect_objective' in goal:
                raise ContractError('effect objective requires a resolution goal')
            if goal['kind']=='fusion_summon':
                from .fusion_witness import validate_fusion_witness
                validate_fusion_witness(goal.get('fusion_witness'),self.pool)
            elif 'fusion_witness' in goal:
                raise ContractError('fusion evidence cannot silently change another summon objective')
            start = fields(goal["starting_conditions"], {"player", "turn", "requires_opening_hand"})
            integer(start["player"], "goal player", 0, 0)
            integer(start["turn"], "goal turn", 1, 1)
            opening = array(start["requires_opening_hand"], "opening-hand requirements")
            integer(len(opening), "opening-hand requirement count", 1, 5)
            for code in opening:
                integer(code, "opening-hand card ID", 1, 2**32 - 1)
            if goal["kind"] == "normal_summon":
                if opening != [goal["card_id"]] or "route" in goal:
                    raise ContractError("normal-summon proof requires the declared goal card in the opening hand")
            else:
                if self.schema_version < 2 or (self.schema_version == 2 and "route" not in goal):
                    raise ContractError("extra goals require explicit v2 intents or bounded v3 discovery")
                route = array(goal.get("route", []), "route intents")
                if "route" in goal:
                    integer(len(route), "route intent count", 1, 16)
                for intent in route:
                    fields(intent, {"operation", "card_ids"})
                    member(intent["operation"], "route operation", ("activate", "summon", "search", "special_summon"))
                    ids = array(intent["card_ids"], "route card IDs")
                    integer(len(ids), "route card count", 1, 8 if intent["operation"] == "search" else 1)
                    for code in ids:
                        integer(code, "route card", 1, 2**32 - 1)
                if route and route[-1] != {"operation": "special_summon", "card_ids": [goal["card_id"]]}:
                    raise ContractError("extra-deck route must end with the declared goal summon")
        fields(self.sizes, set(ZONES))
        for zone in ZONES:
            integer(self.sizes[zone], zone + " size", 40 if zone == "main" else 0, 60 if zone == "main" else 15)
        if not isinstance(self.pool, tuple) or list(self.pool) != sorted(set(self.pool)):
            raise ContractError("task card pool must be sorted and unique")
        integer(len(self.pool), "building pool size", 1)
        for code in self.pool:
            integer(code, "pool card", 1, 2**32 - 1)
        seen = set()
        for req in self.requirements:
            fields(req, {"zone", "card_id", "minimum", "maximum"})
            member(req["zone"], "requirement zone", ZONES)
            integer(req["card_id"], "required card ID", 1, 2**32 - 1)
            if req["card_id"] not in self.pool or (req["zone"], req["card_id"]) in seen:
                raise ContractError("required card absent from pool or duplicated")
            seen.add((req["zone"], req["card_id"]))
            integer(req["minimum"], "required minimum", 0, 3)
            integer(req["maximum"], "required maximum", req["minimum"], 3)
        if not semantic:
            goal_zone = 'extra' if goal['kind'] in EXTRA_ROUTE_GOALS else 'main'
            if not any(r["zone"] == goal_zone and r["card_id"] == goal["card_id"] and r["minimum"] >= 1 for r in self.requirements):
                raise ContractError("goal card requires an explicit minimum in its deck section")
            if goal["kind"] != "normal_summon":
                for code, count in Counter(opening).items():
                    if not any(r["zone"] == "main" and r["card_id"] == code and r["minimum"] >= count for r in self.requirements):
                        raise ContractError("opening requirements require explicit main-deck minima")
                if any(code not in self.pool for step in goal.get("route", []) for code in step["card_ids"]):
                    raise ContractError("route intent card outside the task pool")
        if any(sum(r["minimum"] for r in self.requirements if r["zone"] == zone) > self.sizes[zone] for zone in ZONES):
            raise ContractError("required minimum counts exceed declared section size")
        # A v3 native projection inherits the formal parent's empty annotation vocabulary.
        native_formal_cb = (self.schema_version == 3 and self.source == "user_provided"
                            and self.task_id.startswith("formal-cb-") and goal["kind"] in DISCOVERY_GOALS)
        integer(len(self.annotations), "context annotation count",
                0 if self.is_formal_construction or native_formal_cb else 1, 16)
        for annotation in self.annotations:
            fields(annotation, {"tag", "layer", "source", "subject", "condition"})
            member(annotation["layer"], "annotation layer", ("fact", "engineering_goal", "engineering_proxy", "model_inference", "human"))
            member(annotation["subject"], "annotation subject", ("self", "opponent", "both"))
            for key in ("tag", "source", "condition"):
                text(annotation[key], key)
                if len(annotation[key]) > 256:
                    raise ContractError("building context text exceeds budget")
            if "·" not in annotation["tag"]:
                raise ContractError("building tags must preserve the · connector")
        integer(self.candidate_budget, "building candidate budget", 2, 32)
        # Detach nested mutable caller data; model output never replaces the task.
        for name in ("environment", "goal", "sizes", "requirements", "annotations"):
            value = json.loads(canonical_json(getattr(self, name)))
            object.__setattr__(self, name, tuple(value) if name in ("requirements", "annotations") else value)
        if semantic and 'route_goal' in self.goal:
            from .build_semantics import route_task
            route_task(self)  # Reuse the same strict starting-condition/minimum contracts.

    @classmethod
    def from_dict(cls, value):
        d = dict(fields(value, {"schema_version", "task_id", "environment", "goal", "sizes", "pool", "requirements", "annotations", "source", "candidate_budget"}))
        for name in ("pool", "requirements", "annotations"):
            d[name] = tuple(array(d[name], name))
        return cls(**d)

    def to_dict(self):
        return json.loads(canonical_json(asdict(self)))

    @property
    def sha256(self):
        return digest(self.to_dict())
