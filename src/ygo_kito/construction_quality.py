"""Functional log2 construction quality, bound to the host task and policy.

The evaluator computes P, V1, V2 and S from surviving physical inputs.
Archived scalar records are handled by continuation migration, never by an
alternative evaluator or a legacy scoring record type.
"""

import os
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from math import fsum, isfinite

from .build_contracts import digest
from .validation import ContractError, integer, member, text

# All active consumers use this contract. Legacy types are archive inputs only.
FUNCTIONAL_QUALITY_VERSION = "construction-quality-evaluation-v4-functional-log2"
FUNCTIONAL_QUALITY_VERSION_V5 = "construction-quality-evaluation-v5-interruption-log2"
SUPPORTED_FUNCTIONAL_QUALITY_VERSIONS = (FUNCTIONAL_QUALITY_VERSION, FUNCTIONAL_QUALITY_VERSION_V5)
SIDE_SCORING_VERSION = "construction-side-scoring-v1"
SIDE_BASE_SCORE = 1.0
SIDE_ALL_EFFECTS_BONUS = 0.30
SIDE_INTERRUPTION_BONUS = 0.30
SIDE_DEAD_PENALTY = 2.0
INTERRUPTION_HARD = frozenset({
    "negate_activation", "negate_effect", "negate_summon",
    "prevent_activation", "prevent_summon", "prevent_special_summon",
    "prevent_effect", "prevent_draw", "prevent_search",
    "special_summon_limit", "banish_replacement", "effect_change", "change_effect",
})
INTERRUPTION_SOFT = frozenset({
    "destroy", "banish", "send_grave", "return_hand", "return_deck",
    "change_position", "control_change", "take_control", "attach_xyz_material",
    "discard", "hand_rip", "flip_facedown", "shuffle_deck", "release", "tribute",
    "change_atk", "reduce_atk", "negate_attack", "attack_negate", "atk_change",
})
INTERRUPTION_ADVANTAGE = frozenset({
    "draw", "search", "recover", "add_hand", "summon", "special_summon",
    "fusion_summon", "ritual_summon", "synchro_summon", "xyz_summon",
    "link_summon", "pendulum_summon", "set", "counter_change",
})
# Compatibility aliases for the earlier Side-only naming.
SIDE_INTERRUPTION_ALWAYS = INTERRUPTION_HARD
SIDE_INTERRUPTION_SOFT = INTERRUPTION_SOFT
UTILITY_CURVE_LOG2 = "log2"
UTILITY_CURVE_DECK_VOLUME = "deck_volume"
VOLUME_UTILITY_VERSION = "construction-volume-utility-v1"
VOLUME_UTILITY_MODE = "piecewise_linear_log"
VOLUME_UTILITY_KNEE_RATIO = 0.60
VOLUME_UTILITY_LINEAR_SLOPE = 1.0
VOLUME_UTILITY_TAIL_SCALE = 0.25
VOLUME_UTILITY_REFERENCE_MAIN = 40.0
COPY_DISCOUNT_VERSION = "construction-copy-discount-v1"
COPY_DISCOUNT_MAIN_DEFAULT = (1.0, 0.75, 0.50)
COPY_DISCOUNT_EXTRA_DEFAULT = (1.0, 0.45, 0.05)


def interruption_class(kind, owner):
    """Canonical interruption taxonomy shared by resident and Side scoring.

    Hard negation/lock counts unless the effect belongs to the owner itself;
    soft removal counts only against the opponent. Advantage kinds never count.
    """
    if not isinstance(kind, str):
        return None
    if kind in INTERRUPTION_HARD or kind.startswith(("negate_", "prevent_", "disable_")):
        return "hard" if owner in (None, "opponent", "both") else None
    if kind in INTERRUPTION_SOFT and owner in ("opponent", "both"):
        return "soft"
    return None


def volume_utility_defaults():
    """Host defaults for the dedicated draw / blind-mill / blind-banish curve."""
    return dict(
        version=VOLUME_UTILITY_VERSION,
        mode=VOLUME_UTILITY_MODE,
        knee_ratio=VOLUME_UTILITY_KNEE_RATIO,
        linear_slope=VOLUME_UTILITY_LINEAR_SLOPE,
        tail_scale=VOLUME_UTILITY_TAIL_SCALE,
    )


def volume_utility_config(value):
    """Validate optional host-owned deck-volume marginal utility parameters."""
    if value is None:
        return None
    required = {"version", "mode", "knee_ratio", "linear_slope", "tail_scale"}
    if not isinstance(value, dict) or set(value) != required:
        raise ContractError("volume utility configuration fields differ")
    if value["version"] != VOLUME_UTILITY_VERSION or value["mode"] != VOLUME_UTILITY_MODE:
        raise ContractError("volume utility version or mode differs")
    for key in ("knee_ratio", "linear_slope", "tail_scale"):
        num = value[key]
        if type(num) not in (int, float) or not isfinite(num) or num <= 0:
            raise ContractError(f"volume utility {key} must be a positive finite number")
    if not 0 < float(value["knee_ratio"]) <= 1.0:
        raise ContractError("volume utility knee_ratio must lie in (0, 1]")
    if float(value["tail_scale"]) >= float(value["linear_slope"]):
        raise ContractError("volume utility tail_scale must be smaller than linear_slope")
    return deepcopy(value)


def copy_discount_defaults():
    """Host defaults for stepped same-name copy marginal weights (Main / Extra)."""
    return dict(
        version=COPY_DISCOUNT_VERSION,
        main=list(COPY_DISCOUNT_MAIN_DEFAULT),
        extra=list(COPY_DISCOUNT_EXTRA_DEFAULT),
    )


def copy_discount_config(value):
    """Validate optional host-owned same-name copy marginal weight schedules."""
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {"version", "main", "extra"}:
        raise ContractError("copy discount configuration fields differ")
    if value["version"] != COPY_DISCOUNT_VERSION:
        raise ContractError("copy discount version differs")
    normalized = {}
    for zone in ("main", "extra"):
        weights = value[zone]
        if not isinstance(weights, (list, tuple)) or len(weights) != 3:
            raise ContractError(f"copy discount {zone} weights must be a 3-element sequence")
        parsed = []
        for item in weights:
            if type(item) not in (int, float) or not isfinite(item):
                raise ContractError(f"copy discount {zone} weights must be finite numbers")
            parsed.append(float(item))
        if abs(parsed[0] - 1.0) > 1e-12 or not (parsed[0] >= parsed[1] >= parsed[2] >= 0.0):
            raise ContractError(f"copy discount {zone} weights must satisfy 1.0 == w1 >= w2 >= w3 >= 0.0")
        normalized[zone] = parsed
    return dict(version=COPY_DISCOUNT_VERSION, **normalized)


def utility_curve_for_semantics(semantics):
    """Classify which effect families use the 60% Main-deck volume curve.

    Strictly semantic (zero card-name/ID/theme branching):
    - draw (self / both)
    - blind decktop mill (random send_grave from deck)
    - blind decktop banish (random banish from deck)
    """
    if not isinstance(semantics, dict):
        return UTILITY_CURVE_LOG2
    kind = semantics.get("kind")
    from_zones = semantics.get("from_zones") or ()
    owner = semantics.get("owner")
    selection = semantics.get("selection")
    if kind == "draw" and owner in (None, "self", "both"):
        return UTILITY_CURVE_DECK_VOLUME
    if kind == "send_grave" and "deck" in from_zones and selection == "random":
        return UTILITY_CURVE_DECK_VOLUME
    if kind == "banish" and "deck" in from_zones and selection == "random":
        return UTILITY_CURVE_DECK_VOLUME
    return UTILITY_CURVE_LOG2


def deck_volume_utility(amount, config, *, reference_main=VOLUME_UTILITY_REFERENCE_MAIN):
    """Fast growth up to ~60% of Main Deck, then heavily damped log saturation."""
    from math import log2
    if amount <= 0:
        return 0.0
    if config is None:
        return log2(1.0 + amount)
    knee = float(config["knee_ratio"]) * float(reference_main)
    slope = float(config["linear_slope"])
    tail = float(config["tail_scale"])
    if amount <= knee:
        return slope * amount
    return slope * knee + tail * log2(1.0 + (amount - knee))


def family_channel_utility(amount, curve, volume_config):
    """Evaluate per-channel utility using either deck-volume or standard log2."""
    from math import log2
    if curve == UTILITY_CURVE_DECK_VOLUME and volume_config is not None:
        return deck_volume_utility(amount, volume_config)
    return log2(1.0 + amount)
FUNCTION_DICTIONARY_VERSION = "construction-functions-v1"
FUNCTIONAL_SCOPE = ("functions", "self", "joint", "impacts", "generic", "side")
INTERRUPTION_HAS_WEIGHT = 0.30
INTERRUPTION_SUPPORTED_WEIGHT = 0.20


def functional_quality_config(value):
    """Validate host-owned functional units; legacy units cannot be inferred."""
    if not isinstance(value, dict):
        raise ContractError("explicit functional quality configuration required")
    required = {"evaluator_version", "function_dictionary_version", "theme_rules",
                "side_directions", "required_scope"}
    optional = {"completion_budget", "theme_profile", "interruption_bonus", "side_scoring", "side_weight", "dead_penalty", "volume_utility", "copy_discount"}
    if set(value) - required - optional or required - set(value):
        raise ContractError("functional quality configuration fields differ")
    eval_version = value["evaluator_version"]
    if eval_version not in SUPPORTED_FUNCTIONAL_QUALITY_VERSIONS:
        raise ContractError("functional evaluator version differs")
    if eval_version == FUNCTIONAL_QUALITY_VERSION:
        if "interruption_bonus" in value:
            raise ContractError("v4 functional quality cannot configure interruption bonus")
    else:
        bonus = value.get("interruption_bonus")
        if (not isinstance(bonus, dict)
                or set(bonus) != {"has_interruption_weight", "supported_interruption_weight"}
                or any(type(bonus[k]) not in (int, float) or not isfinite(bonus[k]) for k in bonus)
                or abs(bonus["has_interruption_weight"] - INTERRUPTION_HAS_WEIGHT) > 1e-12
                or abs(bonus["supported_interruption_weight"] - INTERRUPTION_SUPPORTED_WEIGHT) > 1e-12):
            raise ContractError("v5 interruption bonus requires fixed 0.30/0.20 weights")
    if "side_scoring" in value:
        side_scoring_config(value["side_scoring"])
    if "side_weight" in value:
        weight = value["side_weight"]
        if type(weight) not in (int, float) or not isfinite(weight) or not 0 <= weight <= 1:
            raise ContractError("side weight must be a finite fraction between 0 and 1")
    if "dead_penalty" in value:
        dead_penalty_config(value["dead_penalty"])
    if "volume_utility" in value:
        volume_utility_config(value["volume_utility"])
    if "copy_discount" in value:
        copy_discount_config(value["copy_discount"])
    if value["function_dictionary_version"] != FUNCTION_DICTIONARY_VERSION:
        raise ContractError("functional dictionary version differs")
    rules = value["theme_rules"]
    if not isinstance(rules, list):
        raise ContractError("theme rules must be a list")
    seen = set()
    for rule in rules:
        if (not isinstance(rule, dict) or set(rule) - {"rule_id", "increment", "predicate", "percentage"}
                or {"rule_id", "increment", "predicate"} - set(rule)):
            raise ContractError("theme rules require distinct identities and explicit predicates")
        text(rule["rule_id"], "theme rule ID")
        if rule["rule_id"] in seen:
            raise ContractError("theme rule identities must be distinct")
        _positive(rule["increment"], "theme increment")
        if 'percentage' in rule:
            _positive(rule['percentage'], 'theme percentage')
            if abs(rule['increment'] - rule['percentage'] / 100) > 1e-12:
                raise ContractError('theme percentage must use the existing increment scale')
        predicate = rule["predicate"]
        if not isinstance(predicate, dict) or not predicate:
            raise ContractError("theme predicate must name trusted semantic fields")
        allowed = {"kind", "from_zone", "to_zone", "owner", "reason", "grave_related", "task_goal"}
        if set(predicate) - allowed:
            raise ContractError("theme predicate names an unimplemented semantic field")
        for key, expected in predicate.items():
            if key == "grave_related":
                if type(expected) is not bool:
                    raise ContractError("grave_related predicate must be boolean")
            elif not isinstance(expected, (str, list)) or not expected or (
                    isinstance(expected, str) and not expected.strip()) or (
                    isinstance(expected, list) and any(not isinstance(v, str) or not v.strip() for v in expected)):
                raise ContractError("semantic predicate requires text or a nonempty text list")
        seen.add(rule["rule_id"])
    automatic = [r for r in rules if 'task_goal' in r['predicate']]
    profile = value.get('theme_profile')
    if profile is not None:
        from .construction_theme import THEME_VERSION, PRIMARY, SECONDARY
        if (not isinstance(profile, dict) or profile.get('version') != THEME_VERSION
                or not isinstance(profile.get('task_sha256'), str)
                or profile.get('status') not in ('evaluated', 'unknown', 'not_applicable')
                or not isinstance(profile.get('goals'), list) or not isinstance(profile.get('preparations'), list)
                or not isinstance(profile.get('gaps'), list)
                or profile.get('percentages') != {PRIMARY:100, SECONDARY:50}):
            raise ContractError('automatic theme profile requires fixed task-bound goals and percentages')
    if automatic:
        from .construction_theme import automatic_rules
        if profile is None or automatic != automatic_rules(profile):
            raise ContractError('automatic goal rules must be derived from the bound task profile')
    directions = value["side_directions"]
    if (not isinstance(directions, dict) or not directions
            or set(directions) - {"going_first", "going_second"}
            or any(type(v) not in (int, float) or not isfinite(v) or v <= 0
                   for v in directions.values()) or abs(sum(directions.values()) - 1) > 1e-12):
        raise ContractError("Side directions require positive fixed weights summing to one")
    scope = value["required_scope"]
    if (not isinstance(scope, list) or any(not isinstance(v, str) for v in scope)
            or len(scope) != len(set(scope))
            or set(scope) - set(FUNCTIONAL_SCOPE)
            or not {"functions", "self", "joint", "impacts"} <= set(scope)):
        raise ContractError("functional scope must retain its required static checks")
    budget = value.get("completion_budget", 4096)
    integer(budget, "consistent fact completions", 1, 65536)
    return {**deepcopy(value), "completion_budget": budget}


