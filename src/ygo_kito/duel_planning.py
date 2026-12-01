"""Budgeted, player-view planning over conditional CB projections.

Only the root actions are core-certified legal. Later moves and responses are
explicit hypotheses, not cloned native state or effect execution proofs. This
module has no engine, profile, seed, opponent deck, or deck-order argument.
"""
from collections import Counter
from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
from itertools import combinations, islice
from types import SimpleNamespace
import math
import re
import time

from .build_contracts import BuildTask, DeckParts, digest
from .contracts import CardView, DecisionRequest
from .duel_effect_limits import EffectLimitTracker, RULES
from .duel_cb import LiveComboBinding
from .duel_response import OPERATIONS, ResponseBelief, ResponseLikelihoods, context_for
from .duel_timing import HEADLESS, RENDERED_CLIENT, VIRTUAL_CLIENT
from .rule_references import library_reference
from .normal_duel import request_digest
from .native_protocol import public_operation
from .validation import ContractError, integer

VERSION = "player-view-cb-expectimax-v1"


@dataclass(frozen=True)
class PlanningBudget:
    nodes: int = 96
    depth: int = 4
    roots: int = 12
    seconds: float = .025
    strength: float = 1.5
    turn_seconds: float = .5

    def __post_init__(self):
        for name, maximum in (("nodes", 512), ("depth", 6), ("roots", 32)):
            integer(getattr(self, name), "planning " + name, 1, maximum)
        if not 0 < self.seconds <= 1 or not math.isfinite(self.seconds):
            raise ContractError("planning seconds must be finite and within (0,1]")
        if not 0 < self.turn_seconds <= 3 or not math.isfinite(self.turn_seconds):
            raise ContractError("planning turn seconds must be finite and within (0,3]")
        if not 0 < self.strength <= 4 or not math.isfinite(self.strength):
            raise ContractError("bounded planning strength required")


@dataclass(frozen=True)
class ComboPlan:
    plan_id: str
    goal_card: int
    opening: tuple
    steps: tuple  # (operation, tuple(card_ids)); own intents, never native refs
    effect_descriptions: tuple = ()  # optional exact native descriptions, aligned with steps
    goal_kind: str | None = None
    effect_objective: tuple = ()

    def __post_init__(self):
        integer(self.goal_card, "CB goal", 1, 2**32-1)
        if not isinstance(self.plan_id,str) or not self.plan_id: raise ContractError("CB plan identity required")
        if not 1 <= len(self.steps) <= 32 or len(self.opening) > 8:
            raise ContractError("bounded CB intents and conditions required")
        for operation, codes in self.steps:
            if operation not in ("summon", "activate", "search", "special_summon") or not 1 <= len(codes) <= 8:
                raise ContractError("unsupported conditional CB intent")
            for code in codes: integer(code, "CB identity", 1, 2**32-1)
        for code in self.opening: integer(code,"CB opening identity",1,2**32-1)
        if self.effect_descriptions and len(self.effect_descriptions)!=len(self.steps):
            raise ContractError("CB effect descriptions must align with exact steps")
        for description in self.effect_descriptions:
            if description is not None: integer(description,"CB effect description",0,2**32-1)
        if self.effect_objective:
            if self.goal_kind != 'effect_resolution' or len(self.effect_objective) != 3:
                raise ContractError('conditional effect plan requires its exact objective')


def plans_from_construction(task, construction, *, deck=None):
    """Strip a host construction result to OWN goals/conditions/intent lists.

    In particular, replay seeds, engine final observations, native action IDs
    and complete route audit windows cannot cross this boundary.
    """
    basic=construction.get('basic_cb') if isinstance(construction,dict) else None
    if isinstance(basic,dict) and 'routes' in basic:
        from .build_semantics import accepted_status,route_task
        if not isinstance(task,BuildTask):raise ContractError('basic CB requires its typed original task')
        best=construction.get('best')
        if not isinstance(best,dict) or not isinstance(best.get('deck'),dict):return ()
        constructed=DeckParts.from_dict(best['deck'])
        if deck is not None and (not isinstance(deck,DeckParts) or deck!=constructed):
            raise ContractError('basic CB does not belong to the actual constructed deck')
        deck_sha=digest(constructed.to_dict())
        # The session goal binds request+task. Production construction exposes
        # a separate task-goal digest; legacy inference envelopes use this
        # digest directly in goal_sha256. Neither can substitute another task.
        goal_sha=construction.get('task_goal_sha256',construction.get('goal_sha256'))
        if (basic.get('task_sha256')!=task.sha256 or basic.get('subject_deck_sha256')!=deck_sha or
                goal_sha!=digest(task.goal)):
            raise ContractError('basic CB original task/goal/deck binding differs')
        routes=basic['routes']
        if not isinstance(routes,(list,tuple)) or len(routes)>8:raise ContractError('bounded basic CB routes required')
        original=task.to_dict();plans=[];own=set(constructed.main+constructed.extra)
        for row in routes:
            if not isinstance(row,dict) or not isinstance(row.get('task'),dict):continue
            derived=BuildTask.from_dict(row['task']);raw=derived.to_dict()
            if (any(raw[k]!=v for k,v in original.items() if k not in ('task_id','goal','requirements')) or
                    any(derived.goal.get(k)!=v for k,v in task.goal.items()) or
                    set(derived.goal)-set(task.goal)-{'route_goal','required_activations','required_chain_resolutions'}):
                raise ContractError('derived basic CB changes its original construction task or goal')
            from .basic_cb_inference import inference_requirements
            expected={(r['zone'],r['card_id']):r for r in inference_requirements(task,constructed,derived.goal)}
            actual={(r['zone'],r['card_id']):r for r in raw['requirements']}
            if actual!=expected:
                raise ContractError('derived basic CB changes requirements beyond its inferred route cards')
            proof=row.get('proof')
            if not isinstance(proof,dict) or proof.get('status')!=accepted_status(derived):continue
            if proof.get('task_sha256')!=derived.sha256 or proof.get('deck_sha256')!=deck_sha:
                raise ContractError('basic CB proof belongs to another derived task or deck')
            native=proof.get('native_route');native_task=route_task(derived)
            if not isinstance(native,dict) or native.get('status')!='verified_success':continue
            if (native.get('task_sha256')!=native_task.sha256 or native.get('deck_sha256')!=deck_sha or
                    native.get('starting_condition')!=native_task.goal['starting_conditions']):
                raise ContractError('basic CB native route binding differs')
            evidence=native.get('route_evidence',{});responses=native.get('responses')
            # Status/provenance names alone are not execution evidence. Consume
            # only bound recorded route data; do not run/replay the engine here.
            if (not isinstance(responses,list) or not responses or native.get('trajectory_sha256')!=digest(responses) or
                    native.get('card_list_legal') is not True or proof.get('effect_execution_verified') is not True or
                    not isinstance(evidence,dict) or evidence.get('conditional_only') is not True):continue
            if evidence.get('versions')!=native_task.environment['versions']:
                raise ContractError('basic CB route uses different source versions')
            if native_task.goal['kind'] in ('link_summon', 'ritual_summon', 'effect_resolution'):
                from .contracts import Observation
                from .route_search import route_witness
                observation = Observation.from_dict(evidence['final_observation'])
                actual = route_witness(native_task.goal, evidence['core_event_audit_not_policy_input'], observation)
                if actual is None or actual != evidence.get('objective_evidence'):
                    raise ContractError('basic CB objective lost its public event binding')
            opening=Counter(native_task.goal['starting_conditions']['requires_opening_hand'])
            if any(Counter(constructed.main)[c]<n for c,n in opening.items()):
                raise ContractError('basic CB opening is absent from its constructed deck')
            for plan in plans_from_construction(derived,{'native_route':native}):
                if plan.goal_card not in own or any(c not in own for _,cs in plan.steps for c in cs):
                    raise ContractError('basic CB intents are outside the constructed deck')
                plan=replace(plan,plan_id=digest([task.sha256,derived.sha256,deck_sha,plan.plan_id]))
                if plan not in plans:plans.append(plan)
                if len(plans)==8:return tuple(plans)
        return tuple(plans)
    goal = task.goal.get("route_goal", task.goal)
    if "card_id" not in goal: return ()
    own_pool = set(task.pool)
    routes = []
    if goal.get("route"): routes.append(goal["route"])
    if goal.get("kind") == "normal_summon":
        routes.append([{"operation": "summon", "card_ids": [goal["card_id"]]}])
    def visit(value, depth=0):
        if depth > 12: return
        if isinstance(value, dict):
            # Only the whitelisted intent field is consumed. Other values are
            # traversed for nested combined-goal receipts, never copied.
            if isinstance(value.get("discovered_intents"), list): routes.append(value["discovered_intents"])
            for key in ("best", "validation", "attempts", "engine_validation", "route_evidence",
                        "exploration", "route_validation", "route_result", "native_route", "route"):
                if key in value: visit(value[key], depth+1)
        elif isinstance(value, (list, tuple)):
            for item in value[:32]: visit(item, depth+1)
    visit(construction)
    plans = []
    for route in routes[:8]:
        supported=[s for s in route if s.get("operation") in ("summon","activate","search","special_summon") and s.get("card_ids")]
        steps=tuple((s['operation'],tuple(s['card_ids'])) for s in supported)
        descriptions=tuple(s.get('effect_description') for s in supported)
        if not any(d is not None for d in descriptions):descriptions=()
        if not steps: continue
        if any(c not in own_pool for _,codes in steps for c in codes): continue
        opening = tuple(goal.get("starting_conditions", {}).get("requires_opening_hand", ()))
        ident = digest([goal["card_id"], opening, steps,descriptions])
        objective = goal.get('effect_objective')
        bound = (objective['kind'], objective['effect_index'], objective['minimum']) if objective else ()
        plan = ComboPlan(ident, goal["card_id"], opening, steps, descriptions, goal.get('kind'), bound)
        if plan not in plans: plans.append(plan)
    return tuple(plans)


