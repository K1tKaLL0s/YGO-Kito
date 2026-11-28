"""Rebind construction CB segments to live legal actions and observed settlement."""

from collections import Counter
from dataclasses import asdict, dataclass, field

from .build_contracts import digest
from .contracts import DecisionRequest
from .duel_usage import REASON_COST, REASON_MATERIAL
from .native_protocol import public_operation
from .validation import ContractError


@dataclass
class _Attempt:
    index: int
    operation: str
    codes: tuple
    refs: tuple
    description: int | None
    hand: dict
    link: int | None = None
    summon_message: int | None = None


@dataclass
class _Route:
    cursor: int = 0
    attempt: _Attempt | None = None
    interruption: dict | None = None
    settled: list = field(default_factory=list)
    compromise: dict | None = None


class LiveComboBinding:
    """Seat-local ledger. Plan steps describe required actions; events prove progress."""
    def __init__(self, plans):
        self.plans = tuple(plans)
        self.routes = [_Route() for _ in self.plans]
        self.identity = None
        self.turn = None
        self.seen_events = set()
        self.commitments = []
        self.receipts = {}
        self.by_action = {}
        self.current_window = None
        self.live_cursors = tuple(0 for _ in self.plans)

    def _check(self, request):
        if not isinstance(request, DecisionRequest) or request.context.seed is not None:
            raise ContractError("CB binding requires a legal player request")
        identity = (request.context.run_id, request.duel_id, request.observation.observer)
        if self.identity is None:
            self.identity = identity
        elif self.identity != identity:
            raise ContractError("CB binding cannot move between games or seats")

    def _settle(self, route, event_id):
        attempt = route.attempt
        route.cursor = attempt.index + 1
        route.settled.append({"step": attempt.index, "event": event_id, "refs_at_submission": list(attempt.refs),
                              "operation": attempt.operation, "card_ids": list(attempt.codes)})
        route.attempt = None
        route.interruption = route.compromise = None

    def _events(self, events, seat):
        for event in events:
            d = event.details
            if d is None:
                continue
            if d.message == 50 and d.reason is not None and d.reason & (REASON_COST | REASON_MATERIAL):
                if len(d.locations) == 2 and d.locations[0].controller == seat:
                    self.commitments.append({"event": event.event_id, "reason": d.reason,
                                             "card_ids": list(event.card_ids), "from_zone": d.locations[0].zone,
                                             "to_zone": d.locations[1].zone})
            for route in self.routes:
                attempt = route.attempt
                if attempt is None:
                    continue
                if attempt.operation == "activate":
                    if (d.message == 70 and d.player == seat and attempt.codes[0] in event.card_ids and
                            attempt.link is None and d.description == attempt.description):
                        attempt.link = d.link
                    if attempt.link is not None and d.link == attempt.link:
                        if d.message in (75, 76):
                            route.interruption = {"step": attempt.index, "event": event.event_id, "message": d.message,
                                                  "activated_card": attempt.codes[0], "description": attempt.description}
                            route.attempt = None
                        elif d.message == 73:
                            self._settle(route, event.event_id)
                elif attempt.operation in ("summon", "special_summon"):
                    starts = (60, 64) if attempt.operation == "summon" else (62,)
                    if d.message in starts and d.player == seat and attempt.codes[0] in event.card_ids:
                        attempt.summon_message = d.message
                    if attempt.summon_message is not None and d.message == attempt.summon_message + 1:
                        self._settle(route, event.event_id)
                if d.message == 74 and route.attempt is not None and attempt.operation == "activate" and attempt.link is not None:
                    # A finished chain without matching settlement proves no product.
                    route.attempt = None

    def observe(self, request, counters=()):
        self._check(request)
        obs = request.observation
        first = self.turn is None
        fresh = [event for event in obs.public_history if event.event_id not in self.seen_events]
        self.seen_events.update(event.event_id for event in fresh)
        self._events(fresh, obs.observer)
        if self.turn is not None and self.turn != obs.turn:
            for route in self.routes:
                route.cursor = 0
                route.attempt = None
                route.interruption = route.compromise = None
                route.settled.clear()
        self.turn = obs.turn
        hand = Counter(card.card_id for card in obs.cards if card.owner == obs.observer and card.zone == "hand"
                       and card.card_id is not None)
        for route in self.routes:
            attempt = route.attempt
            if attempt is None:
                continue
            if attempt.operation == "search" and all(hand[c] >= attempt.hand.get(c, 0) + n for c, n in Counter(attempt.codes).items()):
                self._settle(route, fresh[-1].event_id if fresh else request.decision_id)
            elif request.prompt is not None and request.prompt.message in (10, 11) and attempt.operation in ("summon", "special_summon"):
                if attempt.summon_message is not None:
                    route.interruption = {"step": attempt.index, "event": request.decision_id, "message": None,
                                          "activated_card": attempt.codes[0], "description": None}
                route.attempt = None

        own = {card.ref: card.card_id for card in obs.cards if card.owner == obs.observer and card.card_id is not None}
        own.update({card.ref: card.card_id for card in request.search_choices})
        own.update({card.ref: card.card_id for card in request.selection_choices
                    if card.owner == obs.observer and card.card_id is not None})
        actions = []
        for action in request.actions:
            codes = tuple(own[ref] for ref in action.card_refs if ref in own)
            if codes and len(codes) == len(action.card_refs):
                actions.append((action, public_operation(request, action), codes,
                                action.details.description if action.details is not None else None))
        self.current_window = request.decision_id
        self.by_action = {}
        cursors = []
        for i, (plan, route) in enumerate(zip(self.plans, self.routes, strict=True)):
            available = []
            cursor = route.cursor
            if route.attempt is None:
                for index in range(cursor, len(plan.steps)):
                    op, expected = plan.steps[index]
                    description = plan.effect_descriptions[index] if plan.effect_descriptions else None
                    candidates = [(a, ids, desc) for a, operation, ids, desc in actions if op == operation
                                  and Counter(ids) == Counter(expected) and (description is None or description == desc)]
                    if op == "activate" and description is None and len({d for _, _, d in candidates}) > 1:
                        continue
                    if candidates:
                        cursor = index
                        for action, ids, desc in candidates:
                            self.by_action.setdefault(action.action_id, []).append((i, index))
                            available.append({"action": action.action_id, "refs": list(action.card_refs), "cards": list(ids),
                                              "effect_description": desc})
                        break
            cursors.append(cursor)
            if available or route.cursor == len(plan.steps):
                status = "reachable"
            elif route.interruption and route.compromise:
                status = "blocked_compromise"
            else:
                status = "pending"
            receipt = {"plan_id": plan.plan_id, "goal_card": plan.goal_card, "status": status, "turn": obs.turn,
                       "scope": "observed_steps_and_current_legal_menu", "next_step": route.cursor,
                       "bound_step": cursor if available else None, "bindings": available,
                       "settled": list(route.settled), "interruption": route.interruption, "compromise": route.compromise,
                       "paid": list(self.commitments[-16:]), "shared_counts": list(counters)}
            if first or available or route.settled or route.interruption or route.compromise:
                key = digest([self.identity, request.context.to_dict()["versions"], receipt])
                self.receipts.setdefault(key, dict(receipt, receipt_sha256=key))
        self.live_cursors = tuple(cursors)

    def accepted(self, request, action):
        self._check(request)
        if self.current_window != request.decision_id or action not in request.actions:
            raise ContractError("accepted CB action must belong to the current legal menu")
        obs = request.observation
        hand = Counter(c.card_id for c in obs.cards if c.owner == obs.observer and c.zone == "hand" and c.card_id is not None)
        bindings = self.by_action.get(action.action_id, ())
        selected = {route for route, _ in bindings}
        description = action.details.description if action.details is not None else None
        for route_index, index in bindings:
            plan, route = self.plans[route_index], self.routes[route_index]
            op, codes = plan.steps[index]
            route.attempt = _Attempt(index, op, codes, action.card_refs, description, dict(hand))
        operation = public_operation(request, action)
        if not action.card_refs or operation not in ("activate", "summon", "special_summon", "set", "attack"):
            return
        for route_index, route in enumerate(self.routes):
            if (route_index not in selected and route.interruption is not None
                    and not any(route_index == i for matches in self.by_action.values() for i, _ in matches)):
                route.compromise = {"action": action.action_id, "kind": operation, "refs": list(action.card_refs),
                                    "decision": request.decision_id}

    def finish(self, observation):
        if self.identity is None or observation.observer != self.identity[-1]:
            raise ContractError("terminal CB evidence must come from the same observing seat")
        fresh = [event for event in observation.public_history if event.event_id not in self.seen_events]
        self.seen_events.update(event.event_id for event in fresh)
        self._events(fresh, observation.observer)

    def result(self):
        rows = list(self.receipts.values())
        return {"receipts": rows, "paid_commitments": list(self.commitments),
                "settled_at_boundary": [dict(plan_id=p.plan_id, steps=list(r.settled), interruption=r.interruption)
                                        for p, r in zip(self.plans, self.routes, strict=True)],
                "status_counts": dict(Counter(r["status"] for r in rows))}

    def binding(self):
        return {"routes": [asdict(route) for route in self.routes], "by_action": self.by_action,
                "paid_events": [item["event"] for item in self.commitments]}