def functional_pass_policy(value):
    """A reference descriptor contains no score or recursively bound result."""
    if not isinstance(value, dict):
        raise ContractError("explicit functional pass mode required")
    if value == {"mode": "none"}:
        return deepcopy(value)
    if set(value) != {"mode", "minimum_reference_ratio", "reference"} or value["mode"] != "reference_ratio":
        raise ContractError("functional pass mode must be none or reference_ratio")
    ratio = value["minimum_reference_ratio"]
    if type(ratio) not in (int, float) or not isfinite(ratio) or not 0 < ratio <= 1:
        raise ContractError("reference ratio must lie in (0, 1]")
    reference = value["reference"]
    if not isinstance(reference, dict) or set(reference) != {"reference_id", "deck_sha256", "source"}:
        raise ContractError("reference requires identity, deck binding and source; no bare score")
    for key in reference:
        text(reference[key], "reference " + key)
    if len(reference["deck_sha256"]) != 64 or any(c not in "0123456789abcdef" for c in reference["deck_sha256"]):
        raise ContractError("reference deck binding must be a canonical digest")
    return deepcopy(value)


def validate_support(expression, *, depth=0):
    """Boolean/static-fact expressions, independent of effect parsing and price."""
    if depth > 16:
        raise ContractError("support expression exceeds structural bound")
    if type(expression) is bool:
        return
    if isinstance(expression, str):
        text(expression, "support fact ID")
        return
    if not isinstance(expression, dict) or len(expression) != 1:
        raise ContractError("support must be a boolean, fact ID, all, any or not")
    operator, items = next(iter(expression.items()))
    if operator == "not":
        validate_support(items, depth=depth + 1)
    elif operator in ("all", "any") and isinstance(items, (list, tuple)) and 0 < len(items) <= 128:
        for item in items:
            validate_support(item, depth=depth + 1)
    else:
        raise ContractError("support requires an explicit nonempty Boolean group")


def support_facts(expression):
    validate_support(expression)
    return _support_facts(expression)


def _support_facts(expression):
    if type(expression) is bool:
        return set()
    if isinstance(expression, str):
        return {expression}
    operator, items = next(iter(expression.items()))
    if operator == "not":
        return _support_facts(items)
    return set().union(*(_support_facts(item) for item in items))


def support_value(expression, completion):
    """Evaluate one consistent completion; absent facts are never false by default."""
    validate_support(expression)
    return _support_value(expression, completion)


def _support_value(expression, completion):
    if type(expression) is bool:
        return expression
    if isinstance(expression, str):
        if expression not in completion or type(completion[expression]) is not bool:
            raise ContractError("support fact has no Boolean completion: " + expression)
        return completion[expression]
    operator, items = next(iter(expression.items()))
    if operator == "not":
        return not _support_value(items, completion)
    values = [_support_value(item, completion) for item in items]
    return all(values) if operator == "all" else any(values)


def support_state(expression, variables):
    """Read known support without choosing values for missing facts."""
    validate_support(expression)
    return _support_state(expression, variables)


def _support_state(expression, variables):
    if type(expression) is bool:
        return expression
    if isinstance(expression, str):
        return variables.get(expression)
    operator, items = next(iter(expression.items()))
    if operator == "not":
        value = _support_state(items, variables)
        return None if value is None else not value
    values = [_support_state(item, variables) for item in items]
    if operator == "all":
        return False if False in values else None if None in values else True
    return True if True in values else None if None in values else False


def _condition_program(expression, known):
    """Fold known facts once and make equivalent conditions shareable."""
    if type(expression) is bool:
        return expression
    if isinstance(expression, str):
        return known.get(expression, expression)
    operator, items = next(iter(expression.items()))
    if operator == 'not':
        child = _condition_program(items, known)
        return not child if type(child) is bool else ('not', child)
    identity = operator == 'all'
    children = tuple(dict.fromkeys(_condition_program(item, known) for item in items))
    if (not identity) in children:
        return not identity
    children = tuple(child for child in children if child is not identity)
    if not children:
        return identity
    return children[0] if len(children) == 1 else (operator, children)


def _condition_truth(program, completion):
    if type(program) is bool:
        return program
    if isinstance(program, str):
        return completion.get(program)
    operator, children = program
    if operator == 'not':
        value = _condition_truth(children, completion)
        return None if value is None else not value
    identity = operator == 'all'
    result = identity
    for child in children:
        value = _condition_truth(child, completion)
        if value is (not identity):
            return value
        if value is None:
            result = None
    return result


@dataclass(frozen=True)
class FunctionalUse:
    """A trusted use of physical sources; alternative proofs earn no new copies."""
    use_id: str
    effect_id: str
    function_id: str
    score_family_id: str
    source_ids: tuple[str, ...]
    valuation_mode: str
    evidence_refs: tuple[str, ...]
    self_condition: object
    joint_condition: object = True
    scope_id: str = "resident"
    theme_conditions: tuple = ()
    theme_eligible: tuple[str, ...] = ()
    required: bool = False
    requirement_origin: str | None = None
    contributes: bool = True
    theme_joint_conditions: tuple = ()
    is_interruption: bool = False
    utility_curve: str = UTILITY_CURVE_LOG2

    def __post_init__(self):
        for key in ("use_id", "effect_id", "function_id", "score_family_id", "scope_id"):
            text(getattr(self, key), key)
        object.__setattr__(self, "source_ids", _texts(self.source_ids, "functional sources"))
        object.__setattr__(self, "evidence_refs", _texts(self.evidence_refs, "functional evidence"))
        member(self.valuation_mode, "valuation mode", ("main_density", "called"))
        member(self.utility_curve, "utility curve", (UTILITY_CURVE_LOG2, UTILITY_CURVE_DECK_VOLUME))
        validate_support(self.self_condition)
        validate_support(self.joint_condition)
        if type(self.required) is not bool or (self.required and not self.requirement_origin):
            raise ContractError("required use must bind its original requirement")
        if self.requirement_origin is not None:
            text(self.requirement_origin, "requirement origin")
        if type(self.contributes) is not bool:
            raise ContractError("functional contribution flag must be Boolean")
        if type(self.is_interruption) is not bool:
            raise ContractError("functional interruption flag must be Boolean")
        if not isinstance(self.theme_conditions, tuple):
            raise ContractError("theme conditions require explicit rule/expression pairs")
        seen = set()
        for pair in self.theme_conditions:
            if not isinstance(pair, tuple) or len(pair) != 2 or pair[0] in seen:
                raise ContractError("theme condition identities must be distinct")
            text(pair[0], "theme condition ID")
            validate_support(pair[1])
            seen.add(pair[0])
        _texts(self.theme_eligible, "eligible theme rules", empty=True)
        if seen != set(self.theme_eligible):
            raise ContractError("every eligible theme rule requires its support condition")
        if not self.contributes and self.theme_eligible:
            raise ContractError("non-scoring adoption cannot declare theme benefits")
        if not isinstance(self.theme_joint_conditions, tuple):
            raise ContractError('joint theme conditions require explicit rule/expression pairs')
        joint_seen = set()
        for pair in self.theme_joint_conditions:
            if (not isinstance(pair, tuple) or len(pair) != 2 or pair[0] in joint_seen
                    or pair[0] not in seen):
                raise ContractError('joint theme conditions require distinct eligible rules')
            validate_support(pair[1])
            joint_seen.add(pair[0])
        for key in ("self_condition", "joint_condition", "theme_conditions", "theme_joint_conditions"):
            object.__setattr__(self, key, deepcopy(getattr(self, key)))


@dataclass(frozen=True)
class UseImpact:
    """A mandatory consequence withdraws specific supported proofs, never points."""
    impact_id: str
    source_use_id: str
    affected_use_ids: tuple[str, ...]
    channels: tuple[str, ...]
    reason_codes: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    condition: object = True
    scope_id: str = "resident"
    affected_source_ids: tuple[str, ...] = ()

    def __post_init__(self):
        for key in ("impact_id", "source_use_id", "scope_id"):
            text(getattr(self, key), key)
        for key in ("affected_use_ids", "channels", "reason_codes", "evidence_refs"):
            object.__setattr__(self, key, _texts(getattr(self, key), key))
        object.__setattr__(self, "affected_source_ids", _texts(self.affected_source_ids, "impact sources", empty=True))
        validate_support(self.condition)
        object.__setattr__(self, "condition", deepcopy(self.condition))

ZONE_ORDER = ("main", "extra", "side")


def _positive(value, label):
    if type(value) not in (int, float) or not isfinite(value) or value <= 0:
        raise ContractError(label + " must be a positive finite number")
    return float(value)


def _texts(value, label, *, empty=False):
    if not isinstance(value, (tuple, list)) or any(not isinstance(v, str) or not v.strip() for v in value):
        raise ContractError(label + " must be a sequence of non-empty strings")
    if not value and not empty:
        raise ContractError(label + " cannot be empty")
    if len(set(value)) != len(value):
        raise ContractError(label + " must be distinct")
    return tuple(value)


def quality_config(value):
    """Only the current functional units can configure an active evaluator."""
    return functional_quality_config(value)


def pass_policy(value):
    return functional_pass_policy(value)


def evaluate_quality(evaluation, *, policy, facts):
    """Evaluate current candidate-bound facts in the sole active score unit."""
    functional_quality_config(policy.get('quality'))
    return evaluate_functional_quality(evaluation, policy=policy, facts=facts)


def compare_quality(before, after):
    return compare_functional_quality(before, after)


def physical_sources(inventory, aliases=None, extra_card_ids=()):
    """Stable identities for actual copies, independent of graph/report order."""
    aliases = aliases or {}
    if not isinstance(aliases, dict):
        raise ContractError("physical source aliases must be a mapping")
    extra_card_ids = set(extra_card_ids)
    sources = {}
    for zone in ZONE_ORDER:
        for code, count in sorted(Counter(inventory[zone]).items()):
            for copy in range(1, count + 1):
                sources[f"{zone}:{code}:{copy}"] = dict(card_id=code,
                    name_key=aliases.get(str(code), aliases.get(code, code)), zone=zone,
                    destination="extra" if zone == "extra" or code in extra_card_ids else "main")
    return sources


SLOT_LEDGER_VERSION = "construction-slot-ledger-v1"
_SLOT_STATUSES = ("supported", "missing", "unknown")
_MONSTER_TYPE_BIT = 0x1
_EFFECT_MONSTER_TYPE_BIT = 0x20
_PENDULUM_MONSTER_TYPE_BIT = 0x1000000
_EXTRA_DECK_TYPE_BITS = 0x4802040  # Fusion | Synchro | Xyz | Link
_SELF_LOOP_OPERATION_KINDS = frozenset({
    "search", "recover", "add_hand", "search_or_recover",
    "send_grave", "special_summon", "return_hand", "return_deck",
    "banish", "place", "set", "set_card",
})
_CATEGORY_QUERY_KEYS = frozenset({
    "setcode", "race", "race_any", "attribute_any", "name_contains",
    "level", "level_between", "rank", "link_rating", "type_all",
    "atk_min", "atk_max", "def_min", "def_max", "mentions_name",
})
_SIDE_STANDALONE_POSITIVE_OPS = frozenset({
    "draw", "search", "recover", "add_hand",
    "send_grave", "banish", "return_deck", "return_hand", "send_extra",
    "swap_deck_grave", "extra_normal_summon_supply",
    "summon", "special_summon", "fusion_summon", "ritual_summon",
    "synchro_summon", "xyz_summon", "link_summon", "pendulum_summon",
    "set", "set_card", "copy_effect", "win_condition",
})


def _is_non_contributing_operation(op):
    """Self-harm own_destruction or opponent-only draw never counts as positive value."""
    if not isinstance(op, dict):
        return False
    if op.get("own_destruction") is True and op.get("owner") == "self":
        return True
    if op.get("kind") == "draw" and op.get("owner") == "opponent":
        return True
    return False


def _is_effectless_monster_type(card_type):
    """Non-Effect, non-Pendulum monsters (Normal or non-Effect Ritual/Extra) have zero card effects."""
    return (isinstance(card_type, int)
            and bool(card_type & _MONSTER_TYPE_BIT)
            and not (card_type & _EFFECT_MONSTER_TYPE_BIT)
            and not (card_type & _PENDULUM_MONSTER_TYPE_BIT))


def _predicate_mentions_card_id(predicate, code):
    if not isinstance(predicate, dict):
        return False
    if predicate.get("field") == "card_ids":
        return code in (predicate.get("value") or ())
    for op in ("all", "any"):
        if op in predicate and isinstance(predicate[op], (list, tuple)):
            if any(_predicate_mentions_card_id(child, code) for child in predicate[op]):
                return True
    return False


def _predicate_has_category_filter(predicate):
    if not isinstance(predicate, dict):
        return False
    field = predicate.get("field")
    if field is not None:
        return field not in ("card_ids", "type")
    if "not" in predicate:
        return _predicate_has_category_filter(predicate["not"])
    for op in ("all", "any"):
        if op in predicate and isinstance(predicate[op], (list, tuple)):
            if any(_predicate_has_category_filter(child) for child in predicate[op]):
                return True
    return False


