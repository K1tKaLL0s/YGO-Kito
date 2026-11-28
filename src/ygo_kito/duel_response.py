"""Fit and update response scenarios from one seat's observed windows."""

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from math import comb, fsum

from .contracts import DecisionRequest
from .validation import ContractError, integer, member, text


TIMINGS = ("waiting_shown", "pause", "not_shown", "not_collected")
OPERATIONS = ("activate", "summon", "special_summon", "attack", "advance_phase")


@dataclass(frozen=True)
class ResponseContext:
    period: str
    platform: str
    phase: str
    operation: str
    resource_slots: int

    def __post_init__(self):
        for value in (self.period, self.platform, self.phase):
            text(value, "observable response context")
        member(self.operation, "observable window operation", OPERATIONS)
        integer(self.resource_slots, "observable opponent resource class", 0, 3)

    def groups(self):
        return ((self.period, self.platform, self.phase, self.operation, self.resource_slots),
                (self.period, self.platform, self.operation), (self.period, self.platform))


def context_for(request, platform, operation):
    if not isinstance(request, DecisionRequest) or request.context.seed is not None:
        raise ContractError("response context requires a seed-free player request")
    obs = request.observation
    other = 1 - obs.observer
    field = sum(c.controller == other and c.zone in ("spell_trap", "monster") for c in obs.cards)
    slots = min(3, obs.hand_counts[other] + field)
    return ResponseContext(request.context.versions.banlist.split(":", 1)[0], platform, obs.phase, operation, slots)


@dataclass(frozen=True)
class ResponseEvidence:
    """An already observed, publicly anchored response or pass."""
    window_id: str
    seat: int
    turn: int
    context: ResponseContext
    timing: str
    responded: bool

    def __post_init__(self):
        text(self.window_id, "observing seat window identity")
        integer(self.seat, "observing seat", 0, 1)
        integer(self.turn, "public turn", 0)
        member(self.timing, "visible timing state", TIMINGS)
        if not isinstance(self.context, ResponseContext) or type(self.responded) is not bool:
            raise ContractError("a public window context and observed response outcome are required")

    def to_dict(self):
        return asdict(self)


def _initial_weights(slots):
    # Keep an unknown response scenario even when the visible hand and field
    # are empty. The sample does not label legal access in other areas.
    n = max(1, slots)
    p = .45 if slots else .16
    return tuple(comb(n, i)*p**i*(1-p)**(n-i) for i in range(n+1)) + (0.,)*(3-n)


@dataclass(frozen=True)
class _Likelihood:
    count: int
    activation_rate: float
    timing_counts: tuple[tuple[int, ...], tuple[int, ...]]

    def joint(self, resources, timing, responded):
        takes = 1 - (1-self.activation_rate)**resources
        chance = takes if responded else 1-takes
        if timing == "not_collected":
            return chance
        counts = self.timing_counts[int(responded)]
        return chance * (counts[TIMINGS.index(timing)] + 1) / (sum(counts) + len(counts))


class ResponseLikelihoods:
    def __init__(self, evidence=(), *, min_group=12):
        integer(min_group, "minimum response group samples", 1)
        groups = defaultdict(list)
        for row in evidence:
            if not isinstance(row, ResponseEvidence):
                raise ContractError("calibration requires observed seat response evidence")
            for group in row.context.groups():
                groups[group].append(row)
        self.min_group = min_group
        self.groups = {group: self._fit(rows) for group, rows in groups.items()}

    @staticmethod
    def _fit(rows):
        timings = Counter((row.responded, row.timing) for row in rows)
        target = (sum(row.responded for row in rows) + .5)/(len(rows)+1)
        mix = [0.]*4
        for row in rows:
            for i, w in enumerate(_initial_weights(row.context.resource_slots)):
                mix[i] += w/len(rows)
        lo, hi = 0., .995
        for _ in range(24):
            q = (lo+hi)/2
            rate = fsum(w*(1-(1-q)**n) for n, w in enumerate(mix))
            if rate < target:
                lo = q
            else:
                hi = q
        return _Likelihood(len(rows), (hi+lo)/2, tuple(tuple(timings[r, timing] for timing in TIMINGS[:-1])
                                                       for r in (False, True)))

    def select(self, context):
        keys = context.groups()
        for depth, key in enumerate(keys):
            table = self.groups.get(key)
            if table is not None and (table.count >= self.min_group or key == keys[-1]):
                return table, depth
        return _Likelihood(0, .18, ((0, 0, 0), (0, 0, 0))), len(keys)

    def to_dict(self):
        return {"min_group": self.min_group,
                "groups": [{"key": list(key), **asdict(value)} for key, value in sorted(self.groups.items(), key=str)]}


class ResponseBelief:
    """Four resource-count scenarios with a per-turn, seat-local posterior."""
    def __init__(self, likelihoods, seat):
        if not isinstance(likelihoods, ResponseLikelihoods):
            raise ContractError("typed response likelihoods required")
        integer(seat, "response belief seat", 0, 1)
        self.likelihoods, self.seat = likelihoods, seat
        self.turn = self.slots = self.weights = None
        self.seen = set()

    def _prior(self, context, turn):
        if self.turn != turn or self.slots != context.resource_slots:
            self.turn, self.slots = turn, context.resource_slots
            self.weights = _initial_weights(self.slots)
        return self.weights

    def probability(self, context, turn, timing="not_collected"):
        member(timing, "visible timing state", TIMINGS)
        table, depth = self.likelihoods.select(context)
        prior = self._prior(context, turn)
        response = fsum(p*table.joint(h, timing, True) for h, p in enumerate(prior))
        total = response + fsum(p*table.joint(h, timing, False) for h, p in enumerate(prior))
        return {"probability": response/total, "group_samples": table.count, "fallback_depth": depth,
                "weights": list(prior)}

    def observe(self, row):
        if not isinstance(row, ResponseEvidence) or row.seat != self.seat:
            raise ContractError("response evidence belongs to a different viewing seat")
        if row.window_id in self.seen:
            return False
        if self.turn is not None and row.turn < self.turn:
            raise ContractError("response evidence arrived after a newer public turn")
        prior = self._prior(row.context, row.turn)
        table, _ = self.likelihoods.select(row.context)
        posterior = [p*table.joint(h, row.timing, row.responded) for h, p in enumerate(prior)]
        total = fsum(posterior)
        if not total:
            # An observed response outside the current scenarios means the
            # supply model was incomplete. Reintroduce the unknown slot prior.
            posterior = [p*table.joint(h, row.timing, row.responded)
                         for h, p in enumerate(_initial_weights(row.context.resource_slots))]
            total = fsum(posterior)
        self.weights = (tuple(p/total for p in posterior[1:])+(0.,) if row.responded
                        else tuple(p/total for p in posterior))
        self.seen.add(row.window_id)
        return True
