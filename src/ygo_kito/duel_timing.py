"""Project the locked desktop client's waiting display at the native host boundary."""

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib

from .duel_response import OPERATIONS, ResponseContext, ResponseEvidence, context_for
from .native_protocol import public_operation
from .validation import ContractError, integer


LOCKED_PROTOCOL = "e2a20731d87c42686cf043991365f365d21fe83fc66bcaf6e82c3f5a971052a9"
VIRTUAL_CLIENT = "ygopro-0x1362-virtual"
RENDERED_CLIENT = "ygopro-0x1362-rendered"
HEADLESS = "public-action-history"
WAITING_PROMPTS = frozenset((10, 11, 12, 13, 14, 15, 16, 18, 19, 20, 22, 23, 24, 25, 26, 140, 141, 142, 143))


@dataclass(frozen=True)
class ChainConfirmation:
    always_chain: bool = False
    ignore_chain: bool = False
    chain_when_available: bool = True
    wait_chain: bool = True
    auto_chain: bool = False
    selection_frames: int = 24

    def __post_init__(self):
        if any(type(v) is not bool for v in (self.always_chain, self.ignore_chain, self.chain_when_available,
                                             self.wait_chain, self.auto_chain)):
            raise ContractError("chain confirmation settings require booleans")
        integer(self.selection_frames, "independent virtual selection latency", 1, 600)

    def automatic(self, count, special, forced):
        allow_pass = special != 0x7f and not forced
        passes = ((self.ignore_chain or ((not count or not special) and not self.always_chain))
                  and (not count or not self.chain_when_available))
        if allow_pass and passes:
            return "pass"
        if self.auto_chain and forced and not (self.always_chain or self.chain_when_available):
            return "forced"
        return None


def visible_timing(*, collected, waiting_message=False, rendered_frames=0):
    if type(collected) is not bool or type(waiting_message) is not bool:
        raise ContractError("timing collection and visible waiting flags must be boolean")
    integer(rendered_frames, "frames actually presented", 0)
    if not collected:
        return "not_collected"
    if waiting_message and rendered_frames:
        return "waiting_shown"
    return "pause" if rendered_frames else "not_shown"


@dataclass
class _Window:
    window_id: str
    turn: int
    context: ResponseContext
    history_from: int
    timing: str = "not_shown"
    responded: bool = False
    own_link: int | None = None