def _is_explicit_self_query(query, code):
    """True when a selector explicitly targets this card by exact name or card ID."""
    if not isinstance(query, dict):
        return False
    if "exact_name" in query:
        return True
    if _predicate_mentions_card_id(query.get("predicate"), code):
        return True
    if isinstance(query.get("any"), (list, tuple)):
        return any(_is_explicit_self_query(sub, code) for sub in query["any"])
    return False


def _has_category_filter(query):
    """True when a selector filters by archetype, race, attribute, level, stats, or subtype."""
    if not isinstance(query, dict):
        return False
    if _CATEGORY_QUERY_KEYS & query.keys():
        return True
    if _predicate_has_category_filter(query.get("predicate")):
        return True
    if isinstance(query.get("any"), (list, tuple)):
        return any(_has_category_filter(sub) for sub in query["any"])
    return False


def _iter_check_requirements(checks):
    if isinstance(checks, dict):
        reqs = checks.get("requirements")
        if isinstance(reqs, (list, tuple)):
            for row in reqs:
                if isinstance(row, dict):
                    yield row
        for key, item in checks.items():
            if key != "requirements" and isinstance(item, (dict, list, tuple)):
                yield from _iter_check_requirements(item)
    elif isinstance(checks, (list, tuple)):
        for item in checks:
            yield from _iter_check_requirements(item)


def _is_self_only_category_loop(detail, code, aliases, *, distinct_names=2):
    """Detect a category search/revive/send whose ONLY match is other copies of itself.

    Explicit self-copy cards (e.g. exact-name or card_ids selectors such as
    Malicious / Thunder Dragon) and single-card synthetic fixtures are exempt.
    """
    if distinct_names <= 1 or not isinstance(detail, dict):
        return False
    op = detail.get("operation") or {}
    sem = detail.get("semantics") or {}
    kind = op.get("kind") or sem.get("kind")
    if kind not in _SELF_LOOP_OPERATION_KINDS:
        return False
    owner = op.get("owner") if op.get("owner") is not None else sem.get("owner")
    if owner not in (None, "self"):
        return False
    if op.get("random") or op.get("subject") == "this_card":
        return False
    if _operation_interruption(op) is not None:
        return False
    own_name = aliases.get(str(code), aliases.get(code, code))
    for req in _iter_check_requirements(detail.get("inventory_checks") or {}):
        if req.get("category") not in ("operations", "targets"):
            continue
        ids = req.get("matching_card_ids")
        if not isinstance(ids, (list, tuple)) or not ids:
            continue
        query = req.get("query") or {}
        if not _has_category_filter(query) or _is_explicit_self_query(query, code):
            continue
        if all(isinstance(mid, int) and aliases.get(str(mid), aliases.get(mid, mid)) == own_name for mid in ids):
            return True
    return False


def _scarce_support_cards(value, out, *, source_code=None, extra_only=(),
                          main_non_pendulum=(), reachable_extra=()):
    """Card IDs that a supported use needs because its supply is only just enough.

    A generic material query listing the whole legal pool is not evidence that
    every listed card contributes. Only a demand whose confirmed supply is at or
    below its minimum—and whose zone/origin is actually reachable by the card—
    makes the listed copies potentially necessary.
    """
    if isinstance(value, dict):
        ids = value.get("matching_card_ids")
        minimum = value.get("minimum")
        available = value.get("confirmed_available", value.get("available"))
        if (value.get("category") != "source"
                and isinstance(ids, (list, tuple)) and isinstance(minimum, int) and isinstance(available, int)
                and available <= minimum):
            raw_origins = value.get("origins")
            if isinstance(raw_origins, (list, tuple)) and raw_origins:
                eff_origins = set(raw_origins)
            elif value.get("origin") not in (None, "choice", "material"):
                eff_origins = {value["origin"]}
            else:
                eff_origins = set()
            for code in ids:
                if not isinstance(code, int):
                    continue
                if source_code is not None and code == source_code:
                    continue
                if code in extra_only and eff_origins:
                    if eff_origins <= {"hand", "deck"}:
                        continue
                    if "extra" not in eff_origins and code not in reachable_extra:
                        continue
                if code in main_non_pendulum and eff_origins == {"extra"}:
                    continue
                out.add(code)
        for item in value.values():
            if isinstance(item, (dict, list, tuple)):
                _scarce_support_cards(item, out, source_code=source_code,
                                      extra_only=extra_only,
                                      main_non_pendulum=main_non_pendulum,
                                      reachable_extra=reachable_extra)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _scarce_support_cards(item, out, source_code=source_code,
                                  extra_only=extra_only,
                                  main_non_pendulum=main_non_pendulum,
                                  reachable_extra=reachable_extra)
    return out

def slot_ledger(facts, inventory):
    """Attribute every actual copy from the same normalized use facts that price the deck.

    ``contributed``  — the card has at least one supported contributing use in some legal scope.
                       Scarce supply alone is never proof of contribution.
    ``undetermined`` — an unresolved use, unevaluated coverage or unpriced effect could
                       still change the conclusion.
    ``proven_no_contribution`` — every related use is missing/non-contributing (or the card is
                       an evaluated effectless monster with zero observed use), coverage is
                       evaluated and no supported use consumes the card.
    """
    details = facts.get("use_details") or {}
    coverage = facts.get("coverage") or {}
    coverage_details = facts.get("coverage_details") or {}
    card_types_map = facts.get("card_types") or {}
    aliases = facts.get("source_aliases") or {}
    unpriced = facts.get("unpriced_effects") or []
    use_contributes = {u.use_id: u.contributes for u in (facts.get("uses") or ()) if hasattr(u, "use_id")}

    def _card_type(zone, code):
        val = card_types_map.get(code, card_types_map.get(str(code)))
        if isinstance(val, int):
            return val
        cov = coverage_details.get(f"{zone}:{code}")
        return cov.get("card_type") if isinstance(cov, dict) and isinstance(cov.get("card_type"), int) else None

    main_set = set(inventory.get("main") or ())
    extra_set = set(inventory.get("extra") or ())
    extra_only = extra_set - main_set
    main_non_pendulum = {
        c for c in (main_set - extra_set)
        if isinstance(_card_type("main", c), int) and not (_card_type("main", c) & _PENDULUM_MONSTER_TYPE_BIT)
    }
    distinct_main_names = len({aliases.get(str(c), aliases.get(c, c)) for c in main_set})

    cards = {}
    per_card, scarce = {}, set()
    supported_details = []
    for uid, detail in details.items():
        code = detail.get("card_id")
        if not isinstance(code, int):
            continue
        status = (detail.get("relation") or {}).get("status")
        row = per_card.setdefault(code, {"supported": 0, "missing": 0, "unknown": 0,
                                         "non_contributing": 0, "self_loop": 0, "refs": set()})
        contributes = use_contributes.get(uid, detail.get("contributes", True))
        if contributes and _is_non_contributing_operation(detail.get("operation")):
            contributes = False
        if not contributes:
            if status == "unknown" and detail.get("operation") is None:
                row["unknown"] += 1
            else:
                row["non_contributing"] += 1
            continue
        self_loop = (
            status == "supported"
            and (detail.get("self_loop_only") is True
                 or _is_self_only_category_loop(detail, code, aliases, distinct_names=distinct_main_names))
        )
        if self_loop:
            row["self_loop"] += 1
            continue
        if status in _SLOT_STATUSES:
            row[status] += 1
        if status == "supported":
            supported_details.append((code, detail))

    present_route_cards = {
        r["card_id"] for r in (facts.get("summon_routes") or ())
        if isinstance(r, dict) and r.get("status") == "present" and isinstance(r.get("card_id"), int)
    }
    has_route_info = "summon_routes" in facts or "static_rules" in facts
    if has_route_info:
        reachable_extra = set(present_route_cards)
        for c in extra_only:
            if per_card.get(c, {}).get("supported", 0) > 0:
                reachable_extra.add(c)
        for _, detail in supported_details:
            op = detail.get("operation") or {}
            if "extra" in (op.get("from_zones") or ()):
                for sid in (detail.get("summoned_card_ids") or ()):
                    if isinstance(sid, int) and sid in extra_only:
                        reachable_extra.add(sid)
                for req in _iter_check_requirements(detail.get("inventory_checks") or {}):
                    for mid in (req.get("matching_card_ids") or ()):
                        if isinstance(mid, int) and mid in extra_only:
                            reachable_extra.add(mid)
    else:
        reachable_extra = {
            c for c in extra_only
            if not (per_card.get(c, {}).get("missing", 0) > 0 and per_card.get(c, {}).get("supported", 0) == 0)
        }

    for src_code, detail in supported_details:
        _scarce_support_cards(detail.get("inventory_checks") or {}, scarce,
                              source_code=src_code, extra_only=extra_only,
                              main_non_pendulum=main_non_pendulum,
                              reachable_extra=reachable_extra)

    unpriced_cards = {row.get("source_id") if isinstance(row.get("source_id"), int) else None
                      for row in unpriced if isinstance(row, dict)}
    for row in unpriced:
        if isinstance(row, dict) and isinstance(row.get("card_id"), int):
            unpriced_cards.add(row["card_id"])
    for zone in ZONE_ORDER:
        for code, copies in sorted(Counter(inventory.get(zone) or ()).items()):
            counts = per_card.get(code, {"supported": 0, "missing": 0, "unknown": 0,
                                         "non_contributing": 0, "self_loop": 0, "refs": set()})
            coverage_state = coverage.get(f"{zone}:{code}", "deferred")
            # Only a scarce support demand makes a listed copy potentially
            # necessary; abundant supply leaves it a normal dead-slot candidate.
            referenced = code in scarce
            if counts["supported"]:
                status, reasons = "contributed", ["supported_use"]
            elif counts["unknown"] or coverage_state != "evaluated" or code in unpriced_cards or referenced:
                status, reasons = "undetermined", []
                if counts["unknown"]:
                    reasons.append("unresolved_use")
                if coverage_state != "evaluated":
                    reasons.append("coverage_" + str(coverage_state))
                if code in unpriced_cards:
                    reasons.append("unpriced_effect")
                if referenced:
                    reasons.append("scarce_support_supply")
            elif counts["missing"] or counts["non_contributing"] or counts["self_loop"]:
                status, reasons = "proven_no_contribution", []
                if counts["missing"]:
                    reasons.append("all_uses_missing")
                if counts["non_contributing"]:
                    reasons.append("non_contributing_uses_only")
                if counts["self_loop"]:
                    reasons.append("self_loop_only")
            elif _is_effectless_monster_type(_card_type(zone, code)):
                status, reasons = "proven_no_contribution", ["no_effect_normal_monster"]
            else:
                status, reasons = "undetermined", ["no_observed_use"]
            cards[f"{zone}:{code}"] = dict(zone=zone, card_id=code,
                name_key=aliases.get(str(code), aliases.get(code, code)), copies=copies,
                status=status, reasons=reasons,
                uses={"supported": counts["supported"], "missing": counts["missing"],
                      "unknown": counts["unknown"]})
    zones = {}
    for zone in ZONE_ORDER:
        zones[zone] = {"copies": sum(row["copies"] for row in cards.values() if row["zone"] == zone),
                       "contributed": 0, "proven_no_contribution": 0, "undetermined": 0}
    for row in cards.values():
        zones[row["zone"]][row["status"]] += row["copies"]
    return {"version": SLOT_LEDGER_VERSION, "cards": cards, "zones": zones,
            "main_no_contribution": zones["main"]["proven_no_contribution"],
            "main_undetermined": zones["main"]["undetermined"],
            "main_contribution_interval": [zones["main"]["proven_no_contribution"],
                zones["main"]["proven_no_contribution"] + zones["main"]["undetermined"]]}


DEAD_PENALTY_SLOT = "slot_lambda"
DEAD_PENALTY_FLAT = "flat_300"
DEAD_PENALTY_PROGRESSIVE = "progressive"
DEAD_PENALTY_STAGED = "staged"
DEAD_PENALTY_THEN_FLAT = "progressive_then_flat"
DEAD_PENALTY_TWO_BAND = "two_band"


def dead_penalty_config(value):
    if value is None:
        return None
    if not isinstance(value, dict) or value.get("mode") not in (
            DEAD_PENALTY_SLOT, DEAD_PENALTY_FLAT, DEAD_PENALTY_PROGRESSIVE, DEAD_PENALTY_STAGED,
            DEAD_PENALTY_THEN_FLAT, DEAD_PENALTY_TWO_BAND):
        raise ContractError("dead-slot penalty mode differs")
    if value["mode"] == DEAD_PENALTY_SLOT:
        if set(value) != {"mode", "main", "extra"}:
            raise ContractError("slot penalty requires explicit main and extra weights")
        for key in ("main", "extra"):
            weight = value[key]
            if type(weight) not in (int, float) or not isfinite(weight) or weight < 0:
                raise ContractError("slot penalty weights must be finite nonnegative numbers")
    elif value["mode"] == DEAD_PENALTY_FLAT:
        if set(value) != {"mode", "per_copy"}:
            raise ContractError("flat dead penalty requires one per-copy weight")
        if (type(value["per_copy"]) not in (int, float) or not isfinite(value["per_copy"])
                or value["per_copy"] < 0):
            raise ContractError("flat dead penalty weight must be finite and nonnegative")
    elif value["mode"] == DEAD_PENALTY_PROGRESSIVE:
        if set(value) != {"mode", "start", "step", "cap"}:
            raise ContractError("progressive penalty requires start, step and cap")
        for key in ("start", "step", "cap"):
            weight = value[key]
            if type(weight) not in (int, float) or not isfinite(weight) or weight < 0:
                raise ContractError("progressive penalty weights must be finite nonnegative numbers")
        if value["cap"] < value["start"]:
            raise ContractError("progressive penalty cap must not be below its start")
    elif value["mode"] == DEAD_PENALTY_TWO_BAND:
        if set(value) != {"mode", "start", "step", "threshold", "high"}:
            raise ContractError("two-band penalty requires start, step, threshold and high")
        for key in ("start", "step", "high"):
            weight = value[key]
            if type(weight) not in (int, float) or not isfinite(weight) or weight < 0:
                raise ContractError("two-band penalty weights must be finite nonnegative numbers")
        if type(value["threshold"]) is not int or value["threshold"] < 1:
            raise ContractError("two-band threshold must be a positive integer")
    elif value["mode"] == DEAD_PENALTY_THEN_FLAT:
        if set(value) != {"mode", "start", "step", "max", "threshold"}:
            raise ContractError("graduated penalty requires start, step, max and threshold")
        for key in ("start", "step", "max"):
            weight = value[key]
            if type(weight) not in (int, float) or not isfinite(weight) or weight < 0:
                raise ContractError("graduated penalty weights must be finite nonnegative numbers")
        if type(value["threshold"]) is not int or value["threshold"] < 1:
            raise ContractError("graduated penalty threshold must be a positive integer")
        if value["max"] < value["start"]:
            raise ContractError("graduated penalty max must not be below its start")
    else:
        stages = value.get("stages")
        if set(value) != {"mode", "stages"} or not isinstance(stages, list) or not stages:
            raise ContractError("staged penalty requires a nonempty stages list")
        previous = 0
        for stage in stages:
            if (not isinstance(stage, dict) or set(stage) != {"up_to", "penalty"}
                    or type(stage["up_to"]) is not int or stage["up_to"] <= previous
                    or type(stage["penalty"]) not in (int, float) or not isfinite(stage["penalty"])
                    or stage["penalty"] < 0):
                raise ContractError("invalid staged penalty row")
            previous = stage["up_to"]
    return deepcopy(value)