def response_catalog(rows):
    """Uncalibrated text-based response hypotheses; no card-ID dispatch.

    Text classification proposes possible threats, not availability, timing,
    costs or a proof that the particular effect can currently be activated.
    """
    result = {}
    for code, row in rows.items():
        desc = str(row.get("desc", "")).lower()
        threats = []
        if any(word in desc for word in ("无效", "無効", "negate")): threats.append("negate")
        if any(word in desc for word in ("破坏", "破壊", "destroy", "除外", "banish", "返回手", "return to the hand")):
            threats.append("remove")
        if threats: result[code] = tuple(threats)
    return result


@dataclass
class PlanMemory:
    observer: int | None = None
    duel: tuple | None = None
    turn: int | None = None
    progress: dict = field(default_factory=dict)
    goal: int | None = None
    selected: list = field(default_factory=list)
    pending: list = field(default_factory=list)
    seen_events: set = field(default_factory=set)
    known_hand: Counter = field(default_factory=Counter)
    possible_hand: set = field(default_factory=set)
    interruptions: int = 0
    normal_used: bool = False
    interruption_context: list = field(default_factory=list)
    summon_locks: set = field(default_factory=set)


@dataclass(frozen=True)
class _State:
    cards: tuple  # (card_id, zone, attack); OWN visible cards only
    cursors: tuple
    normal_used: bool = False
    enabled_search: bool = False
    unverified_retries: tuple = ()  # future projection uncertainty, NOT a rule prohibition
    limit_spends: tuple = ()  # (verified shared counter subject, hypothetical additional uses)
    uncertain_limit_subjects: tuple = ()
    material_events: tuple = ()  # (card_id, procedure, event_class), independent of resource zone
    unverified_material_effects: tuple = ()
    summon_locks: tuple = ()
    effect_events: tuple = ()  # (card, trigger event, reason)
    phase: str | None = None
    life_points: int | None = None
    overlay_hosts: tuple = ()  # (projected material index, projected host index)


@dataclass(frozen=True)
class _Projection:
    committed: _State  # resources already paid BEFORE the modeled response window
    resolved: _State   # hypothetical successful resolution/summon
    operation: str
    codes: tuple
    stage: str
    target_index: int | None = None
    paid_materials: tuple = ()
    limit_bindings: tuple = ()
    material_indices: tuple = ()
    material_kind: str | None = None
    effect_description: int | None = None


@dataclass(frozen=True)
class _Line:
    state: _State
    branches: tuple = ()

    def states(self):
        yield self.state
        for _, success, response in self.branches:
            yield from success.states()
            if response is not None:
                yield from response.states()


def _chance(success, response, probability):
    if not probability:
        return success
    if probability == 1.:
        return response
    if success is None or response is None:
        return None
    return tuple((1-probability)*a+probability*b for a, b in zip(success, response, strict=True))


def _estimate(line, value_of, *, resource_projection):
    stop = value_of(line.state)
    best, path = stop, []
    for step, success_line, response_line in line.branches:
        success, suffix = _estimate(success_line, value_of, resource_projection=resource_projection)
        response = _estimate(response_line, value_of, resource_projection=resource_projection)[0] if response_line else None
        if response_line is None and resource_projection:
            response = stop
        expected = _chance(success, response, step["response_probability"])
        if expected is not None and (best is None or expected[-1] > best[-1]):
            best, path = expected, [dict(step, success_value=None if success is None else success[-1],
                                        response_value=None if response is None else response[-1])] + suffix
    return best, path