class SeatTimingJournal:
    """Host capture. Only ResponseEvidence crosses into a planner or dataset."""
    def __init__(self, seat, *, settings=None, capture=True, platform=None):
        integer(seat, "timing observer", 0, 1)
        self.seat = seat
        self.settings = settings or (ChainConfirmation(), ChainConfirmation())
        if len(self.settings) != 2 or any(not isinstance(v, ChainConfirmation) for v in self.settings):
            raise ContractError("explicit player confirmation settings required")
        if type(capture) is not bool:
            raise ContractError("timing capture must be boolean")
        self.platform = platform if platform is not None else (VIRTUAL_CLIENT if capture else HEADLESS)
        if self.platform not in (VIRTUAL_CLIENT, RENDERED_CLIENT, HEADLESS) or (not capture and self.platform != HEADLESS):
            raise ContractError("unknown or inconsistent timing platform")
        self.capture = self.platform != HEADLESS
        self.windows = []
        self._current = None
        self._automatic_request = None
        self._automatic_action = None
        self._seen = 0

    def _close(self):
        w, self._current = self._current, None
        if w is not None:
            self.windows.append(ResponseEvidence(w.window_id, self.seat, w.turn, w.context,
                                                 w.timing if self.capture else "not_collected", w.responded))

    def _public(self, history):
        w = self._current
        if w is None:
            return
        for event in history[w.history_from:]:
            d = event.details
            if d is None:
                continue
            if d.message == 70:
                if d.player == self.seat:
                    w.own_link = d.link
                elif d.player == 1-self.seat and (w.own_link is None or (d.link or 0) > w.own_link):
                    w.responded = True
            if d.message in (40, 41, 72, 74):
                self._close()
                return
        w.history_from = len(history)

    def _submitted(self, request, action):
        if request.observation.observer != self.seat:
            return
        self._public(request.observation.public_history)
        operation = public_operation(request, action)
        if action.kind == "pass" and request.prompt.message in (10, 11):
            operation = "advance_phase"
        if operation not in OPERATIONS:
            return
        self._close()
        ctx = context_for(request, self.platform, operation)
        self._current = _Window(request.decision_id, request.observation.turn, ctx,
                                len(request.observation.public_history),
                                timing="not_shown" if self.platform == VIRTUAL_CLIENT else "not_collected")

    def record_rendered(self, seat, window_id, *, waiting_message, rendered_frames):
        """Accept only presentation events from the observer's active client window."""
        integer(seat, "rendering seat", 0, 1)
        w = self._current
        if self.platform != RENDERED_CLIENT or seat != self.seat or w is None or w.window_id != window_id:
            raise ContractError("rendered timing requires the current observing seat and window")
        timing = visible_timing(collected=True, waiting_message=waiting_message, rendered_frames=rendered_frames)
        self._record_timing(timing)

    def _record_timing(self, timing):
        w = self._current
        if w is not None and not w.responded and (w.timing == "not_collected" or timing == "waiting_shown"
                                                   or (timing == "pause" and w.timing == "not_shown")):
            w.timing = timing

    def _prompted(self, request, kind, reader, offset):
        self._public(request.observation.public_history)
        actor = request.observation.observer
        mode = self.settings[actor]
        self._automatic_request, self._automatic_action = request, None
        frames = mode.selection_frames
        if kind == 16 and self.platform == VIRTUAL_CLIENT:
            count, special = reader.data[offset+1:offset+3]
            forced = [i for i in range(count) if reader.data[offset+12+14*i]]
            choice = mode.automatic(count, special, forced)
            if choice == "pass":
                self._automatic_action = next(a for a in request.actions if a.kind == "pass")
                frames = 0
                if mode.wait_chain and not mode.ignore_chain:
                    # Reproducible virtual UI delay independent of the duel RNG,
                    # opposing menu identities, and real wall-clock runtime.
                    key = request.decision_id.encode()
                    frames = 20 + hashlib.sha256(key).digest()[0] % 21
            elif choice == "forced":
                self._automatic_action = request.actions[forced[0]]
                frames = 0
        w = self._current
        if w is None:
            return
        if actor == self.seat and kind in (10, 11):
            self._close()
        elif actor != self.seat and self.platform == VIRTUAL_CLIENT and not w.responded:
            timing = visible_timing(collected=True, waiting_message=kind in WAITING_PROMPTS, rendered_frames=frames)
            self._record_timing(timing)

    def automatic_action(self, request):
        return self._automatic_action if request is self._automatic_request else None

    def observed(self, request):
        if request.observation.observer != self.seat or request.context.seed is not None:
            raise ContractError("timing evidence is restricted to the active observing seat")
        rows = tuple(self.windows[self._seen:])
        self._seen = len(self.windows)
        return rows

    @contextmanager
    def attach(self, engine):
        if not engine.modern_actions or (self.capture and engine.context.versions.protocol != LOCKED_PROTOCOL):
            raise ContractError("timing projection requires the locked modern YGOPro protocol")
        original_prompt, original_submit, original_next = engine._prompt, engine.submit, engine.next_decision

        def prompt(kind, reader):
            offset = reader.offset
            request = original_prompt(kind, reader)
            self._prompted(request, kind, reader, offset)
            return request

        def submit(selection):
            request = engine.pending
            result = original_submit(selection)
            action = next(a for a in request.actions if a.action_id == selection.action_id)
            self._submitted(request, action)
            return result

        def next_decision():
            request = original_next()
            if request is None:
                self._public(engine._observation(self.seat).public_history)
                self._close()
            return request

        engine._prompt, engine.submit, engine.next_decision = prompt, submit, next_decision
        try:
            yield
        finally:
            engine._prompt, engine.submit, engine.next_decision = original_prompt, original_submit, original_next