def dead_penalty_value(config, ledger):
    """Penalty for fully no-contribution physical copies, by host-selected mode."""
    config = dead_penalty_config(config)
    if config is None:
        return 0.0
    zones = ledger.get("zones") or {}
    main_dead = int((zones.get("main") or {}).get("proven_no_contribution") or 0)
    extra_dead = int((zones.get("extra") or {}).get("proven_no_contribution") or 0)
    dead = main_dead + extra_dead
    if dead <= 0:
        return 0.0
    if config["mode"] == DEAD_PENALTY_SLOT:
        return main_dead * float(config["main"]) + extra_dead * float(config["extra"])
    if config["mode"] == DEAD_PENALTY_PROGRESSIVE:
        total, per_copy = 0.0, float(config["start"])
        for _ in range(dead):
            total += min(float(config["cap"]), per_copy)
            per_copy += float(config["step"])
        return total
    if config["mode"] == DEAD_PENALTY_TWO_BAND:
        if dead > int(config["threshold"]):
            return float(config["high"])
        total, per_copy = 0.0, float(config["start"])
        for _ in range(dead):
            total += per_copy
            per_copy += float(config["step"])
        return total
    if config["mode"] == DEAD_PENALTY_THEN_FLAT:
        total, per_copy = 0.0, float(config["start"])
        for _ in range(min(dead, int(config["threshold"]))):
            total += per_copy
            per_copy += float(config["step"])
        if dead > int(config["threshold"]):
            total += (dead - int(config["threshold"])) * float(config["max"])
        return total
    if config["mode"] == DEAD_PENALTY_STAGED:
        for stage in config["stages"]:
            if dead <= stage["up_to"]:
                return float(stage["penalty"])
        return float(config["stages"][-1]["penalty"])
    return dead * float(config["per_copy"])


def credit_route_materials(ledger, routes, *, summonable_extra=None):
    """Credit cards that serve as materials for a live present summon route.

    An Extra Deck card (``zone == "extra"``) cannot enter the field unless it
    has a present summon route of its own (or a supported special-summon effect
    targeting it from the Extra Deck). However, having a summon route alone
    never grants dead-slot immunity to a ``proven_no_contribution`` terminal:
    an Extra card is only credited via ``material_route`` if it is reachable
    and serves as an Extra-only stepping-stone material for another live route
    (not a route targeting a ``proven_no_contribution`` card, and not a generic
    Main+Extra union list).
    """
    if not routes or not isinstance(ledger, dict):
        return ledger
    cards = ledger.get("cards")
    zones = ledger.get("zones")
    if not isinstance(cards, dict) or not isinstance(zones, dict):
        return ledger
    dead_extra_targets = {
        entry.get("card_id")
        for key, entry in cards.items()
        if key.startswith("extra:")
        and isinstance(entry, dict)
        and entry.get("status") == "proven_no_contribution"
    }
    main_ids = {
        entry.get("card_id")
        for key, entry in cards.items()
        if key.startswith("main:") and isinstance(entry, dict) and entry.get("card_id") is not None
    }
    present_targets, live_main_materials, live_extra_stepping_materials = set(), set(), set()
    for route in routes:
        if not isinstance(route, dict) or route.get("status") != "present":
            continue
        target = route.get("card_id")
        if target:
            present_targets.add(target)
        if target in dead_extra_targets:
            continue
        mats = tuple(route.get("materials") or ())
        live_main_materials.update(mats)
        if mats and not (set(mats) & main_ids):
            live_extra_stepping_materials.update(m for m in mats if m != target)
    extra_allowed = present_targets | set(summonable_extra or ())
    if not (live_main_materials or (extra_allowed & live_extra_stepping_materials)):
        return ledger
    for key, entry in cards.items():
        if not isinstance(entry, dict) or entry.get("status") != "proven_no_contribution":
            continue
        zone = key.split(":", 1)[0]
        cid = entry.get("card_id")
        if zone == "extra":
            if cid not in extra_allowed or cid not in live_extra_stepping_materials:
                continue
        elif cid not in live_main_materials:
            continue
        copies = int(entry.get("copies") or 1)
        entry["status"] = "contributed"
        entry["reasons"] = ["material_route"]
        counts = zones.get(zone)
        if isinstance(counts, dict):
            counts["proven_no_contribution"] = max(0, int(counts.get("proven_no_contribution") or 0) - copies)
            counts["contributed"] = int(counts.get("contributed") or 0) + copies
    main_counts = zones.get("main")
    if isinstance(main_counts, dict) and (
        "main_no_contribution" in ledger or "main_undetermined" in ledger or "main_contribution_interval" in ledger
    ):
        main_dead = int(main_counts.get("proven_no_contribution") or 0)
        main_undetermined = int(
            ledger.get("main_undetermined")
            if ledger.get("main_undetermined") is not None
            else (main_counts.get("undetermined") or 0)
        )
        ledger["main_no_contribution"] = main_dead
        ledger["main_contribution_interval"] = [main_dead, main_dead + main_undetermined]
    return ledger


def side_scoring_config(value):
    """Validate the optional Side component; it is never inferred."""
    if value is None:
        return None
    required = {"version", "base_score", "all_effects_bonus", "interruption_bonus", "dead_penalty"}
    if not isinstance(value, dict) or set(value) != required:
        raise ContractError("side scoring configuration fields differ")
    if value["version"] != SIDE_SCORING_VERSION:
        raise ContractError("side scoring version differs")
    for key in ("base_score", "all_effects_bonus", "interruption_bonus", "dead_penalty"):
        weight = value[key]
        if type(weight) not in (int, float) or not isfinite(weight) or weight < 0:
            raise ContractError("side scoring weights must be finite nonnegative numbers")
    if value["base_score"] <= 0:
        raise ContractError("side scoring base score must be positive")
    return deepcopy(value)


def side_scoring_defaults():
    return dict(version=SIDE_SCORING_VERSION, base_score=SIDE_BASE_SCORE,
                all_effects_bonus=SIDE_ALL_EFFECTS_BONUS,
                interruption_bonus=SIDE_INTERRUPTION_BONUS, dead_penalty=SIDE_DEAD_PENALTY)


def _operation_interruption(operation):
    return interruption_class(operation.get("kind"), operation.get("owner"))


def side_card_scores(side_codes, *, records, specs, inventory, rows, config, coverage=None,
                     summonable_extra=None):
    """Score each Side copy by the user's two Side rules.

    Base score applies when at least one of the card's positive effects can work
    with the existing Main/Extra/Side supply, or when it provides interruption.
    Extra Deck monsters in Side must satisfy their summon materials (and native
    summonability when provided) from Resident Main+Extra. Non-contributing
    effects (self-harm own_destruction or opponent-only draw) and pure no-op
    utility placeholders never qualify a Side copy. Unread, unknown, or
    pending-DB Side cards fail closed to base score, never as a penalty.
    """
    from .card_identity import rule_name_id
    from .construction_inventory import matches, query_supported
    config = side_scoring_config(config)
    base = float(config["base_score"])
    resident = Counter(inventory.get("main", ())) + Counter(inventory.get("extra", ()))
    side_support = Counter(
        c for c in inventory.get("side", ())
        if c not in rows
        or not (rows[c].get("type", 0) & _EXTRA_DECK_TYPE_BITS)
        or (summonable_extra is not None and c in summonable_extra)
    )
    support = resident + side_support
    resident_monster_copies = [
        (code, i) for code, count in sorted(resident.items()) for i in range(count)
        if code in rows and (rows[code].get("type", 0) & _MONSTER_TYPE_BIT)
    ]

    def _name_key(code):
        return rule_name_id(rows, code) if code in rows else code

    def materials_met(materials):
        if not materials:
            return True
        slots = []
        for need in materials:
            query = need.get("query")
            if not query or not query_supported(query):
                return False
            group = [pair for pair in resident_monster_copies if matches(rows[pair[0]], query)]
            minimum = max(1, int(need.get("minimum") or 1))
            if len(group) < minimum:
                return False
            slots.extend([group] * minimum)
        owners = {}
        def assign(slot, seen):
            for copy in slots[slot]:
                if copy in seen:
                    continue
                seen.add(copy)
                if copy not in owners or assign(owners[copy], seen):
                    owners[copy] = slot
                    return True
            return False
        return all(assign(i, set()) for i in range(len(slots)))

    def extra_summonable(code, entries):
        if not (rows[code].get("type", 0) & _EXTRA_DECK_TYPE_BITS):
            return True
        materials = entries[1] if len(entries) > 1 else ()
        if materials and not materials_met(materials):
            return False
        if summonable_extra is not None and code not in summonable_extra:
            return False
        return True

    def requirements_met(requirements, owner_code):
        owner_name = _name_key(owner_code)
        for need in requirements or ():
            query = need.get("query")
            if not query or not query_supported(query):
                return False
            if need.get("category") == "source":
                if owner_code not in rows or not matches(rows[owner_code], query):
                    return False
                continue
            explicit_self = _is_explicit_self_query(query, owner_code)
            origin = need.get("origin")
            minimum = max(1, int(need.get("minimum") or 1))
            matched_copies = 0
            for code, cnt in support.items():
                if code == owner_code:
                    continue
                if not explicit_self and _name_key(code) == owner_name:
                    continue
                if code not in rows:
                    continue
                ctype = rows[code].get("type", 0)
                if origin in ("hand", "deck") and (ctype & _EXTRA_DECK_TYPE_BITS):
                    continue
                if origin == "extra" and not (ctype & (_EXTRA_DECK_TYPE_BITS | _PENDULUM_MONSTER_TYPE_BIT)):
                    continue
                if matches(rows[code], query):
                    matched_copies += cnt
                    if matched_copies >= minimum:
                        break
            if matched_copies < minimum:
                return False
        return True

    def effect_applicable(entry, owner_code):
        ops = (entry.get("record") or {}).get("operations") or ()
        pos_ops = [op for op in ops if not _is_non_contributing_operation(op)]
        if not pos_ops:
            return False
        if all(op.get("kind") == "linkage" for op in pos_ops):
            return False
        reqs = entry.get("requirements") or ()
        non_source_reqs = [r for r in reqs if r.get("category") != "source"]
        if not non_source_reqs:
            if not any(_operation_interruption(op) is not None
                       or op.get("kind") in _SIDE_STANDALONE_POSITIVE_OPS
                       for op in pos_ops):
                return False
        return requirements_met(reqs, owner_code)

    def interruption_class(operations):
        classes = [_operation_interruption(operation) for operation in operations
                   if not _is_non_contributing_operation(operation)]
        if "hard" in classes:
            return "hard"
        return "soft" if "soft" in classes else None

    def self_negative(record):
        return (any(cost.get("resource") == "lp" for cost in (record.get("costs") or ()))
                or any(operation.get("own_destruction") is True for operation in record.get("operations", ()))
                or any(restriction.get("owner") == "self" for restriction in (record.get("restrictions") or ())))

    cards, total = [], 0.0
    counts = dict(qualified=0, interruption=0, all_effects=0, penalized=0, undetermined=0)
    for code in side_codes:
        entries = specs.get(code)
        cov_state = coverage.get(f"side:{code}") if isinstance(coverage, dict) else None
        if entries is None or code not in rows:
            # Fail closed: unread, missing rule source, or absent from period DB (pending_period_db).
            item = dict(card_id=code, status="undetermined", effects=0, applicable_effects=0,
                        all_effects_applicable=False, interruption=False, self_negative=False,
                        qualifies=False, score=base)
            if code not in rows:
                item["reason"] = "pending_period_db"
            cards.append(item)
            counts["undetermined"] += 1
            total += base
            continue
        effects = [entry for entry in (entries[0] or ())
                   if (entry.get("record") or {}).get("operations")]
        can_summon_extra = extra_summonable(code, entries)
        applicable = ([entry for entry in effects if effect_applicable(entry, code)]
                      if can_summon_extra else [])
        any_applicable = bool(applicable)
        cov_known = cov_state in (None, "evaluated")
        all_applicable = bool(effects) and len(applicable) == len(effects) and cov_known
        card_records = [entry.get("record") or {} for entry in effects]
        applicable_records = [entry.get("record") or {} for entry in applicable]
        operations = [operation for record in applicable_records for operation in record.get("operations", ())]
        interruption_kind = interruption_class(operations) if can_summon_extra else None
        has_interruption = interruption_kind is not None
        negative = any(self_negative(record) for record in card_records)
        qualifies = any_applicable or has_interruption
        if not qualifies and not cov_known:
            # Card has unresolved/unknown static registrations or deferred coverage: fail closed.
            cards.append(dict(card_id=code, status="undetermined",
                              interruption_kind=interruption_kind,
                              effects=len(effects), applicable_effects=len(applicable),
                              all_effects_applicable=False, interruption=has_interruption,
                              self_negative=negative, qualifies=False, score=base,
                              reason="coverage_" + str(cov_state)))
            counts["undetermined"] += 1
            total += base
            continue
        if qualifies:
            score = base
            counts["qualified"] += 1
        else:
            score = -base * float(config["dead_penalty"])
            counts["penalized"] += 1
        if any_applicable and all_applicable:
            score += base * float(config["all_effects_bonus"])
            counts["all_effects"] += 1
        if has_interruption:
            counts["interruption"] += 1
            if not negative:
                score += base * float(config["interruption_bonus"])
        cards.append(dict(card_id=code, status="qualified" if qualifies else "penalized",
                          interruption_kind=interruption_kind,
                          effects=len(effects), applicable_effects=len(applicable),
                          all_effects_applicable=all_applicable, interruption=has_interruption,
                          self_negative=negative, qualifies=qualifies, score=round(score, 6)))
        total += score
    return dict(version=SIDE_SCORING_VERSION, base=base, total=round(total, 6),
                counts=counts, cards=cards)

