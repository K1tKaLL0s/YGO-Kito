"""Linear basic-CB scope over existing public effect records and event DTOs."""
from collections import Counter, defaultdict, deque
from copy import deepcopy

VERSION = 'basic-cb-linear-mainline-v1'
ZONES = {1:'deck', 2:'hand', 4:'monster', 8:'spell_trap', 16:'graveyard', 32:'banished', 64:'extra'}
OPTIONAL_TRIGGER_PROMPT = 221  # Pinned core's single optional point-event confirmation.
SUMMON_TRIGGERS = {60: 'normal_summon', 62: 'special_summon'}
TRIGGER_ZONES = {'field': 'monster', 'grave': 'graveyard'}
REASON_EFFECT = 0x40


def random_outputs(record):
    """Randomness and cost/effect provenance are independent dimensions."""
    result = []
    for phase, key in (('activation_payment','costs'), ('resolution','operations')):
        for operation in record.get(key, ()):
            if operation.get('random') or operation.get('kind') == 'draw':
                result.append(dict(operation, phase=phase, reason='cost' if key == 'costs' else operation.get('reason','effect')))
    return result


class LinearMainline:
    """Track guaranteed resources, ignoring identities revealed by random moves.

    Ambiguous effect identities and random-dependent conditions stay unknown.
    A fixed mill itself is permitted; it does not terminate independent actions.
    """
    def __init__(self, catalog, opening, extra):
        self.catalog = catalog
        self.known = Counter({('hand', c): n for c, n in Counter(opening).items()})
        self.known.update({('extra', c): n for c, n in Counter(extra).items()})
        self.selected = Counter()
        self.pending_activations = defaultdict(deque)
        self.chain_effects = {}
        self.resolving_effect = None
        self.trigger_history_start = 0
        self.steps = []
        self.resource_effects = []
        self.random_seen = False
        self.random_source_zones = set()
        self.event_cursor = 0
        self.unknown = []

    def observe(self, observation, events):
        finished_resolution = False
        for event in events[self.event_cursor:]:
            kind, link = event['kind'], event.get('link')
            if kind == 70 and event.get('player') == 0:
                pending = self.pending_activations.get(event.get('public_card'))
                if not pending:
                    self.unknown.append('automatic_effect_without_confirmed_action')
                else:
                    record, inferred = pending.popleft()
                    description = event.get('description') or 0
                    if inferred and (description < 10000 or description % 16 + 1 != record['effect_index']):
                        self.unknown.append('trigger_confirmation_effect_mismatch')
                    self.chain_effects[link] = record
            elif kind == 72:
                self.resolving_effect = self.chain_effects.get(link)
            elif kind in (73, 74):
                self.resolving_effect = None
                finished_resolution = True
                if kind == 74:
                    self.chain_effects.clear()
            if kind != 50 or event.get('player') != 0:
                continue
            code = event.get('public_card')
            origin, destination = ZONES.get(event.get('from_zone')), ZONES.get(event.get('to_zone'))
            if code is None:
                continue  # Hidden identities cannot supply a guaranteed resource.
            if self.known[origin, code] > 0:
                self.known[origin, code] -= 1
                self.known[destination, code] += 1
            elif origin == 'deck' and self.selected[code] > 0:
                self.selected[code] -= 1
                self.known[destination, code] += 1
            elif origin not in (None, 'deck') and origin not in self.random_source_zones:
                self.unknown.append('movement_of_unconfirmed_resource')
        self.event_cursor = len(events)
        visible = Counter((c.zone, c.card_id) for c in observation.cards if c.controller == 0 and c.card_id)
        # Targeted searches to hand have no public MOVE identity. The explicit
        # choice, not a revealed random card, establishes that known addition.
        for code, count in list(self.selected.items()):
            gain = min(count, max(0, visible['hand', code] - self.known['hand', code]))
            self.known['hand', code] += gain
            self.selected[code] -= gain
        if finished_resolution and self.resolving_effect is None:
            self.selected.clear()
        for key in list(self.known):
            if key[0] != 'deck':
                self.known[key] = min(self.known[key], visible[key])

    def _trigger_event(self, observation, card):
        """Find the current public event for the offered handler's slot."""
        completed = set()
        history = getattr(observation, 'public_history', ())
        for event in reversed(history[self.trigger_history_start:]):
            details = event.details
            if details is None:
                continue
            message = details.message
            if message in (40, 41):
                break
            if message in (61, 63):
                completed.add(message - 1)
            if message not in (50, 60, 62, 70) or not details.locations:
                continue
            destination = details.locations[-1]
            if card.ref != f'p{destination.controller}.{destination.zone}.{destination.sequence}':
                if message == 50:
                    origin = details.locations[0]
                    if card.ref == f'p{origin.controller}.{origin.zone}.{origin.sequence}':
                        break
                continue
            if event.card_ids != (card.card_id,):
                break
            if message in completed and card.zone == 'monster':
                return SUMMON_TRIGGERS[message], details
            if message == 50 and card.zone == 'graveyard':
                return 'sent_to_grave', details
            break  # A later move, attempt or activation invalidates an older event here.
        return None, None

    def _trigger_effect(self, observation, card, records):
        event, details = self._trigger_event(observation, card)
        if event is None or self.pending_activations.get(card.card_id):
            return None
        matches = []
        for record in records:
            trigger = record['trigger']
            zone = TRIGGER_ZONES.get(trigger.get('zone'), trigger.get('zone'))
            if zone is not None and zone != card.zone:
                continue
            timing = trigger.get('event')
            compatible = timing == event or timing == 'normal_or_special_summon' and event != 'sent_to_grave'
            if not compatible:
                # A record with an unclassified trigger at this location could
                # be the offered effect. Keep the binding unknown in that case.
                if timing not in (*SUMMON_TRIGGERS.values(), 'normal_or_special_summon', 'sent_to_grave',
                                  'own_main_phase', 'card_activation'):
                    return None
                continue
            if event == 'sent_to_grave':
                origin = TRIGGER_ZONES.get(trigger.get('origin'), trigger.get('origin'))
                if origin is not None and origin != details.locations[0].zone:
                    continue
                if trigger.get('reason') == 'effect' and not (details.reason or 0) & REASON_EFFECT:
                    continue
            matches.append(record)
        return matches[0] if len(matches) == 1 else None

    def _effect(self, request, action):
        cards = {c.ref: c for c in request.observation.cards}
        if len(action.card_refs) != 1 or (card := cards.get(action.card_refs[0])) is None or not card.card_id:
            return None
        records = self.catalog.effect_records(card.card_id)
        description = action.details.description if action.details else None
        if description is not None and description >= 10000:
            index = description % 16 + 1
            records = [r for r in records if r['effect_index'] == index]
        elif self._is_optional_trigger(request, action) and len(records) > 1:
            return self._trigger_effect(request.observation, card, records)
        return records[0] if len(records) == 1 else None

    @staticmethod
    def _is_optional_trigger(request, action):
        return (request.prompt is not None and request.prompt.message == 12 and action.kind == 'yes' and action.details is not None
                and action.details.description == OPTIONAL_TRIGGER_PROMPT)

    def known_cards(self, observation):
        visible = Counter((c.zone, c.card_id) for c in observation.cards if c.controller == 0 and c.card_id)
        return tuple(c for c in observation.cards if c.controller == 0 and c.card_id
            and 0 < visible[c.zone, c.card_id] <= self.known[c.zone, c.card_id])

    def supports_goal(self, goal):
        return not self.unknown and not any(inferred for pending in self.pending_activations.values()
                                            for _, inferred in pending) and (
            goal['kind'] == 'effect_resolution' or self.known['monster', goal['card_id']] > 0)

    def _deck_choices(self, request):
        choices = {c.ref for c in request.search_choices}
        record = self.resolving_effect
        if (record and not record.get('unknown') and 'deck' not in self.random_source_zones
                and any(op.get('from_zones') == ['deck'] and op.get('random') is False
                        and op.get('reason') == 'effect' and op.get('owner') == 'self'
                        for op in record['operations'])):
            # The modern adapter exposes the same directed choice as an
            # observer-visible SelectionChoice. Its deck slot remains private.
            choices.update(c.ref for c in request.selection_choices if c.controller == request.observation.observer
                           and c.zone == 'deck' and c.visibility == 'observer' and c.card_id is not None)
        return choices

    def allows(self, request, action):
        if self.unknown:
            return False
        if request.observation.observer != 0:
            return action.kind == 'pass'
        cards = {c.ref:c for c in request.observation.cards}
        searches = self._deck_choices(request)
        selections = {c.ref:c for c in request.selection_choices}
        used = Counter()
        visible = Counter((c.zone,c.card_id) for c in request.observation.cards if c.controller == 0 and c.card_id)
        for ref in action.card_refs:
            if ref in searches:
                continue  # Explicit targeted catalog choice, independent of order.
            card = cards.get(ref) or selections.get(ref)
            if card is None or card.card_id is None:
                return False
            used[card.zone, card.card_id] += 1
        if any(n > self.known[key] or visible[key] > self.known[key] for key, n in used.items()):
            return False
        if action.kind in ('activate', 'yes'):
            record = self._effect(request, action)
            if record is None:
                return False
            # Unknown/random-sensitive activation conditions cannot be made
            # deterministic by one seeded core execution.
            if record['conditions']['status'] != 'recognized':
                return False
            if self.random_seen and (record.get('unknown') or record.get('trigger',{}).get('event') == 'sent_to_grave'):
                # A known fixed-cost/effect send can be represented later with
                # its own event dependency; do not infer it from a random hit.
                if any(key[0] == 'graveyard' and self.known[key] < n for key,n in used.items()) or record.get('unknown'):
                    return False
            for op in random_outputs(record):
                if op['kind'] in ('mill', 'send_grave') and (type(op.get('quantity')) is not int or op['quantity'] <= 0):
                    return False
        elif self.random_seen and not action.card_refs and action.kind not in ('pass','position','select'):
            return False
        return True

    def select(self, request, action):
        if not self.allows(request, action):
            raise ValueError('action depends on an unknown or random-result resource')
        cards = {c.ref:c for c in (*request.observation.cards, *request.search_choices, *request.selection_choices)}
        if request.observation.observer != 0:
            return
        if request.prompt.message in (10, 11):
            self.trigger_history_start = len(getattr(request.observation, 'public_history', ()))
        record = self._effect(request, action) if action.kind in ('activate','yes') else None
        random = random_outputs(record) if record else []
        if record:
            code = cards[action.card_refs[0]].card_id
            inferred = self._is_optional_trigger(request, action) and len(self.catalog.effect_records(code)) > 1
            self.pending_activations[code].append((record, inferred))
        step = dict(order=len(self.steps)+1, operation=action.kind,
            card_ids=[cards[r].card_id for r in action.card_refs if r in cards],
            costs=deepcopy(record.get('costs',[])) if record else [],
            operations=deepcopy(record.get('operations',[])) if record else [],
            targets=deepcopy(record.get('targets',[])) if record else [],
            count_limits=deepcopy(record.get('count_limits',[])) if record else [],
            selection_role='materials' if getattr(request,'sum_selection',None) is not None or request.prompt.message == 20 else 'targets_or_cost' if action.kind == 'select' else None,
            random_outputs=deepcopy(random), random_result_branches_expanded=False)
        self.steps.append(step)
        if record:
            self.resource_effects.append(dict(order=step['order'], effect_index=record.get('effect_index'),
                restrictions=deepcopy([*record.get('restrictions',()), *record.get('card_restrictions',())])))
        deck_choices = self._deck_choices(request)
        for ref in action.card_refs:
            if ref in deck_choices and getattr(cards[ref], 'scope', 'search') == 'search':
                self.selected[cards[ref].card_id] += 1
        self.random_seen |= bool(random)
        for operation in random:
            if operation.get('owner') == 'opponent':
                continue
            origins=operation.get('from_zones') or (['deck'] if operation['kind']=='draw' else [])
            if not origins:
                self.unknown.append('random_operation_source_unknown')
            for origin in origins:
                zones=('monster','spell_trap') if origin=='field' else ('graveyard',) if origin=='grave' else (origin,)
                self.random_source_zones.update(zones)
                # Even a previously known card is no longer a guaranteed
                # resource when a random selection can remove it from its zone.
                for key in list(self.known):
                    if key[0] in zones:self.known[key]=0

    def receipt(self):
        return dict(version=VERSION, steps=deepcopy(self.steps),
            known_outputs=[dict(zone=z,card_id=c,quantity=n) for (z,c),n in sorted(self.known.items()) if n>0],
            random_result_branches_expanded=False, future_deck_order_fixed=False,
            opponent_dynamic_responses=False, cost_effect_distinct=True,
            opening_probability_evaluated=False, unknown=deepcopy(self.unknown))