def _projected_observation(obs, root, state):
    """Render just the seat-known resource changes; future menus and deck order are absent."""
    if state == root:
        return obs
    seat = obs.observer
    own = [c for c in obs.cards if c.controller == seat and c.card_id is not None]
    old_index = {card.ref: i for i, card in enumerate(own)}
    refs = [own[i].ref if i < len(own) else f"projected-{i}" for i in range(len(state.cards))]
    hosts = dict(state.overlay_hosts)
    cards = []

    def visible(i, previous=None):
        code, zone, _ = state.cards[i]
        if zone == "deck":
            return None
        if previous is not None and previous.zone == zone and (zone != "overlay" or i not in hosts):
            return previous
        if zone == "overlay" and i not in hosts:
            raise ContractError("unbound projected material host")
        visibility = "observer" if zone in ("hand", "extra", "banished") else "public"
        return CardView(refs[i], seat if previous is None else previous.owner, seat, zone, visibility,
                        code, attached_to=refs[hosts[i]] if zone == "overlay" else None)

    try:
        cards.extend(visible(old_index[c.ref], c) if c.ref in old_index else c for c in obs.cards)
        cards.extend(visible(i) for i in range(len(own), len(state.cards)) if state.cards[i][1] != "deck")
        cards = [c for c in cards if c is not None]
        attachments = Counter(c.attached_to for c in cards if c.zone == "overlay")
        # Encode each host before the materials referring to it.
        cards = [replace(c, material_count=attachments[c.ref]) if c.zone == "monster" and
                 (c.material_count is not None or c.ref in attachments) else c for c in cards]
        cards.sort(key=lambda c: c.zone == "overlay")
        hand, deck, lp = (list(values) for values in (obs.hand_counts, obs.deck_counts, obs.life_points))
        delta = Counter(z for _, z, _ in state.cards)
        delta.subtract(z for _, z, _ in root.cards)
        hand[seat] += delta["hand"]
        deck[seat] += delta["deck"]
        if state.life_points is not None:
            lp[seat] = state.life_points
        return replace(obs, cards=tuple(cards), hand_counts=tuple(hand), deck_counts=tuple(deck), life_points=tuple(lp))
    except ContractError:
        # A branch with an unresolved representation (e.g. an old host leaving
        # with no modeled material movement) is unavailable to the value head.
        return None