def _copy_increments(count, factor, destination, copy_discount=None):
    """Per-copy marginal increments sharing legacy 1.0/0.9(M)/0.8(E) or stepped copy_discount."""
    if count <= 0:
        return []
    if copy_discount is None:
        return [factor] + [factor * (0.8 if destination == "extra" else 0.9)] * (count - 1)
    weights = copy_discount["extra" if destination == "extra" else "main"]
    last = len(weights) - 1
    return [factor * float(weights[i if i < last else last]) for i in range(count)]


def _interruption_B(count, destination, main_size, capacity=None, *, copy_discount=None):
    """Compute h(x)=log2(1+x) on same-name interruption investment matching Main/Extra curves."""
    from math import fsum, log2

    if count <= 0:
        return 0.0
    factor = 40 / main_size if destination == "main" else 1.0
    increments = _copy_increments(count, factor, destination, copy_discount)
    limit = capacity.get(destination, len(increments)) if capacity is not None else len(increments)
    return log2(1.0 + fsum(sorted(increments, reverse=True)[:limit]))


def _price_family(bins, capacity, main_size, rules, *, curve=UTILITY_CURVE_LOG2, volume_config=None, copy_discount=None):
    from math import fsum

    candidates, channels = {}, {}
    for (channel, _, destination, mode), count in bins:
        factor = 40 / main_size if mode == 'main_density' else 1.
        increments = _copy_increments(count, factor, destination, copy_discount)
        candidates.setdefault((channel, destination), []).extend(increments)
    for (channel, destination), increments in sorted(candidates.items()):
        limit = capacity.get(destination, len(increments)) if capacity is not None else len(increments)
        channels[channel] = channels.get(channel, 0.) + fsum(sorted(increments, reverse=True)[:limit])
    value = fsum((1 if channel == 'base' else rules[channel])
                 * family_channel_utility(amount, curve, volume_config)
                 for channel, amount in sorted(channels.items()))
    return channels, value


def _side_overrides(uses, scenario):
    return {(use.effect_id, use.score_family_id, source) for use in uses
            if use.scope_id == scenario and scenario != 'resident' for source in use.source_ids}


def _functional_inputs(uses, sources, config, completion, stage, scenario, impacts, *, family_prices=None,
                       optimistic=None, overrides=None):
    """Merge surviving proofs before discounting each physical source once."""
    from math import fsum
    if scenario in config.get('_kept_scopes', ()):
        scenario = 'resident'
        overrides = set()
    active, modes, family_curves = {}, {}, {}
    rules = {r["rule_id"]: r["increment"] for r in config["theme_rules"]}
    automatic = {r['rule_id'] for r in config['theme_rules'] if 'task_goal' in r['predicate']}
    if overrides is None:
        overrides = _side_overrides(uses, scenario)

    def supports(expression, allow_unknown=optimistic):
        if allow_unknown is None:
            return support_value(expression, completion)
        value = _support_state(expression, completion)
        return value is True or (value is None and allow_unknown)

    def eligible_sources(use):
        return tuple(source for source in use.source_ids
            if not (scenario == 'resident' and sources[source]['zone'] == 'side')
            and not (use.scope_id == 'resident' and (use.effect_id, use.score_family_id, source) in overrides))

    scoped = [use for use in uses if use.scope_id in ('resident', scenario)]
    if scenario in config.get('_exchanged_scopes', ()):
        scoped = [use for use in scoped if use.scope_id == scenario]
    allowed = {use.use_id: eligible_sources(use) for use in scoped}
    for use in scoped:
        if not use.contributes:
            continue
        if family_curves.get(use.score_family_id) != UTILITY_CURVE_DECK_VOLUME:
            family_curves[use.score_family_id] = use.utility_curve
        if stage >= 1 and not supports(use.self_condition):
            continue
        if stage >= 2 and not supports(use.joint_condition):
            continue
        for channel in ("base", *use.theme_eligible):
            if channel != "base" and stage >= 1 and not supports(dict(use.theme_conditions)[channel]):
                continue
            if channel != 'base' and stage >= 2 and not supports(dict(use.theme_joint_conditions).get(channel, True)):
                continue
            for source in allowed[use.use_id]:
                key = use.score_family_id, channel, source
                mode_key = use.score_family_id, source
                if mode_key in modes and modes[mode_key] != use.valuation_mode:
                    raise ContractError("one source/function has conflicting valuation modes")
                modes[mode_key] = use.valuation_mode
                active.setdefault(key, set()).add(use.use_id)
    admitted = set().union(*active.values()) if active else set()
    forced_sources = {i.source_use_id for i in impacts if 'own_destruction' in i.reason_codes}
    admitted.update(u.use_id for u in scoped if u.use_id in forced_sources and allowed[u.use_id]
                    and supports(u.self_condition) and supports(u.joint_condition))
    required = [u for u in scoped if u.required and allowed[u.use_id]
        and (stage < 1 or supports(u.self_condition)) and (stage < 2 or supports(u.joint_condition))]
    admitted.update(u.use_id for u in required)
    adoptions = {u.use_id: set(allowed[u.use_id]) for u in required if not u.contributes}
    if stage == 3:
        # A lower bound withdraws every possibly harmed proof. An upper
        # bound withdraws only proofs whose harm is already certain.
        harm_sources = admitted if optimistic is None else {u.use_id for u in scoped
            if (u.contributes or u.required or u.use_id in forced_sources) and allowed[u.use_id]
            and supports(u.self_condition, not optimistic) and supports(u.joint_condition, not optimistic)}
        applicable_impacts = [i for i in impacts if i.scope_id in ('resident', scenario)
            and i.source_use_id in harm_sources
            and supports(i.condition, None if optimistic is None else not optimistic)]
        for impact in applicable_impacts:
            affected = set(impact.affected_use_ids)
            if "base" in impact.channels:
                for uid, retained in adoptions.items():
                    if uid in affected:
                        retained.difference_update(impact.affected_source_ids or set(retained))
            for key, proofs in active.items():
                if key[1] in impact.channels and (not impact.affected_source_ids or key[2] in impact.affected_source_ids):
                    proofs.difference_update(affected)
        # Preparations require a usable counterpart, even when a random transfer
        # has not proved that this specific receiving effect actually activated.
        from .construction_theme import SECONDARY
        for key, proofs in active.items():
            if key[1] != SECONDARY or SECONDARY not in automatic:
                continue
            for uid in tuple(proofs):
                witnesses = config.get('_theme_witnesses', {}).get(uid, ())
                retained = False
                for witness in witnesses:
                    if not supports(witness['joint_condition']):
                        continue
                    remaining = set(witness['receiver_source_ids'])
                    for impact in applicable_impacts:
                        if 'base' in impact.channels and witness['receiver_use_id'] in impact.affected_use_ids:
                            remaining.difference_update(impact.affected_source_ids or remaining)
                    if remaining:
                        retained = True
                        break
                if not retained:
                    proofs.discard(uid)
    bins = {}
    for (family, channel, source), proofs in active.items():
        if not proofs:
            continue
        item = sources[source]
        mode = modes[family, source]
        if mode == "main_density" and item["destination"] != "main":
            raise ContractError("Main density cannot price an Extra source")
        key = family, channel, str(item["name_key"]), item["destination"], mode
        bins[key] = bins.get(key, 0) + 1
    family_bins = {}
    for (family, *key), count in sorted(bins.items()):
        family_bins.setdefault(family, []).append((tuple(key), count))
    channels, values = {}, {}
    capacity = config['_capacity'] if scenario != 'resident' else None
    main_size = config['_main_size']
    volume_cfg = config.get("volume_utility")
    volume_key = tuple(sorted(volume_cfg.items())) if volume_cfg is not None else None
    copy_discount_cfg = config.get("copy_discount")
    copy_discount_key = (
        (copy_discount_cfg["version"], tuple(copy_discount_cfg["main"]), tuple(copy_discount_cfg["extra"]))
        if copy_discount_cfg is not None
        else None
    )
    pricing = (
        main_size,
        tuple(sorted(capacity.items())) if capacity is not None else None,
        tuple(sorted(rules.items())),
        volume_key,
        copy_discount_key,
    )
    for family, entries in family_bins.items():
        curve = family_curves.get(family, UTILITY_CURVE_LOG2)
        if family_prices is None:
            channels[family], values[family] = _price_family(
                entries, capacity, main_size, rules, curve=curve, volume_config=volume_cfg,
                copy_discount=copy_discount_cfg)
        else:
            inputs, values[family] = _remember(family_prices, (pricing, curve, tuple(entries)),
                lambda c=curve, ent=entries: _price_family(
                    ent, capacity, main_size, rules, curve=c, volume_config=volume_cfg,
                    copy_discount=copy_discount_cfg), limit=128)
            channels[family] = dict(inputs)
    interruption_groups, interruption_details = {}, {}
    bonus_cfg = config.get("interruption_bonus")
    if bonus_cfg is not None:
        w_has = float(bonus_cfg["has_interruption_weight"])
        w_sup = float(bonus_cfg["supported_interruption_weight"])
        grouped_int = {}
        for use in scoped:
            if not (use.contributes and use.is_interruption):
                continue
            for source in allowed[use.use_id]:
                item = sources[source]
                gkey = (str(item["name_key"]), item["destination"])
                entry = grouped_int.setdefault(
                    gkey,
                    dict(tier1=set(), tier2=set(), uses_by_source={}, all_uses=set()),
                )
                entry["tier1"].add(source)
                entry["all_uses"].add(use.use_id)
                entry["uses_by_source"].setdefault(source, []).append(use.use_id)
                if use.use_id in active.get((use.score_family_id, "base", source), ()):
                    entry["tier2"].add(source)
        for (name_key, dest), entry in sorted(grouped_int.items()):
            gid = f"__interruption__:{name_key}:{dest}"
            n_cnt = len(entry["tier1"])
            m_cnt = len(entry["tier2"])
            t1 = w_has * _interruption_B(n_cnt, dest, main_size, capacity, copy_discount=copy_discount_cfg)
            t2 = w_sup * _interruption_B(m_cnt, dest, main_size, capacity, copy_discount=copy_discount_cfg)
            total_a = t1 + t2
            interruption_groups[gid] = total_a
            interruption_details[gid] = dict(
                name_key=name_key, destination=dest,
                has_count=n_cnt, supported_count=m_cnt,
                has_sources=sorted(entry["tier1"]),
                supported_sources=sorted(entry["tier2"]),
                uses_by_source={s: sorted(set(uids)) for s, uids in entry["uses_by_source"].items()},
                tier1_value=t1, tier2_value=t2, total=total_a,
                use_ids=sorted(entry["all_uses"]),
            )
    surviving = set().union(*active.values()) if active else set()
    surviving.update(uid for uid, retained in adoptions.items() if retained)
    return dict(value=fsum(values.values()) + fsum(interruption_groups.values()),
                functions=values, inputs=channels, family_curves=family_curves,
                interruption_groups=interruption_groups, interruption_details=interruption_details,
                benefits=[dict(benefit_id=digest((f, s)), family=f, channel=c, source_id=s,
                               use_ids=sorted(proofs)) for (f, c, s), proofs in sorted(active.items()) if proofs],
                surviving_uses=sorted(surviving), admitted_uses=sorted(admitted))


def _score_programs(uses, impacts, witnesses, known, stage, scenario):
    expressions = []
    if stage >= 1:
        for use in uses:
            if use.scope_id not in ('resident', scenario) or not (use.contributes or use.required):
                continue
            expressions.extend((use.self_condition, *(condition for _, condition in use.theme_conditions)))
            if stage >= 2:
                expressions.extend((use.joint_condition, *(condition for _, condition in use.theme_joint_conditions)))
            if stage == 3:
                expressions.extend(row['joint_condition'] for row in witnesses.get(use.use_id, ()))
    if stage == 3:
        expressions.extend(impact.condition for impact in impacts if impact.scope_id in ('resident', scenario))
    programs = dict.fromkeys(_condition_program(expression, known) for expression in expressions)
    return tuple(program for program in programs if type(program) is not bool)


def _remember(cache, key, compute, *, limit=8):
    if key not in cache:
        if len(cache) == limit:
            del cache[next(iter(cache))]
        cache[key] = compute()
    return cache[key]


def _extend_bound(bounds, value):
    if bounds is None:
        return [value, value]
    bounds[0] = min(bounds[0], value)
    bounds[1] = max(bounds[1], value)
    return bounds


def _record_loss_use_diagnostics(row, uid, source_id, channel, stage, direction, use, facts, outcome, impacts, before_admitted):
    row["use_ids"][uid] = None
    row["evidence_refs"].update(dict.fromkeys(use.evidence_refs))
    expressions = ([use.self_condition] + ([dict(use.theme_conditions)[channel]] if channel != "base" else [])
                   if stage == 1 else [use.joint_condition,
                       dict(use.theme_joint_conditions).get(channel, True)] if stage == 2 else [])
    details = facts.get("use_details", {}).get(uid, {})
    specific_repair = False
    if stage == 1:
        for check in details.get("inventory_checks", {}).values():
            if check and check.get("status") == "missing":
                row["reason_codes"]["complete_inventory_requirement"] = None
                for requirement in check.get("requirements", ()):
                    if requirement.get("shortfall") or check.get("shortfall"):
                        repair = {k: requirement[k] for k in ("query", "minimum", "origin", "category") if k in requirement}
                        row["repair_conditions"][digest(repair)] = repair
                        reason = requirement.get("category", "inventory") + ":" + requirement.get("source", "required resource")
                        row["reason_codes"][reason] = None
                        specific_repair = True
        row["reason_codes"].update(dict.fromkeys(details.get("self_reason_codes", ())))
    if stage == 2:
        for group in details.get("joint_groups", ()):
            row["reason_codes"].update(dict.fromkeys(group.get("gaps", ())))
            row["reason_codes"].update(dict.fromkeys(
                "resource:" + c["pool"] for c in group.get("conflicts", ()) if "pool" in c))
    for expression in expressions:
        # A blocked use may retain diagnostic-only theme
        # unknowns omitted from this score completion.
        # Record proved failures without inventing values.
        if support_state(expression, outcome["completion"]) is not False or expression is False and specific_repair:
            continue
        repair_id = digest(expression) if type(expression) is not bool else digest((uid, stage, channel))
        row["repair_conditions"][repair_id] = dict(use_id=uid, expression=expression)
        for fact_id in support_facts(expression):
            detail = facts.get("fact_details", {}).get(fact_id, {})
            row["reason_codes"][detail.get("reason_code", fact_id)] = None
            row["evidence_refs"].update(dict.fromkeys(detail.get("evidence_refs", ())))
    if stage == 3:
        for impact in impacts:
            direct = (uid in impact.affected_use_ids and channel in impact.channels
                and (not impact.affected_source_ids or source_id in impact.affected_source_ids))
            inherited = (channel == 'task-secondary' and 'base' in impact.channels and any(
                w['receiver_use_id'] in impact.affected_use_ids and (
                    not impact.affected_source_ids or set(w['receiver_source_ids']) & set(impact.affected_source_ids))
                for w in facts.get('theme_witnesses', {}).get(uid, ())))
            if ((direct or inherited)
                    and impact.scope_id in ("resident", direction)
                    and impact.source_use_id in before_admitted
                    and support_value(impact.condition, outcome["completion"])):
                row["reason_codes"].update(dict.fromkeys(impact.reason_codes))
                row["evidence_refs"].update(dict.fromkeys(impact.evidence_refs))
                row["repair_conditions"][impact.impact_id] = {"not": impact.condition}


def _accumulate_functional_losses(outcome, by_id, impacts, facts, directions, weights, records,
                                  *, volume_config=None):
    """Explain one consistent completion using the original effective inputs."""
    for stage, name in enumerate(("self", "joint", "mandatory_impact"), 1):
        for direction, weight in directions.items():
            before = outcome["stages"][stage-1]["contexts"][direction]
            after = outcome["stages"][stage]["contexts"][direction]
            surviving = {(b["family"], b["channel"], b["source_id"]) for b in after["benefits"]}
            lost = [b for b in before["benefits"] if (b["family"], b["channel"], b["source_id"]) not in surviving]
            for family, channel in sorted({(b["family"], b["channel"]) for b in lost}):
                key = stage, direction, family, channel
                row = records.setdefault(digest(key), dict(key=list(key), stage=name, scope_id=direction,
                    score_family_id=family, channel_id=channel, source_ids={}, benefit_ids={}, use_ids={},
                    reason_codes={}, evidence_refs={}, repair_conditions={}, amounts=None,
                    input_before=None, input_after=None, count=0))
                x = before["inputs"].get(family, {}).get(channel, 0.)
                y = after["inputs"].get(family, {}).get(channel, 0.)
                curve = (before.get("family_curves", {}).get(family)
                         or after.get("family_curves", {}).get(family)
                         or UTILITY_CURVE_LOG2)
                amount = weight * weights[channel] * (
                    family_channel_utility(x, curve, volume_config)
                    - family_channel_utility(y, curve, volume_config)
                )
                row["amounts"] = _extend_bound(row["amounts"], amount)
                row["input_before"] = _extend_bound(row["input_before"], x)
                row["input_after"] = _extend_bound(row["input_after"], y)
                row["count"] += 1
                for benefit in lost:
                    if (benefit["family"], benefit["channel"]) != (family, channel):
                        continue
                    row["source_ids"][benefit["source_id"]] = None
                    row["benefit_ids"][benefit["benefit_id"]] = None
                    for uid in benefit["use_ids"]:
                        _record_loss_use_diagnostics(
                            row, uid, benefit["source_id"], channel, stage, direction,
                            by_id[uid], facts, outcome, impacts, before["admitted_uses"],
                        )
            before_int = before.get("interruption_details", {})
            after_int = after.get("interruption_details", {})
            for gid, bdet in sorted(before_int.items()):
                adet = after_int.get(gid)
                m_before = bdet["supported_count"]
                m_after = adet["supported_count"] if adet is not None else 0
                if m_after >= m_before:
                    continue
                t2_after = adet["tier2_value"] if adet is not None else 0.0
                amount = weight * (bdet["tier2_value"] - t2_after)
                lost_sources = sorted(set(bdet["supported_sources"]) - set(adet["supported_sources"] if adet is not None else ()))
                key = stage, direction, gid, "interruption_supported"
                row = records.setdefault(digest(key), dict(key=list(key), stage=name, scope_id=direction,
                    score_family_id=gid, channel_id="interruption_supported", source_ids={}, benefit_ids={}, use_ids={},
                    reason_codes={}, evidence_refs={}, repair_conditions={}, amounts=None,
                    input_before=None, input_after=None, count=0))
                row["amounts"] = _extend_bound(row["amounts"], amount)
                row["input_before"] = _extend_bound(row["input_before"], float(m_before))
                row["input_after"] = _extend_bound(row["input_after"], float(m_after))
                row["count"] += 1
                for sid in lost_sources:
                    row["source_ids"][sid] = None
                    row["benefit_ids"][digest((gid, sid))] = None
                    for uid in bdet["uses_by_source"].get(sid, ()):
                        _record_loss_use_diagnostics(
                            row, uid, sid, "base", stage, direction,
                            by_id[uid], facts, outcome, impacts, before["admitted_uses"],
                        )


def _functional_loss_records(records, outcome_count, *, exact):
    """Render the accumulated losses with zero for completions without a loss."""
    output = []
    for saved in sorted(records.values(), key=lambda row: row["key"]):
        row = dict(saved)
        key = row.pop("key")
        amounts = list(row.pop("amounts"))
        if row.pop("count") < outcome_count:
            _extend_bound(amounts, 0.)
        repair = row.pop("repair_conditions")
        for field in ("source_ids", "benefit_ids", "use_ids", "reason_codes", "evidence_refs"):
            row[field] = sorted(row[field])
        row["reason_codes"] = row["reason_codes"] or [row["stage"] + "_support"]
        lower, upper = amounts if exact else (0., None)
        row.update(loss_id="loss:" + digest(key), lower=lower, upper=upper,
            accounted_by="effective_inputs", repair_conditions=list(repair.values()),
            repair_group_id="repair:" + digest(sorted(repair)),
            repair_mode="restore_any_proof_per_source",
            recoverable=dict(lower=lower, upper=upper, basis="restore_withdrawn_inputs_at_this_stage"))
        output.append(row)
    return output


def _merge_completion_losses(records, incoming):
    for identity, row in incoming.items():
        if identity not in records:
            records[identity] = deepcopy(row)
            continue
        saved = records[identity]
        saved['count'] += row['count']
        for name in ('amounts', 'input_before', 'input_after'):
            _extend_bound(saved[name], row[name][0])
            _extend_bound(saved[name], row[name][1])
        for name in ('source_ids', 'benefit_ids', 'use_ids', 'reason_codes', 'evidence_refs', 'repair_conditions'):
            saved[name].update(row[name])