class DuelPlanner:
    def __init__(self, *, own_deck=(), plans=(), facts=None, responses=None, budget=None,effect_limit_bindings=(),effect_records=None,
                 response_likelihoods=None, fixed_response_probability=None, live_cb=False,
                 response_platform=VIRTUAL_CLIENT):
        self.inventory = Counter(own_deck)  # own unordered contents only
        self.plans = tuple(plans)
        if (len(self.plans) > 8 or any(not isinstance(p, ComboPlan) for p in self.plans) or
                len({p.plan_id for p in self.plans}) != len(self.plans)):
            raise ContractError("typed bounded own CB plans required")
        self.live_cb = LiveComboBinding(self.plans) if live_cb and self.plans else None
        self.facts = {c: {k: row[k] for k in ("type", "level", "attack", "defense") if k in row}
                      for c, row in (facts or {}).items()}
        self.responses, self.budget = dict(responses or {}), budget or PlanningBudget()
        if response_likelihoods is not None and not isinstance(response_likelihoods, ResponseLikelihoods):
            raise ContractError("planning requires fitted response likelihoods")
        self.response_likelihoods = response_likelihoods
        if response_platform not in (HEADLESS, RENDERED_CLIENT, VIRTUAL_CLIENT):
            raise ContractError("unknown observing client platform")
        self.response_platform = response_platform
        if (fixed_response_probability is not None and
                (type(fixed_response_probability) not in (int, float) or not 0 <= fixed_response_probability <= 1)):
            raise ContractError("fixed response probability must lie within [0,1]")
        self.fixed_response_probability = fixed_response_probability
        self.response_belief = None
        self._response_identity = None
        # Consume individual parsed effects, independently of the coarse model
        # vector. Explicit descriptions bind multi-effect cards; never infer an
        # effect number from its native string-table position.
        if effect_records is None:
            from .effect_mechanisms import MechanismCatalog
            public_rows={c:dict(row,id=c) for c,row in (facts or {}).items()}
            catalog=MechanismCatalog(SimpleNamespace(rows=public_rows,receipt={}))
            effect_records={c:catalog.effect_records(c) for c,row in public_rows.items() if row.get('desc')}
        self.effect_records={c:tuple(deepcopy(records)) for c,records in effect_records.items()}
        for c,records in self.effect_records.items():
            for record in records:
                if (record.get('card_id',c)!=c or ('text_sha256' in record and c in (facts or {}) and
                        'desc' in facts[c] and record['text_sha256']!=digest(facts[c]['desc']))):
                    raise ContractError('planning effect record public card/text binding differs')
        self.card_restrictions={c:tuple(r for e in records for r in e.get('card_restrictions',()))
                                for c,records in self.effect_records.items()}
        self.memory = PlanMemory()
        self.limits = EffectLimitTracker(effect_limit_bindings)
        for binding in self.limits.bindings:binding.assert_catalog(facts or {})
        self.last_receipt = None

    def _observe(self, request):
        obs, m = request.observation, self.memory
        identity = (request.context.run_id, request.duel_id)
        if m.duel != identity:
            self.memory = m = PlanMemory(observer=obs.observer, duel=identity, turn=obs.turn)
        if m.observer != obs.observer: raise ContractError("planner cannot mix player perspectives")
        self.limits.observe(request)
        if m.turn != obs.turn:
            m.turn = obs.turn; m.progress.clear(); m.pending.clear(); m.selected.clear(); m.goal = None
            m.normal_used = False
            m.summon_locks.clear()
        fresh = [e for e in obs.public_history if e.event_id not in m.seen_events]
        m.seen_events.update(e.event_id for e in fresh)
        for event in fresh:
            d = event.details
            if d is None: continue
            if event.kind=='activate' and d.message==70 and d.player==obs.observer:
                for code in event.card_ids:
                    record=self._effect_record(code,d.description)
                    if record:
                        m.summon_locks.update(r['kind'] for r in record.get('restrictions',())
                            if r.get('condition')=='effect_use' and r.get('duration')=='turn'
                            and r.get('kind') in ('cannot_normal_summon','extra_fusion_only'))
            if event.kind == "move" and len(d.locations) == 2:
                src, dst = d.locations
                if src.controller == 1-obs.observer and src.zone == "hand":
                    if event.card_ids:
                        for code in event.card_ids:
                            m.known_hand[code] = max(0, m.known_hand[code]-1); m.possible_hand.discard(code)
                    else:
                        # Anonymous hand exits break identity tracking. Preserve
                        # a possibility, never a false known-current identity.
                        m.possible_hand.update(c for c, n in m.known_hand.items() if n)
                        m.known_hand.clear()
                if dst.controller == 1-obs.observer and dst.zone == "hand":
                    m.known_hand.update(event.card_ids)
            if event.kind == "shuffle" and d.player == 1-obs.observer:
                m.known_hand.clear(); m.possible_hand.clear()
        current_hand = Counter(c.card_id for c in obs.cards if c.controller == 1-obs.observer and
                               c.zone == "hand" and c.card_id is not None)
        for code,n in current_hand.items(): m.known_hand[code] = max(n,m.known_hand[code])
        interrupted_submissions = set()
        for pending in list(m.pending):
            if pending not in m.pending: continue
            code = pending["codes"][0]
            own = [c for c in obs.cards if c.controller == obs.observer and c.card_id is not None]
            success = (pending["operation"] in ("summon", "special_summon") and
                       any(c.card_id == code and c.zone == "monster" for c in own))
            if pending["operation"] == "search":
                before = Counter(pending["hand_before"])
                after = Counter(c.card_id for c in own if c.zone == "hand")
                success = all(after[c] >= before[c]+n for c,n in Counter(pending["codes"]).items())
            for event in fresh:
                d = event.details
                if d is None: continue
                if d.message == 74:
                    pending.pop('link',None)
                if (event.kind == "activate" and d.message == 70 and code in event.card_ids and
                        d.player == obs.observer and pending.get('effect_description') is not None and
                        d.description == pending['effect_description']):
                    pending["link"] = d.link
                if pending.get("link") is not None and d.link == pending["link"]:
                    if d.message in (75, 76): pending["interruption_message"] = d.message
                    if d.message == 73 and pending["operation"] == "activate": success = "interruption_message" not in pending
            if (not success and request.prompt and request.prompt.message in (10,11) and
                    pending["operation"] in ("summon","special_summon")):
                pending["interruption_message"] = None  # unsuccessful observed attempt, reason unproved
            if "interruption_message" in pending:
                submission=pending.get('submission',(pending['plan'],pending['cursor']))
                first=submission not in interrupted_submissions
                interrupted_submissions.add(submission)
                m.interruptions += int(first)
                # Preserve distinct raw messages/effect descriptions for the
                # source-bound official rule table. No use/activation counter
                # or retry prohibition is inferred from an interruption alone.
                context={"native_message":pending["interruption_message"],
                    "operation":pending["operation"],"card_ids":list(pending["codes"]),
                    "effect_description":pending.get("effect_description"),"turn":obs.turn,
                    "count_rule_status":"explicit_binding_required", "retry_legality":"engine_legal_options",
                    "bound_counters":self.limits.view()}
                if first:m.interruption_context.append(context)
                m.interruption_context[:] = m.interruption_context[-8:]
                m.progress[pending["plan"]] = pending["cursor"]
                m.pending[:] = [p for p in m.pending if p["plan"] != pending["plan"] or p["cursor"] < pending["cursor"]]
                m.selected.clear(); m.goal = None
            elif success:
                m.progress[pending["plan"]] = max(m.progress.get(pending["plan"],0),pending["cursor"]+1)
                m.pending.remove(pending)
        if request.prompt and request.prompt.message in (10, 11):
            m.selected.clear()
        if obs.hand_counts[1-obs.observer] == 0:
            m.known_hand.clear(); m.possible_hand.clear()
        if self.live_cb is not None:
            self.live_cb.observe(request, self.limits.view())

    def _belief(self, request):
        obs, m = request.observation, self.memory
        other = 1-obs.observer
        hand_n = obs.hand_counts[other]
        visible = [c for c in obs.cards if c.controller == other and c.card_id is not None]
        known = set(c for c,n in m.known_hand.items() if n)
        known.update(c.card_id for c in visible if c.zone == "hand")
        field = {c.card_id for c in visible if c.zone in ("monster", "spell_trap")}
        # These are explicitly fixed, uncalibrated priors, not inferred exact
        # deck contents. Unknown identities are never manufactured.
        hidden_hand = max(0, hand_n-sum(m.known_hand.values()))
        hidden_sets = sum(c.controller == other and c.visibility == "hidden" and
                          c.zone in ("monster", "spell_trap") for c in obs.cards)
        unknown = 1-(.94**hidden_hand)*(.88**hidden_sets)
        identifiable = .65 if any(c in self.responses for c in known) else 0.
        field_risk = .45 if any(c in self.responses for c in field) else 0.
        possible = .2 if any(c in self.responses for c in m.possible_hand) else 0.
        risk = min(.92, 1-(1-unknown)*(1-identifiable)*(1-field_risk)*(1-possible))
        return {"known_revealed_in_hand": sorted(known), "possibly_still_in_hand": sorted(m.possible_hand-known),
                "visible_field": sorted(field), "unknown_hand_count": hidden_hand, "unknown_set_count": hidden_sets,
                "response_probability": risk, "probability_status": "uncalibrated-conservative-hypothesis",
                "response_kinds": sorted({r for c in known|field|m.possible_hand for r in self.responses.get(c, ())}),
                "unknown_response_kinds": ["negate", "remove"] if unknown else []}

    def _power(self, code):
        return max(0, self.facts.get(code, {}).get("attack", 0))/2000

    def _value(self, state):
        value = 0.
        for code, zone, attack in state.cards:
            value += (max(0, attack)/2000+.3 if zone == "monster" else
                      .2 if zone == "hand" else .06 if zone == "graveyard" else .03)
        for goal in {plan.goal_card for plan in self.plans}:
            if any(code == goal and zone == "monster" for code,zone,_ in state.cards): value += 2.5
        return value

    def _effect_record(self,code,description):
        records=self.effect_records.get(code,())
        exact=[e for e in records if e.get('effect_description') is not None and
               e['effect_description']==description]
        if len(exact)==1:return exact[0]
        if len(records)==1 and records[0].get('effect_description') is None:return records[0]
        return None

    def _pay_effect(self,state,code,record,*,root,entity_index):
        """Known payments/locks only; None means unmodeled, never illegal."""
        knowledge=record.get('knowledge',{})
        if knowledge.get('costs') not in ('observed','not_observed_in_recognized_activation'):
            return None
        if knowledge.get('restrictions') not in ('observed','not_observed_in_recognized_effect'):
            return None
        trigger=record.get('trigger',{})
        if not root:
            if (knowledge.get('activation_boundary')!='recognized' or
                    trigger.get('additional_conditions')!='none_in_recognized_activation_clause'):
                return None
            event=trigger.get('event')
            if event=='unconditional':pass
            elif event=='own_main_phase':
                if state.phase not in ('main1','main2'):return None
            elif not any(c==code and e==event and
                    (trigger.get('reason') in ('not_applicable','unknown',reason))
                    for c,e,reason in state.effect_events):return None
        cards=list(state.cards);paid=[];lp=state.life_points
        aliases={'grave':'graveyard','field':'monster'}
        for cost in record.get('costs',()):
            quantity=cost.get('quantity');origins=tuple(aliases.get(z,z) for z in cost.get('from_zones',()))
            if cost.get('owner')!='self' or type(quantity) is not int or quantity<1:
                return None
            if cost.get('kind')=='pay_lp':
                if lp is None or lp<=quantity:return None
                lp-=quantity;continue
            if cost.get('kind') not in ('send_grave','discard','banish'):return None
            selectors=cost.get('card_ids')
            self_cost=cost.get('subject')=='this_card'
            # Unknown selectors cannot turn into free or arbitrary fuel.
            generic_discard=re.fullmatch(r'(?:\u4e22\u5f03|\u820d\u5f03)\d+\u5f20\u624b\u5361',cost.get('source',''))
            if not self_cost and selectors is None and cost.get('selector')!='any' and not generic_discard:return None
            choices=[i for i,(c,z,_) in enumerate(cards) if z in origins and
                     (not self_cost or (i == entity_index if entity_index is not None else c == code)) and
                     (selectors is None or c in selectors)]
            if len(choices)<quantity:return None
            chosen=sorted(choices,key=lambda i:(self._power(cards[i][0]),i))[:quantity]
            for i in chosen:
                paid.append(cards[i][0]);cards[i]=(cards[i][0],'banished' if cost['kind']=='banish' else 'graveyard',cards[i][2])
        locks=list(state.summon_locks)
        for restriction in record.get('restrictions',()):
            kind=restriction.get('kind')
            if kind not in ('cannot_normal_summon','extra_fusion_only'):return None
            if restriction.get('condition')!='effect_use' or restriction.get('duration')!='turn':return None
            if not root and restriction.get('whole_turn') is None:return None
            if not root and restriction.get('whole_turn'):
                if kind=='cannot_normal_summon' and state.normal_used:return None
                if kind=='extra_fusion_only' and any(p not in ('fusion',) for _,p,_ in state.material_events):return None
            if kind not in locks:locks.append(kind)
        return replace(state,cards=tuple(cards),summon_locks=tuple(sorted(locks)),life_points=lp),tuple(paid)

    def _project(self, state, operation, codes, *, root=False, effect_description=None, entity_index=None):
        """Separate committed resources from hypothetical resolution benefits.

        None can mean unmodeled/unknown, not a ruling that a real action is
        illegal. Every newly offered root remains governed by the engine.
        """
        if not root and any(op == operation and cs == tuple(codes) and
                (description is None or effect_description is None or description == effect_description)
                for op,cs,description in state.unverified_retries):
            return None  # exact failed effect, or unresolved identity; await engine
        if not root and operation=='activate' and codes[0] in state.unverified_material_effects:
            return None  # GY presence alone does not establish the required material-trigger event
        bindings=self.limits.matching(codes[0],effect_description) if operation=='activate' else ()
        spends=dict(state.limit_spends)
        for b in bindings:
            remaining=self.limits.remaining(b)
            if b.subject_key in state.uncertain_limit_subjects:remaining=None
            if not root and remaining is None:return None  # incomplete bound counter, await engine
            if not root and remaining is not None and remaining-spends.get(b.subject_key,0)<=0:return None
        for subject in {b.subject_key for b in bindings if self.limits.remaining(b) is not None}:
            spends[subject]=spends.get(subject,0)+1
        with_counts=replace(state,limit_spends=tuple(sorted(spends.items())))
        effect=None;effect_paid=()
        if operation=='activate':
            effect=self._effect_record(codes[0],effect_description)
            if effect is None:return None
            payment=self._pay_effect(with_counts,codes[0],effect,root=root,entity_index=entity_index)
            if payment is None:return None
            with_counts,effect_paid=payment
        cards = list(with_counts.cards); used = state.normal_used
        def find(code, zones):
            return next((i for i,c in enumerate(cards) if c[0] == code and c[1] in zones), None)
        if operation == "search":
            if not root and not state.enabled_search: return None
            for code in codes:
                i = find(code, ("deck",))
                if i is None: return None
                cards[i] = (code, "hand", cards[i][2])
            resolved = replace(state, cards=tuple(cards), enabled_search=False,effect_events=())
            return _Projection(state,resolved,operation,tuple(codes),"effect_before_resolution")
        zones = (("hand",) if operation == "summon" else
                 ("extra", "hand", "graveyard") if operation == "special_summon" else
                 ("hand", "monster", "spell_trap", "graveyard", "banished"))
        i = find(codes[0], zones) if entity_index is None else entity_index
        if i is None: return None
        code, zone, attack = cards[i]
        if zone not in zones:
            return None
        if (not root and operation == "special_summon" and zone != "extra" and
                self.facts.get(code,{}).get("type",0)&(0x40|0x2000|0x800000|0x4000000)):
            return None  # revival procedure unmodeled; await a real legal window
        committed = with_counts; paid = (); chosen = (); material_kind=None
        resolved_events=state.material_events;stage = "response_timing_unknown"
        overlay_hosts = state.overlay_hosts
        if operation == "summon":
            if not root and 'cannot_normal_summon' in state.summon_locks:return None
            if not root and any(r.get('kind')=='cannot_normal_summon_this_card'
                                for r in self.card_restrictions.get(code,())):return None
            if used and not root: return None
            used = True
            committed = replace(with_counts,normal_used=True)
            stage = "summon_attempt_after_commitment"
            cards[i] = (code, "monster", attack)
        elif operation == "special_summon":
            if zone == "extra":
                materials = [j for j,c in enumerate(cards) if c[1] == "monster"]
                kind = self.facts.get(code, {}).get("type", 0)
                if not root and 'extra_fusion_only' in state.summon_locks and not kind&0x40:return None
                level = self.facts.get(code, {}).get("level", 0) & 255
                chosen = None
                # Bounded structural necessary conditions, not effect legality.
                for group in islice(combinations(materials, 2), 16):
                    facts = [self.facts.get(cards[j][0], {}) for j in group]
                    levels = [f.get("level", 0)&255 for f in facts]
                    if kind & 0x2000 and (sum(levels) != level or not any(f.get("type",0)&0x1000 for f in facts)): continue
                    if kind & 0x800000 and any(n != level for n in levels): continue
                    chosen = group; break
                if chosen is None: return None
                material_kind=('xyz' if kind&0x800000 else 'synchro' if kind&0x2000 else
                               'link' if kind&0x4000000 else 'fusion' if kind&0x40 else 'unknown')
                for j in chosen: cards[j] = (cards[j][0],"overlay" if material_kind=='xyz' else "graveyard",cards[j][2])
                if material_kind == "xyz":
                    overlay_hosts = tuple(sorted(dict(overlay_hosts + tuple((j, i) for j in chosen)).items()))
                paid = tuple(cards[j][0] for j in chosen)
                attempt_events=tuple((c,material_kind,'committed_for_summon_attempt') for c in paid)
                resolved_events=state.material_events+tuple((c,material_kind,'successful_summon_material_use') for c in paid)
                # Only the currently modeled Synchro/Xyz procedure has a
                # pre-attempt material commitment. Effect-driven Fusion/other
                # procedures need explicit timing knowledge; do not guess it.
                if kind & (0x2000|0x800000):
                    committed = replace(with_counts,cards=tuple(cards),material_events=state.material_events+attempt_events)
                    stage = "summon_attempt_after_material_commitment"
                else: stage = "material_timing_unknown"
            cards[i] = (code, "monster", attack)
        elif operation == "activate":
            stage = "effect_before_resolution"
            # This remains only a successful-resolution placeholder. Being a
            # spell is NOT evidence that its activation cost was paid to GY.
            if zone == "hand" and self.facts.get(code, {}).get("type", 0)&2:
                cards[i] = (code, "graveyard", attack)
        effect_events=()
        if operation in ('summon','special_summon'):
            effect_events+=((code,'normal_or_special_summon','not_applicable'),)
            if operation=='special_summon':effect_events+=((code,'special_summon','not_applicable'),)
        resolved = replace(with_counts,cards=tuple(cards),normal_used=used,
                           enabled_search=bool(effect and any(o.get('kind')=='search_or_recover' for o in effect.get('operations',()))),
                           material_events=resolved_events,effect_events=effect_events,overlay_hosts=overlay_hosts)
        if operation=='activate':paid=effect_paid
        return _Projection(committed,resolved,operation,tuple(codes),stage,i,paid,bindings,tuple(chosen),material_kind,effect_description)

    def _failure(self, projection,*,interruption=None):
        """Keep paid resources; discard only benefits absent at this stage."""
        if projection.stage in ("response_timing_unknown","material_timing_unknown"):
            return None  # no invented refund OR payment; recovery needs the engine
        committed = projection.committed
        cards = list(committed.cards)
        if projection.stage in ("summon_attempt_after_commitment","summon_attempt_after_material_commitment"):
            i = projection.target_index
            cards[i] = (cards[i][0],"graveyard",cards[i][2])
        material_events=committed.material_events
        if projection.material_kind=='xyz':
            # FAQ11269: materials already became Xyz materials; on failure
            # they go to GY from that material state, not back to the field.
            for j in projection.material_indices:cards[j]=(cards[j][0],'graveyard',cards[j][2])
            material_events+=tuple((c,'xyz','sent_to_gy_from_material_after_failed_summon') for c in projection.paid_materials)
        retry = (projection.operation,projection.codes,projection.effect_description)
        spends=dict(committed.limit_spends);uncertain=set(committed.uncertain_limit_subjects)
        seen_subjects=set()
        for b in projection.limit_bindings:
            if b.subject_key in seen_subjects:continue
            seen_subjects.add(b.subject_key)
            rule=RULES[b.rule_id]
            if interruption in ('activation_negated','effect_negated'):
                counted=rule[interruption]
            else:
                flags=(rule['activation_negated'],rule['effect_negated'])
                counted=True if flags==(True,True) else None
            if counted is False:spends[b.subject_key]=max(0,spends.get(b.subject_key,0)-1)
            elif counted is None:uncertain.add(b.subject_key)
        return replace(committed,cards=tuple(cards),enabled_search=False,
                       unverified_retries=committed.unverified_retries+(retry,),
                       limit_spends=tuple(sorted(spends.items())),uncertain_limit_subjects=tuple(sorted(uncertain)),
                       material_events=material_events,
                       unverified_material_effects=committed.unverified_material_effects+
                           (projection.paid_materials if projection.material_kind is not None else ()))

    def _continuation(self, state, depth, risk):
        if depth == 0 or self._exhausted():
            return _Line(state)
        branches = []
        seen=set()
        for n, plan in enumerate(self.plans):
            cursor = state.cursors[n]
            if cursor >= len(plan.steps): continue
            operation, codes = plan.steps[cursor]
            description=plan.effect_descriptions[cursor] if plan.effect_descriptions else None
            projection = self._project(state,operation,codes,effect_description=description)
            if projection is None or self._exhausted(): continue
            cursors = list(state.cursors)
            for matched in self._matches(operation,codes,state,effect_description=description):
                cursors[matched] += 1
            projected = replace(projection.resolved, cursors=tuple(cursors))
            # Include both outcome states, exact effect and all cursors. Equal
            # prefixes share a node; distinct costs/counters/timings do not.
            key=(replace(projection,resolved=projected),tuple(cursors))
            if key in seen:continue
            seen.add(key);self._nodes += 1
            good = self._continuation(projected, depth-1, risk)
            p = risk if operation in ("activate", "summon", "special_summon") else 0.
            bad = None
            if p and not self._exhausted():
                self._nodes += 1
                failed = self._failure(projection)
                if failed is not None:
                    bad = self._continuation(failed, depth-1, 0.)
            step = {"plan": plan.plan_id, "operation": operation, "card_ids": list(codes),
                    "effect_description": description, "response_probability": p,
                    "response_stage": projection.stage, "committed_materials": list(projection.paid_materials)
                    if projection.stage == "summon_attempt_after_material_commitment" else [],
                    "retry_rule_status": "unknown_requires_engine"}
            branches.append((step, good, bad))
        return _Line(state, tuple(branches))

    def _exhausted(self):
        return self._nodes >= self._root_limit or time.perf_counter() >= self._deadline

    def _cursors(self, request):
        if self.live_cb is not None:
            return self.live_cb.live_cursors
        m = self.memory
        result = []
        own = Counter((c.card_id,c.zone) for c in request.observation.cards if c.controller == request.observation.observer)
        for plan in self.plans:
            cursor = max([m.progress.get(plan.plan_id,0)]+[p["cursor"]+1 for p in m.pending if p["plan"] == plan.plan_id])
            # An already established board can enter a suffix without requiring
            # the original opening again. Activation success is never inferred
            # merely from a card's presence in the graveyard.
            while cursor < len(plan.steps):
                op,codes = plan.steps[cursor]
                if op in ("summon","special_summon") and all(own[(c,"monster")] >= n for c,n in Counter(codes).items()): cursor += 1
                else: break
            result.append(cursor)
        return tuple(result)

    def _operation(self, request, action):
        return public_operation(request,action)

    def _materials(self, request, action, ids):
        """Conditional compatibility using the retained target AND prior picks."""
        m = self.memory
        if m.goal is None: return 0.
        codes = [ids[r] for r in action.card_refs if r in ids]
        picked = list(m.selected)
        removing = action.details and action.details.operation == "remove"
        if removing:
            for code in codes:
                if code in picked: picked.remove(code)
        elif action.kind == "select": picked.extend(codes)
        if action.details and action.details.operation == "finish":
            return .5 if picked else 0.
        goal = self.facts.get(m.goal,{})
        levels = [self.facts.get(c,{}).get("level",0)&255 for c in picked]
        target = goal.get("level",0)&255
        if goal.get("type",0)&0x2000 and target:
            if sum(levels)>target: return -1.
            tuner = any(self.facts.get(c,{}).get("type",0)&0x1000 for c in picked)
            possible = {(sum(levels),bool(tuner))}
            refs = set(r for a in request.actions if not (a.details and a.details.operation=="remove") for r in a.card_refs)
            remaining = Counter(ids[r] for r in refs if r in ids)-Counter(codes)
            for code in list(remaining.elements())[:16]:
                f = self.facts.get(code,{})
                possible |= {(n+(f.get("level",0)&255),t or bool(f.get("type",0)&0x1000)) for n,t in possible
                             if n+(f.get("level",0)&255)<=target}
                possible = set(sorted(possible)[:128])
            return .5 if (target,True) in possible else -.5
        if goal.get("type",0)&0x800000 and target:
            return .4 if all(n==target for n in levels) else -.4
        return 0.  # unknown Fusion/Link material text stays with the neural head

    @staticmethod
    def _step_matches(plan,cursor,operation,codes,effect_description=None):
        if cursor >= len(plan.steps):return False
        op,expected=plan.steps[cursor]
        description=plan.effect_descriptions[cursor] if plan.effect_descriptions else None
        return (op == operation and Counter(expected) == Counter(codes) and
                (operation != 'activate' or description is None or description == effect_description))

    def _matches(self, operation, codes, state, *, effect_description=None):
        return [n for n,p in enumerate(self.plans)
                if self._step_matches(p,state.cursors[n],operation,codes,effect_description)]

    def _root_matches(self, request, action, codes, state):
        if self.live_cb is not None:
            return [index for index, _ in self.live_cb.by_action.get(action.action_id, ())]
        return self._matches(self._operation(request, action), codes, state,
                             effect_description=None if action.details is None else action.details.description)

    def observe_responses(self, request, response_windows):
        obs = request.observation
        if self.response_likelihoods is not None:
            identity = (request.context.run_id, request.duel_id, obs.observer)
            if identity != self._response_identity:
                self._response_identity = identity
                self.response_belief = ResponseBelief(self.response_likelihoods, obs.observer)
            for window in response_windows:
                if window.context.platform != self.response_platform or window.turn > obs.turn:
                    raise ContractError("response evidence is outside the active client or public turn")
                self.response_belief.observe(window)
        elif response_windows:
            raise ContractError("response windows require the observing seat's likelihood model")

    def evaluate(self, request, neural_logits, *, response_windows=(), leaf_evaluator=None, deadline=None):
        import torch
        if not isinstance(request, DecisionRequest): raise ContractError("validated player request required")
        if request.context.seed is not None: raise ContractError("controller duel seeds cannot enter planning")
        if neural_logits.ndim != 1 or len(neural_logits) != len(request.actions): raise ContractError("complete root logits required")
        started = time.perf_counter()
        self._nodes = 0; self._deadline = started + self.budget.seconds
        if deadline is not None:
            self._deadline = min(self._deadline, deadline)
        complete_by = self._deadline
        resource_projection = leaf_evaluator is None
        if not resource_projection:
            # Reserve half of the available window for the single outcome batch.
            self._deadline = (started + complete_by) / 2
        self._root_limit = self.budget.nodes
        self._observe(request)
        self.observe_responses(request, response_windows)
        obs, m = request.observation, self.memory
        visible = {c.ref: c for c in obs.cards}
        ids = {r:c.card_id for r,c in visible.items() if c.card_id is not None}
        ids.update({c.ref:c.card_id for c in request.search_choices})
        ids.update({c.ref:c.card_id for c in request.selection_choices if c.card_id is not None})
        owned = [c for c in obs.cards if c.controller == obs.observer and c.card_id is not None]
        own_indices = {c.ref: i for i, c in enumerate(owned)}
        cards = [(c.card_id,c.zone,c.attack if c.attack is not None else self.facts.get(c.card_id,{}).get("attack",0))
                 for c in owned]
        counts = Counter(c for c,_,_ in cards)
        for code,n in (self.inventory-counts).items(): cards.extend([(code,"deck",self.facts.get(code,{}).get("attack",0))]*n)
        state = _State(tuple(cards), self._cursors(request),normal_used=m.normal_used,phase=obs.phase,
                       summon_locks=tuple(sorted(m.summon_locks)),life_points=obs.life_points[obs.observer])
        belief = self._belief(request); fixed_risk = belief["response_probability"]
        if self.fixed_response_probability is not None:
            fixed_risk = self.fixed_response_probability
            belief.update(response_probability=fixed_risk, probability_status="declared_fixed_probability")
        if self.response_belief is not None:
            belief.update(probability_status="window_conditioned_bayesian", fixed_response_probability=fixed_risk,
                          response_probability=None, window_estimates={})
        values = neural_logits.detach().cpu().tolist()
        def rank(i):
            a = request.actions[i]; codes = tuple(ids[r] for r in a.card_refs if r in ids)
            matches = self._root_matches(request, a, codes, state)
            return values[i]+(2. if matches else 0.)
        # Keep a neural shortlist plus CB-compatible roots found within the
        # SAME time budget. Large declaration/selection windows cannot turn a
        # Python ranking pass into an unbounded search.
        pool = set(torch.topk(neural_logits.detach().cpu(),min(self.budget.roots,len(values))).indices.tolist())
        scanned = 0
        if self.plans:
            for i,a in enumerate(request.actions):
                if scanned >= 1024 or time.perf_counter() >= self._deadline: break
                scanned += 1
                codes = tuple(ids[r] for r in a.card_refs if r in ids)
                if self._root_matches(request, a, codes, state): pool.add(i)
        roots = sorted(pool,key=lambda i:(-rank(i),i))[:self.budget.roots]
        root = _Line(state)
        candidates = []
        for i in roots:
            if self._nodes >= self.budget.nodes or time.perf_counter() >= self._deadline: break
            self._root_limit = min(self.budget.nodes,self._nodes+max(1,self.budget.nodes//len(roots)))
            self._nodes += 1
            a = request.actions[i]; codes = tuple(ids[r] for r in a.card_refs if r in ids)
            operation = self._operation(request,a)
            risk = fixed_risk
            if self.response_belief is not None and operation in OPERATIONS:
                if operation not in belief["window_estimates"]:
                    ctx = context_for(request, self.response_platform, operation)
                    belief["window_estimates"][operation] = self.response_belief.probability(ctx, obs.turn)
                risk = belief["window_estimates"][operation]["probability"]
            description=None if a.details is None else a.details.description
            entity_index = own_indices.get(a.card_refs[0]) if a.card_refs else None
            projection = (self._project(state, operation, codes, root=True, effect_description=description,
                                        entity_index=entity_index)
                          if codes and operation in ("summon", "special_summon", "activate", "search") else None)
            matching = self._root_matches(request, a, codes, state)
            if operation == "activate" and not matching:
                # Unsupported effect semantics retain the neural prior. A cost
                # without its unknown benefit would systematically suppress it.
                projection = None
            projected = projection.resolved if projection is not None else state
            for n in matching if projection is not None else ():
                cursors = list(projected.cursors); cursors[n] += 1
                projected = replace(projected,cursors=tuple(cursors))
            good_line = self._continuation(projected, self.budget.depth-1, risk) if projected is not state else root
            p = risk if projected is not state and codes and operation in ("summon","special_summon","activate") else 0.
            bad_line = None
            response_status = "not_evaluated"
            if p and projection is not None and not self._exhausted():
                self._nodes += 1
                failed = self._failure(projection)
                response_status = "unknown_requires_engine" if failed is None else "stage_conditioned_resource_projection"
                if failed is not None:
                    bad_line = self._continuation(failed, self.budget.depth-1, 0.)
            candidates.append((i, operation, codes, risk, description, projection, good_line, bad_line, p, response_status))

        projection_exhausted = self._exhausted()
        self._deadline = complete_by
        observation_count = 0
        if resource_projection:
            def value_of(s):
                return (self._value(s),)
        else:
            projected_states = {state: obs}
            for _, _, _, _, _, projection, success, response, _, _ in candidates:
                if projection is not None:
                    for line in (success, response):
                        if line is None:
                            continue
                        for leaf in line.states():
                            if leaf not in projected_states:
                                projected_states[leaf] = _projected_observation(obs, state, leaf)
            # Several legal paths can reach the same observation with different
            # future eligibility. Keep their nodes, share the head evaluation.
            indices, lookup = {}, {}
            for leaf, observation in projected_states.items():
                if observation is not None:
                    key = (observation.cards, observation.hand_counts, observation.deck_counts, observation.life_points)
                    lookup[leaf] = indices.setdefault(key, (len(indices), observation))[0]
            estimates = {}
            if len(projected_states) > 1 and time.perf_counter() < complete_by:
                batch = tuple(observation for _, observation in indices.values())
                outcomes = leaf_evaluator(batch)
                if (len(outcomes) != len(batch) or any(len(row) != 3 or
                        any(not math.isfinite(x) or not 0. <= x <= 1. for x in row) or
                        abs(sum(row)-1.) > 1e-5 for row in outcomes)):
                    raise ContractError("the outcome model must return loss/draw/win for every projected observation")
                observation_count = len(batch)
                if time.perf_counter() < complete_by:
                    estimates = {leaf: outcomes[index] for leaf, index in lookup.items()}
            value_of = estimates.get

        baseline = value_of(state)
        scores, branches = {}, []
        evaluated_roots = 0
        for i, operation, codes, risk, description, projection, good_line, bad_line, p, response_status in candidates:
            a = request.actions[i]
            good, path = _estimate(good_line, value_of, resource_projection=resource_projection)
            if bad_line is None:
                bad, recovery = (baseline if resource_projection else None), []
            else:
                bad, recovery = _estimate(bad_line, value_of, resource_projection=resource_projection)
            estimate = _chance(good, bad, p)
            evaluated = baseline is not None and estimate is not None and (resource_projection or projection is not None)
            evaluated_roots += int(evaluated)
            value = estimate[-1]-baseline[-1] if evaluated else 0.
            combat = []
            if resource_projection and operation == "attack" and a.card_refs:
                attacker = visible.get(a.card_refs[0]); target = visible.get(a.card_refs[1]) if len(a.card_refs)>1 else None
                attack = max(0,attacker.attack or 0) if attacker else 0
                defending = bool(target and (target.position or 0)&10)
                unknown = target is not None and target.card_id is None
                cases = ((0,.2),(2000,.5),(3000,.3)) if unknown else ((max(0,(target.defense if defending else target.attack) or 0) if target else 0,1.),)
                for defense,probability in cases:
                    damage = 0 if defending else max(0,attack-defense)
                    gain = damage/4000+(2 if damage >= obs.life_points[1-obs.observer] else 0)
                    if target and not defending and defense >= attack: gain -= attack/2000+.3
                    if target and attack>defense: gain += .2
                    combat.append({"defending_stat":defense,"probability":probability,
                                   "gain":gain,"status":"unknown-stat-prior" if unknown else "visible-stat-projection"})
                    value += (1-risk)*probability*gain
            if resource_projection and request.prompt and request.prompt.message in (15,20,23,26) and operation == "select":
                # Keep the chosen goal and materials through incremental windows;
                # rank legal alternatives by opportunity cost of remaining fuel.
                reserved = set(c for plan in self.plans for op,cs in plan.steps[state.cursors[self.plans.index(plan)]:] for c in cs if op != "special_summon")
                value -= sum(self._power(c)*.15 + (.45 if c in reserved else 0.) for c in codes)
                if m.goal in codes: value += 2.
                if a.details and a.details.operation == "remove": value -= .6
            if resource_projection and not request.search_choices and request.prompt and request.prompt.message in (15,20,23,26):
                value += self._materials(request,a,ids)
            if resource_projection and a.details and a.details.operation == "shuffle": value -= 2.
            scores[i] = 4*math.tanh(value*self.budget.strength/4)
            branches.append({"action_index":i,"projected_gain":value,
                             "success_value":None if good is None else good[-1],
                             "response_value":None if bad is None else bad[-1],
                             "outcome_loss_draw_win":estimate if not resource_projection and evaluated else None,
                             "effect_description":description,
                             "effect_projection_status":('unknown_costs_conditions_or_restrictions' if
                                 operation=='activate' and projection is None else 'conditional'),
                             "response_probability":p,"continuation":path,"recovery":recovery,"combat":combat,
                             "response_stage":None if projection is None else projection.stage,
                             "response_status":response_status,
                             "committed_materials":list(projection.paid_materials) if projection is not None and
                                 projection.stage == "summon_attempt_after_material_commitment" else [],
                             "retry_rule_status":"unknown_requires_engine"})
        # Unexpanded leaves retain the neural prior. ALL legal actions keep
        # finite mass; the tree budget is not an action mask.
        bias = [scores.get(i,0.) for i in range(len(request.actions))]
        receipt = {"version":VERSION,"request_sha256":request_digest(request),"bias":bias,
            "plans_sha256":digest([asdict(p) for p in self.plans]),"goal":m.goal,"progress":dict(m.progress),
            "selected_materials":list(m.selected),"interruptions":m.interruptions,"belief":belief,
            "interruption_context":list(m.interruption_context),
            "interruption_rules":{"status":"exact_bindings_only",
                "use_vs_activation_counts_inferred":False,"root_legality":"engine_provided",
                "counter_queries":self.limits.view(),"reference_library":library_reference(),
                "standard_named_card_activation_limit":"pending_direct_official_evidence"},
            "projection_revision":4,
            "nodes":self._nodes,"node_limit":self.budget.nodes,"depth_limit":self.budget.depth,
            "cb_roots_scanned":scanned,"cb_scan_limit":1024,
            "root_count":len(branches),"evaluated_roots":evaluated_roots,"outcome_observations":observation_count,
            "budget_exhausted":projection_exhausted or time.perf_counter() >= self._deadline,"branches":branches,
            "projection_status":"conditional-approximate-not-core-verified",
            "starting_conditions":{p.plan_id:{"required":list(p.opening),
                "currently_in_hand": all(Counter(c for c,z,_ in cards if z == "hand")[c]>=n for c,n in Counter(p.opening).items())}
                for p in self.plans}}
        if not resource_projection:
            receipt["baseline_loss_draw_win"] = baseline
        self.last_receipt = receipt
        return neural_logits + neural_logits.new_tensor(bias), receipt

    def accepted(self, request, action):
        """Called only AFTER actual engine.submit returned successfully."""
        if self.live_cb is not None:
            self.live_cb.accepted(request, action)
        ids = {c.ref:c.card_id for c in request.observation.cards if c.card_id is not None}
        ids.update({c.ref:c.card_id for c in request.search_choices})
        ids.update({c.ref:c.card_id for c in request.selection_choices if c.card_id is not None})
        codes = tuple(ids[r] for r in action.card_refs if r in ids)
        m = self.memory
        if action.kind == "summon": m.normal_used = True
        extra_goal = (action.kind == "select" and len(codes)==1 and any(c.ref in action.card_refs and
                      c.zone == "extra" and c.controller == request.observation.observer
                      for c in (*request.observation.cards,*request.selection_choices)))
        if extra_goal:
            m.goal = codes[0]; m.selected.clear()
        if not extra_goal and not request.search_choices and request.prompt and request.prompt.message in (15,20,23,26):
            if action.details and action.details.operation == "remove":
                for code in codes:
                    if code in m.selected: m.selected.remove(code)
            elif action.kind == "select": m.selected.extend(codes)
        if action.kind == "special_summon" and codes: m.goal = codes[0]
        operation = self._operation(request,action)
        description=None if action.details is None else action.details.description
        matched=[(p,c) for p,c in zip(self.plans,self._cursors(request))
                 if self._step_matches(p,c,operation,codes,description)]
        if matched and m.goal not in {p.goal_card for p,_ in matched}:m.goal=matched[0][0].goal_card
        for plan,cursor in matched:
            m.pending.append({"plan":plan.plan_id,"cursor":cursor,"operation":operation,"codes":codes,
                "effect_description":description,"submission":(request.decision_id,action.action_id),
                "hand_before":[c.card_id for c in request.observation.cards if c.controller == request.observation.observer and c.zone == "hand"]})


def replay_planning_bias(logits, steps):
    import torch
    """Replay the SAME conditional behavior policy in base and LoRA PPO."""
    offsets = torch.zeros_like(logits)
    for i,step in enumerate(steps):
        receipt = step.get("planning")
        if receipt is None: continue  # historical unplanned episodes
        req = step["request"]; bias = receipt.get("bias")
        if (receipt.get("version") != VERSION or receipt.get("request_sha256") != request_digest(req) or
                not isinstance(bias,list) or len(bias) != len(req.actions) or
                any(type(x) not in (int,float) or not math.isfinite(x) or abs(x)>4 for x in bias)):
            raise ContractError("planning behavior receipt differs from this player request")
        offsets[i,:len(bias)] = logits.new_tensor(bias)
    return logits+offsets