def evaluate_functional_quality(evaluation, *, policy, facts, should_stop=None, continuation=None, resumable=False,
                                family_prices=None):
    """Pure v4 evaluation; v3 shares/budgets cannot enter this computation."""
    from dataclasses import asdict
    config = functional_quality_config(policy.get("quality"))
    functional_pass_policy(policy.get("pass"))
    if not isinstance(facts, dict):
        raise ContractError("explicit candidate-bound functional facts required")
    required = {"version", "task_sha256", "deck_sha256", "asset_version", "uses", "impacts",
                "variables", "constraints", "coverage", "scope_status"}
    optional = {"source_aliases", "extra_card_ids", "unpriced_effects", "unknown_scope",
                "normalization_version", "coverage_details", "use_details", "fact_details", "hard_requirements", "side_contexts",
                "theme_witnesses", "native_rule_evidence", "static_rules", "rule_source_error", "inventory_binding",
                "side_scoring", "summon_routes"}
    if required - set(facts) or set(facts) - required - optional or facts["version"] != "construction-quality-facts-v1":
        raise ContractError("functional facts contract differs")
    axis = evaluation["axis"]
    inventory = axis["inventory"]
    task_sha, deck_sha = digest(axis["task"]), digest(inventory)
    if facts["task_sha256"] != task_sha or facts["deck_sha256"] != deck_sha:
        raise ContractError("functional facts belong to another task/candidate")
    if config.get('theme_profile') and config['theme_profile']['task_sha256'] != task_sha:
        raise ContractError('automatic theme profile belongs to another task')
    text(facts["asset_version"], "functional asset version")
    main_size = len(inventory["main"])
    if not main_size:
        raise ContractError("full functional evaluation requires a nonempty Main")
    sources = physical_sources(inventory, facts.get("source_aliases"), facts.get("extra_card_ids", ()))
    uses, impacts = tuple(facts["uses"]), tuple(facts["impacts"])
    if any(not isinstance(u, FunctionalUse) for u in uses) or any(not isinstance(i, UseImpact) for i in impacts):
        raise ContractError("functional uses and impacts must be typed")
    by_id = {u.use_id: u for u in uses}
    if len(by_id) != len(uses) or len({i.impact_id for i in impacts}) != len(impacts):
        raise ContractError("use/impact identities must be distinct")
    rules = {r["rule_id"] for r in config["theme_rules"]}
    scopes = {"resident", *config["side_directions"]}
    if not isinstance(facts["constraints"], (list, tuple)):
        raise ContractError("consistent constraints must be an expression sequence")
    expressions = list(facts["constraints"])
    requirements = facts.get("hard_requirements", [])
    if (not isinstance(requirements, (list, tuple)) or any(not isinstance(r, dict)
            or set(r) != {"requirement_id", "origin", "condition"} for r in requirements)):
        raise ContractError("hard requirements require identity, original source and support")
    requirement_ids = set()
    for requirement in requirements:
        text(requirement["requirement_id"], "hard requirement identity")
        text(requirement["origin"], "hard requirement origin")
        if requirement["requirement_id"] in requirement_ids:
            raise ContractError("duplicate hard requirement identity")
        requirement_ids.add(requirement["requirement_id"])
        expressions.append(requirement["condition"])
    if not isinstance(facts["variables"], dict) or any(
            not isinstance(k, str) or not k or v is not None and type(v) is not bool
            for k, v in facts["variables"].items()):
        raise ContractError("support facts require explicit Boolean/unknown values")
    checked_expressions = list(expressions)
    relevant = {u.use_id for u in uses if (u.contributes or u.required)
                and support_state(u.self_condition, facts["variables"]) is not False
                and support_state(u.joint_condition, facts["variables"]) is not False}
    group_modes = {}
    for use in uses:
        if set(use.source_ids) - set(sources) or use.scope_id not in scopes:
            raise ContractError("use source/scope is outside this candidate")
        if not set(use.theme_eligible) <= rules:
            raise ContractError("use names an unconfigured theme rule")
        if use.scope_id == "resident" and any(sources[s]["zone"] == "side" for s in use.source_ids):
            raise ContractError("Side cannot supply resident resources")
        for source in use.source_ids:
            item = sources[source]
            group = use.scope_id, use.score_family_id, str(item["name_key"]), item["destination"]
            previous = group_modes.setdefault(group, use.valuation_mode)
            if previous != use.valuation_mode:
                raise ContractError("one same-name function group cannot reset discounts across modes")
        checked_expressions.extend((use.self_condition, use.joint_condition,
            *(p[1] for p in use.theme_conditions), *(p[1] for p in use.theme_joint_conditions)))
        if use.contributes or use.required:
            expressions.append(use.self_condition)
            if support_state(use.self_condition, facts["variables"]) is not False:
                expressions.append(use.joint_condition)
                if use.use_id in relevant:
                    expressions.extend(p[1] for p in use.theme_conditions)
                    expressions.extend(p[1] for p in use.theme_joint_conditions)
    witnesses = facts.get('theme_witnesses', {})
    if not isinstance(witnesses, dict) or set(witnesses) - set(by_id):
        raise ContractError('theme witnesses must bind existing functional uses')
    counterpart_ids = set()
    for uid, rows in witnesses.items():
        for row in rows:
            if (set(row) != {'receiver_use_id', 'receiver_source_ids', 'joint_condition'}
                    or row['receiver_use_id'] not in by_id
                    or set(row['receiver_source_ids']) - set(by_id[row['receiver_use_id']].source_ids)
                    or by_id[row['receiver_use_id']].scope_id != by_id[uid].scope_id):
                raise ContractError('theme counterpart witness differs from its actual source/scope')
            checked_expressions.append(row['joint_condition'])
            if uid in relevant:
                expressions.append(row['joint_condition'])
                counterpart_ids.add(row['receiver_use_id'])
    effective_impacts = []
    for impact in impacts:
        if ({impact.source_use_id, *impact.affected_use_ids} - set(by_id)
                or set(impact.channels) - {"base", *rules} or impact.scope_id not in scopes):
            raise ContractError("impact must bind existing uses, channels and scope")
        source_scope = by_id[impact.source_use_id].scope_id
        if source_scope != "resident" and source_scope != impact.scope_id:
            raise ContractError("impact cannot escape its source direction")
        if set(impact.affected_source_ids) - {s for uid in impact.affected_use_ids for s in by_id[uid].source_ids}:
            raise ContractError("impact sources must belong to its affected uses")
        if any(by_id[uid].scope_id not in ("resident", impact.scope_id) for uid in impact.affected_use_ids):
            raise ContractError("impact targets escape their direction")
        checked_expressions.append(impact.condition)
        source = by_id[impact.source_use_id]
        forced = 'own_destruction' in impact.reason_codes and all(
            support_state(expr, facts['variables']) is not False
            for expr in (source.self_condition, source.joint_condition))
        if (forced or impact.source_use_id in relevant) and any(uid in relevant | counterpart_ids and (
                "base" in impact.channels or set(by_id[uid].theme_eligible) & set(impact.channels))
                for uid in impact.affected_use_ids):
            expressions.append(impact.condition)
            if forced:
                expressions.extend((source.self_condition, source.joint_condition))
            effective_impacts.append(impact)
    referenced = set().union(*(support_facts(e) for e in expressions)) if expressions else set()
    checked = set().union(*(support_facts(e) for e in checked_expressions)) if checked_expressions else set()
    variables = facts["variables"]
    if (not isinstance(variables, dict) or checked - set(variables)
            or any(not isinstance(k, str) or not k or v is not None and type(v) is not bool
                   for k, v in variables.items())):
        raise ContractError("support facts require explicit Boolean/unknown values")
    impacts = tuple(effective_impacts)
    status = facts["scope_status"]
    if (not isinstance(status, dict) or set(status) - set(FUNCTIONAL_SCOPE)
            or any(v not in ("evaluated", "deferred", "not_applicable") for v in status.values())
            or any(status.get(k) == "not_applicable" for k in ("functions", "self", "joint", "impacts"))):
        raise ContractError("static scope cannot discard required evaluation")
    # Host support may resolve an activation after normalization. Only an
    # actually relevant use may carry an unimplemented restriction gap into
    # the final evaluation; inactive records remain in the diagnostics.
    status = dict(status)
    if any(check.get("status") == "unmapped" for uid in relevant
           for check in facts.get("use_details", {}).get(uid, {}).get("restriction_checks", ())):
        status["impacts"] = "deferred"
    deferred = [k for k in config["required_scope"] if status.get(k) != "evaluated"]
    if "side" not in config["required_scope"] and any(u.scope_id != "resident" for u in uses):
        raise ContractError("Side uses supplied outside the fixed task scope")
    coverage = facts["coverage"]
    expected = {f"{zone}:{code}" for zone in ZONE_ORDER for code in inventory[zone]}
    if (not isinstance(coverage, dict) or set(coverage) != expected
            or any(v not in ("evaluated", "unknown", "deferred") for v in coverage.values())):
        raise ContractError("coverage must account for every actual card and zone")
    unknown_coverage = sorted(k for k, v in coverage.items() if v != "evaluated")
    unknown = sorted(k for k in referenced if variables[k] is None)
    known = {k: v for k, v in variables.items() if v is not None}
    runtime = {**config, "_main_size": main_size, '_capacity':axis['task'].get('sizes',{}), '_theme_witnesses':witnesses}
    runtime['_exchanged_scopes'] = {d for d, view in facts.get('side_contexts', {}).items() if 'swaps' in view}
    runtime['_kept_scopes'] = {d for d, view in facts.get('side_contexts', {}).items() if view.get('swaps') == []}
    directions = config["side_directions"] if "side" in config["required_scope"] else {"resident": 1.}
    if config.get("side_scoring") is not None:
        # Side copies are priced directly by their own component; the swap
        # deltas would count the same Side twice.
        directions = {"resident": 1.}
    budget = config["completion_budget"]
    full_count = 1 << len(unknown)
    upper_unknown = bool(facts.get("unknown_scope") or unknown_coverage or deferred)
    # The same exact-search ceiling applies to a preview and to sliced
    # evaluation. Larger spaces use the existing conservative score bounds.
    exact_search = len(unknown) <= 16 and (full_count <= budget
        or (not upper_unknown and (resumable or continuation is not None)))
    case_count = full_count if exact_search else min(2, budget)
    eval_version = config["evaluator_version"]
    facts_sha = digest({**facts, "uses": [asdict(u) for u in uses], "impacts": [asdict(i) for i in facts["impacts"]]})
    policy_sha, logic_sha = digest(policy), digest(axis.get("logic"))
    binding = digest((eval_version, task_sha, deck_sha, policy_sha, logic_sha, facts_sha))
    if continuation is not None and (not isinstance(continuation, dict)
            or continuation.get('version') != 'functional-quality-work-v1' or continuation.get('binding') != binding):
        raise ContractError('quality continuation belongs to different inputs')
    work = deepcopy(continuation) if continuation is not None else dict(version='functional-quality-work-v1',
        binding=binding, next_completion=0, next_loss=0, active_outcome=None, completion_scores=[],
        stages=[None] * 4, losses=[None] * 3, hard={}, side={}, loss_records={}, details=None)

    def completion_at(index):
        return {**known, **{key: bool(index & (1 << (len(unknown) - position - 1)))
                            for position, key in enumerate(unknown)}}

    bit_positions = {key: len(unknown) - position - 1 for position, key in enumerate(unknown)}
    constraints = [(_condition_program(expression, known), min(
        (bit_positions[key] for key in _support_facts(expression) if key in bit_positions), default=len(unknown)))
        for expression in facts['constraints']]
    constraints.sort(key=lambda item: -item[1])
    input_programs, input_cache, loss_cache = {}, {}, {}
    loss_programs = ()
    if unknown:
        for stage in range(4):
            for scenario in ('resident', *(d for d in directions if d != 'resident')):
                key = stage, scenario
                input_programs[key] = _score_programs(uses, impacts, witnesses, known, stage, scenario)
                input_cache[key] = {}
        loss_programs = tuple(program for program in dict.fromkeys(
            _condition_program(expression, known) for expression in checked_expressions) if type(program) is not bool)

    weights = {"base": 1., **{r["rule_id"]: r["increment"] for r in config["theme_rules"]}}
    completed_here, timed_out = 0, False
    while work['active_outcome'] is not None or work['next_completion'] < case_count:
        if should_stop is not None and should_stop():
            timed_out = True
            break
        if work['active_outcome'] is not None:
            outcome = work['active_outcome']
            if unknown:
                signature = tuple(_condition_truth(program, outcome['completion']) for program in loss_programs)

                def completion_losses():
                    records = {}
                    _accumulate_functional_losses(outcome, by_id, impacts, facts, directions, weights, records,
                                                  volume_config=config.get("volume_utility"))
                    return records

                _merge_completion_losses(work['loss_records'], _remember(loss_cache, signature, completion_losses))
            else:
                _accumulate_functional_losses(outcome, by_id, impacts, facts, directions, weights, work['loss_records'],
                                              volume_config=config.get("volume_utility"))
            work['next_loss'] += 1
            work['active_outcome'] = None
            continue
        if completed_here >= budget:
            break
        ordinal = work['next_completion']
        index = ordinal if exact_search or ordinal == 0 else full_count - 1
        work['next_completion'] += 1
        completed_here += 1
        completion = completion_at(index)
        failed_span = next((shift for program, shift in constraints if not _condition_truth(program, completion)), None)
        if failed_span is not None:
            if exact_search:
                # The lower bits belong to facts outside this failed constraint.
                work['next_completion'] = ((index >> failed_span) + 1) << failed_span
            continue
        truths = {}

        def scored(stage, scenario):
            if not unknown:
                return _functional_inputs(uses, sources, runtime, completion, stage, scenario, impacts,
                                          family_prices=family_prices)
            key = stage, scenario
            programs = input_programs[key]
            for program in programs:
                if program not in truths:
                    truths[program] = _condition_truth(program, completion)
            signature = tuple(truths[program] for program in programs)
            return _remember(input_cache[key], signature,
                lambda: _functional_inputs(uses, sources, runtime, completion, stage, scenario, impacts,
                                           family_prices=family_prices))

        stages = []
        for stage in range(4):
            resident = scored(stage, 'resident')
            contexts = {d: resident if d == 'resident' else scored(stage, d) for d in directions}
            stages.append(dict(value=sum(directions[d] * row["value"] for d, row in contexts.items()),
                               resident=resident, contexts=contexts))
        hard = {u.use_id: support_value(u.self_condition, completion)
                and support_value(u.joint_condition, completion)
                and u.use_id in stages[-1]["resident"]["surviving_uses"]
                for u in uses if u.required and u.scope_id == "resident"}
        if set(hard) & requirement_ids:
            raise ContractError("use and independent hard requirement identities collide")
        hard.update({r["requirement_id"]: support_value(r["condition"], completion) for r in requirements})
        for key, value in hard.items():
            work['hard'][key] = _extend_bound(work['hard'].get(key), value)
        for stage, row in enumerate(stages):
            work['stages'][stage] = _extend_bound(work['stages'][stage], row['value'])
            if stage:
                loss = stages[stage - 1]['value'] - row['value']
                work['losses'][stage - 1] = _extend_bound(work['losses'][stage - 1], loss)
        final = stages[-1]
        resident_value = final['resident']['value']
        for direction in directions:
            combined_value = final['contexts'][direction]['value']
            bounds = work['side'].setdefault(direction, {})
            for field, value in (('resident', resident_value), ('combined', combined_value),
                                 ('delta', combined_value - resident_value)):
                bounds[field] = _extend_bound(bounds.get(field), value)
        work['completion_scores'].append([index, final['value']])
        work['active_outcome'] = dict(stages=stages, completion=completion)
        if not unknown and not upper_unknown:
            work['details'] = stages

    pending = work['next_completion'] < case_count or work['active_outcome'] is not None
    component_score, component_side, components = None, None, None
    if not exact_search and not upper_unknown and not pending:
        from .construction_score_bounds import component_ranges, evaluate_components
        components = work.setdefault('score_component_work', [])
        if evaluate_components(uses, impacts, sources, runtime, directions, known, unknown, facts['constraints'],
                               components, should_stop=should_stop, family_prices=family_prices):
            component_score, component_side = component_ranges(components, directions)
        else:
            pending = timed_out = True
    exhaustive = exact_search and not pending
    count = len(work['completion_scores'])
    if not count and exhaustive:
        raise ContractError("static facts have no consistent completion")
    exact_bounds = exhaustive and not upper_unknown
    potential = None if exhaustive or upper_unknown else sum(
        weight * _functional_inputs(uses, sources, runtime, known, 0, d, ())["value"] for d, weight in directions.items())
    stage_ranges = [dict(lower=bounds[0] if exact_bounds else 0.,
        upper=None if upper_unknown else bounds[1] if exhaustive else potential) for bounds in work['stages']]
    if component_score is not None:
        stage_ranges[3] = component_score
    exact_score = exact_bounds or (component_score is not None and all(c['exact'] for c in components))
    score = dict(stage_ranges[3], unit="functional_log2", value=None,
                 bound_kind="exact" if exact_score else "conservative")
    if exact_score and score["lower"] == score["upper"]:
        score["value"] = score["lower"]
    if (os.environ.get("ORDER03_CARD_ATTRIBUTION") and not unknown and score["value"] is not None
            and "completion" in locals()):
        attribution, full_value = {}, score["value"]
        cards = {}
        for use in uses:
            for source in use.source_ids:
                info = sources.get(source)
                if info:
                    cards.setdefault(info["card_id"], None)
        for card in cards:
            kept = [use for use in uses
                    if not any((sources.get(source) or {}).get("card_id") == card for source in use.source_ids)]
            try:
                without = _functional_inputs(kept, sources, runtime, completion, 3, "resident",
                                             impacts, family_prices=family_prices)["value"]
            except (KeyError, TypeError):
                without = None
            attribution[str(card)] = None if without is None else round(full_value - without, 6)
        facts["_card_attribution"] = attribution
    side = facts.get("side_scoring")
    summoned_extra = {
        sid
        for uid, detail in (facts.get("use_details") or {}).items()
        if (detail.get("relation") or {}).get("status") == "supported"
        and (by_id[uid].contributes if uid in by_id else detail.get("contributes", True))
        and "extra" in ((detail.get("operation") or {}).get("from_zones") or ())
        for sid in (detail.get("summoned_card_ids") or ())
        if isinstance(sid, int)
    }
    ledger = credit_route_materials(slot_ledger(facts, inventory), facts.get("summon_routes"),
                                    summonable_extra=summoned_extra or None)
    side_weight = float(config.get("side_weight", 1.0))
    adjustment = side_weight * (float(side["total"]) if side is not None else 0.0)
    adjustment -= dead_penalty_value(config.get("dead_penalty"), ledger)
    if adjustment:
        stage_ranges[3] = dict(lower=stage_ranges[3]["lower"] + adjustment,
                               upper=(None if stage_ranges[3]["upper"] is None
                                      else stage_ranges[3]["upper"] + adjustment))
        score["lower"] = score["lower"] + adjustment
        if score["upper"] is not None:
            score["upper"] = score["upper"] + adjustment
        if score["value"] is not None:
            score["value"] = score["value"] + adjustment
    complete = exact_bounds and not unknown
    hard = [dict(requirement_id=u.use_id, origin=u.requirement_origin) for u in uses
            if u.required and u.scope_id == 'resident'] + [
        dict(requirement_id=r['requirement_id'], origin=r['origin']) for r in requirements]
    known_requirements = {r['requirement_id']: _support_state(r['condition'], known) for r in requirements}
    requirement_facts = {r['requirement_id']: _support_facts(r['condition']) for r in requirements}
    requirement_facts.update({u.use_id: _support_facts(u.self_condition) | _support_facts(u.joint_condition)
                              for u in uses if u.required and u.scope_id == 'resident'})
    unresolved = set(unknown)
    for row in hard:
        bounds = work['hard'].get(row['requirement_id'])
        row['status'] = 'unknown'
        if exhaustive and bounds and bounds[0] == bounds[1]:
            row['status'] = 'satisfied' if bounds[0] else 'failed'
        elif known_requirements.get(row['requirement_id']) is not None:
            row['status'] = 'satisfied' if known_requirements[row['requirement_id']] else 'failed'
        if row['status'] == 'unknown':
            row['unresolved_facts'] = sorted(requirement_facts[row['requirement_id']] & unresolved)
    losses = [dict(stage=name, lower=bounds[0] if exact_bounds else 0.,
        upper=bounds[1] if exact_bounds else None, accounted_by='effective_inputs')
        for name, bounds in zip(('self', 'joint', 'mandatory_impact'), work['losses'])]
    loss_records = _functional_loss_records(work['loss_records'], count, exact=exact_bounds)
    completion_results = []
    if exhaustive:
        ordered_facts = sorted(referenced)
        for index, value in work['completion_scores']:
            completion = completion_at(index)
            completion_results.append(dict(facts={key: completion[key] for key in ordered_facts}, value=value))
    body = dict(version=eval_version, layer="quality", policy_version=policy["version"],
        policy_source=policy["source"], policy_sha256=policy_sha, quality_config_sha256=digest(config),
        task_sha256=task_sha, deck_sha256=deck_sha, logic_sha256=logic_sha, asset_version=facts["asset_version"],
        inventory=deepcopy(inventory), **({"inventory_binding": facts["inventory_binding"]} if "inventory_binding" in facts else {}),
        facts_sha256=facts_sha,
        normalization_version=facts.get("normalization_version", "explicit-functional-facts-v1"),
        function_dictionary_version=config["function_dictionary_version"],
        scope=list(config["required_scope"]), score=score, scope_complete=not upper_unknown,
        complete=complete, hard_requirements=hard, stages=dict(zip(("P", "V1", "V2", "S"), stage_ranges)),
        losses=losses, unknowns=unknown, deferred=deferred, coverage=deepcopy(coverage),
        loss_records=loss_records, evaluation_timed_out=timed_out,
        completion_evaluated_count=count,
        side_contexts=deepcopy(facts.get("side_contexts", {})),
        theme_profile=deepcopy(config.get('theme_profile')),
        theme_witnesses=deepcopy(witnesses), unknown_scope=deepcopy(facts.get('unknown_scope', [])),
        side_directions={d: dict(weight=w, **{key: component_side[d][key] if component_side is not None else
            work['side'][d][key] if exact_bounds else None
            for key in ('resident', 'combined', 'delta')}) for d, w in directions.items()},
        coverage_details=deepcopy(facts.get("coverage_details", {})),
        use_details=deepcopy(facts.get("use_details", {})), fact_details=deepcopy(facts.get("fact_details", {})),
        unpriced_effects=deepcopy(facts.get("unpriced_effects", [])),
        completion_results=completion_results, details=work['details'] if complete else None,
        **({"side_scoring": deepcopy(side)} if side is not None else {}),
        **({"card_attribution": dict(facts["_card_attribution"])} if facts.get("_card_attribution") else {}),
        **({"summon_routes": deepcopy(facts["summon_routes"])} if facts.get("summon_routes") else {}))
    # One attribution shared by scoring, slot review and S2 feedback: the same
    # normalized use facts decide which actual copies contributed.
    body["slot_ledger"] = ledger
    if eval_version == FUNCTIONAL_QUALITY_VERSION_V5:
        final_details = work['details'][-1] if (complete and work.get('details')) else None
        def _int_scope(ctx_row):
            if not ctx_row:
                return None
            dets = ctx_row.get("interruption_details", {})
            return dict(
                tier1_total=fsum(d["tier1_value"] for d in dets.values()),
                tier2_total=fsum(d["tier2_value"] for d in dets.values()),
                total=fsum(d["total"] for d in dets.values()),
                groups=deepcopy(dets),
            )
        body["interruption_bonus"] = dict(
            config=deepcopy(config["interruption_bonus"]),
            resident=_int_scope(final_details["resident"]) if final_details else None,
            directions={d: _int_scope(final_details["contexts"][d]) for d in directions} if final_details else None,
        )
    for field in ("static_rules", "rule_source_error"):
        if field in facts:
            body[field] = deepcopy(facts[field])
    if "native_rule_evidence" in facts:
        body["native_rule_evidence"] = deepcopy(facts["native_rule_evidence"])
        applications = []
        for uid, use in facts.get("use_details", {}).items():
            proof = use["inventory_checks"].get("native")
            if proof and proof.get("rule_id") and use["relation"]["status"] == "supported":
                applications.append(dict(use=uid, rule=proof["rule_id"], receipt=proof["receipt"],
                    scope=proof["scope"], status=proof["status"], condition=deepcopy(proof["applicability"])))
        body["condition_applicability"] = applications
    if component_score is not None:
        from .construction_score_bounds import _public
        body['score_components'] = [{k: v for k, v in component.items() if k != 'side'} for component in components]
        body['comparison_known_facts'] = {key: known[key] for key in sorted(referenced & known.keys()) if _public(key)}
    body["total"] = dict(value=score["value"], min=score["lower"], max=score["upper"],
        complete=complete, scope_complete=body["scope_complete"], status="known" if complete else "unknown",
        deferred=deferred, unknown_items=unknown, partial_items=unknown_coverage, unit="functional_log2")
    if pending and (exact_search or resumable):
        body['calculation_pending'] = work
    elif not pending:
        body['evaluation_id'] = digest(body)
    return body


@dataclass(frozen=True, slots=True)
class _ComparisonInput:
    evaluation_id: str
    deck_sha256: str
    task_sha256: str
    scope: tuple
    lower: float
    upper: float | None
    value: float | None
    exact: bool
    eligible: bool
    facts: tuple
    completions: tuple
    components: tuple
    known_facts: dict


def validate_evaluation(row):
    if isinstance(row, dict) and row.get("version") in SUPPORTED_FUNCTIONAL_QUALITY_VERSIONS:
        body = {key: value for key, value in row.items() if key != "evaluation_id"}
        identity = row.get("evaluation_id")
        if digest(body) == identity:
            return
        legacy = row.get("normalization_version") in (
            "construction-function-normalization-v60", "construction-function-normalization-v61")
        native = row.get("native_rule_evidence")
        coverage = native.get("registration_coverage") if isinstance(native, dict) else None
        if legacy and isinstance(coverage, dict) and coverage and all(
                isinstance(code, str) and code.isascii() and code.isdecimal() and code == str(int(code))
                for code in coverage):
            # Older evaluations used integer keys to hash the native registry.
            # Restore can verify that exact hash before marking the old result stale.
            original = dict(native, registration_coverage={int(code): value for code, value in coverage.items()})
            if digest(dict(body, native_rule_evidence=original)) == identity:
                return
    raise ContractError("functional comparison requires a bound evaluation")


def restore_comparison_progress(progress):
    if not isinstance(progress, dict):
        raise ContractError('invalid saved candidate comparison progress')
    saved = {k: v for k, v in progress.items() if k != 'sha256'}
    order, pairs, cursor = saved.get('order'), saved.get('pairs'), saved.get('next_pair')
    if (saved.get('version') != 'functional-comparison-progress-v1' or progress.get('sha256') != digest(saved)
            or not isinstance(order, list) or not isinstance(pairs, list) or type(cursor) is not int
            or cursor != len(pairs) or cursor > len(order) * (len(order) - 1) // 2):
        raise ContractError('invalid saved candidate comparison progress')
    return order, pairs


class EvaluationComparisons:
    """Reuse verified inputs and pair results within a construction or import."""

    def __init__(self):
        self.inputs = {}
        self.pairs = {}

    def bind(self, row):
        identity = id(row)
        if identity not in self.inputs:
            validate_evaluation(row)
            score = row['score']
            outcomes = row.get('completion_results') or ()
            facts = tuple(sorted(outcomes[0]['facts'])) if outcomes else ()
            completions = tuple((tuple(outcome['facts'][key] for key in facts), outcome['value'])
                                for outcome in outcomes)
            scope = (row['policy_sha256'], row['task_sha256'], row['asset_version'], tuple(row['scope']),
                     row['normalization_version'], row['function_dictionary_version'])
            eligible = row['complete'] and all(r['status'] == 'satisfied' for r in row['hard_requirements'])
            self.inputs[identity] = (row, _ComparisonInput(row['evaluation_id'], row['deck_sha256'],
                row['task_sha256'], scope, score['lower'], score['upper'], score['value'],
                score['bound_kind'] == 'exact', eligible, facts, completions,
                tuple(row.get('score_components', ())), row.get('comparison_known_facts', {})))
        return self.inputs[identity][1]

    def release_candidates(self, *keep):
        """Release evaluated inventories once the round has saved its decision."""
        self.inputs = {id(row): self.inputs[id(row)] for row in keep if id(row) in self.inputs}
        self.pairs.clear()

    def compare(self, before, after):
        a, b = self.bind(before), self.bind(after)
        key = (a.evaluation_id, b.evaluation_id)
        if key not in self.pairs:
            self.pairs[key] = _comparison_record(a, b, _delta(a, b, 1.))
        return self.pairs[key]

    def delta(self, before, after, ratio):
        return _delta(self.bind(before), self.bind(after), ratio)

    def restore_pair(self, before, after, result):
        a, b = self.bind(before), self.bind(after)
        _check_scope(a, b)
        if not isinstance(result, dict) or not isinstance(result.get('delta_range'), list) or len(result['delta_range']) != 2:
            raise ContractError('invalid saved comparison bounds')
        lower, upper = result['delta_range']
        bounds = dict(lower=lower, upper=upper, bound_kind=result.get('bound_kind'))
        if (bounds['bound_kind'] not in ('joint', 'conservative')
                or any(v is not None and (type(v) not in (float, int) or not isfinite(v)) for v in (lower, upper))
                or (lower is not None and upper is not None and lower > upper)
                or result != _comparison_record(a, b, bounds)):
            raise ContractError('saved comparison differs from its bound evaluations')
        self.pairs[a.evaluation_id, b.evaluation_id] = result


def _check_scope(before, after):
    if before.scope != after.scope:
        raise ContractError("functional comparison changes its task/policy/asset scope")


def _delta(before, after, ratio):
    _check_scope(before, after)
    _positive(ratio, "comparison ratio")
    low = after.lower - ratio * before.upper if before.upper is not None else None
    high = after.upper - ratio * before.lower if after.upper is not None else None
    joint = False
    shared_facts = []
    if before.components or after.components:
        from .construction_score_bounds import compare_components
        result = compare_components(before, after, ratio, (low, high))
        if result is not None:
            low, high, joint, shared_facts = result
    elif before.completions and after.completions and before.exact and after.exact:
        shared = sorted(set(before.facts) & set(after.facts))
        if shared:
            def groups(value):
                columns = [value.facts.index(fact) for fact in shared]
                result = {}
                for facts, score in value.completions:
                    key = tuple(facts[i] for i in columns)
                    lo, hi = result.get(key, (score, score))
                    result[key] = min(lo, score), max(hi, score)
                return result
            left, right = groups(before), groups(after)
            keys = left.keys() & right.keys()
            if not keys:
                raise ContractError("candidate/reference shared facts have no consistent completion")
            low = min(right[k][0] - ratio * left[k][1] for k in keys)
            high = max(right[k][1] - ratio * left[k][0] for k in keys)
            joint = True
            shared_facts = shared
    result = dict(lower=low, upper=high, bound_kind="joint" if joint else "conservative",
                  ratio=ratio, before_evaluation_id=before.evaluation_id, after_evaluation_id=after.evaluation_id)
    if shared_facts:
        result['shared_facts'] = shared_facts
    return result


def _comparison_record(before, after, bounds):
    eligible = before.eligible and after.eligible
    preferred, status = None, "unresolved"
    if eligible:
        delta = after.value - before.value
        preferred = "after" if delta > 0 else "before" if delta < 0 else None
        status = "preferred" if preferred else "equivalent"
    return dict(status=status, preferred=preferred, task_sha256=before.task_sha256,
        before_deck_sha256=before.deck_sha256, after_deck_sha256=after.deck_sha256,
        before_evaluation_id=before.evaluation_id, after_evaluation_id=after.evaluation_id,
        delta_range=[bounds["lower"], bounds["upper"]], bound_kind=bounds["bound_kind"],
        hard_constraints_checked=eligible)


def functional_delta(before, after, *, ratio=1.):
    """Joint after - ratio*before bounds, sharing only identical fact identities."""
    return EvaluationComparisons().delta(before, after, ratio)


def compare_functional_quality(before, after):
    """A strict quality preference requires complete, comparable effective scores."""
    return EvaluationComparisons().compare(before, after)
