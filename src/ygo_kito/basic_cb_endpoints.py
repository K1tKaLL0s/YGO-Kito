"""Own-resource endpoint estimates following a verified basic-CB supply window.

The first integrated profile is the 2207 Tearlaments single-Reinoheart line.
Its payoff coverage is explicit and does not change native rules or attest
to reachability outside the sampled resource transitions.
"""

from collections import Counter
from dataclasses import asdict
from functools import partial
import random
import time

from .cb_effect_points import average_resource_score, resource_bundle, resource_points

PROFILE = '2207-tearlaments-merrli-kitkallos-mill-3-5-v1'
STOCK_PROFILE = 'fixed-own-stock-window-v1'
SAMPLES = 8192
SEND_TO_GRAVE_OPTION = 1191  # Native system string ID for the offered send option.

REINO, MERRLI, RED, SCHEIREN, HAVNIS = 73956664, 74078255, 4928565, 572850, 37961969
BEAST, KING, ORANGE, SNOW, INSTANT = 3717252, 79109599, 17266660, 55623480, 1845204
SCREAM, SULLIEK, META, CRYME, HEARTBEAT = 6767771, 74920585, 38436986, 33878367, 60362066
PLANET = 77103950
KELBEK, AGIDO, KELDO, MUDORA = 25926710, 62320425, 63542003, 99937011
KIT, RULK, KAL, DRAGO, WINDA, GRAPHA, MUD = 92731385, 84330567, 28226490, 69946549, 94977270, 39552584, 54757758
IP, ELF, UNICORN, BARONNE = 65741786, 27381364, 38342335, 84815190
DWELLER, REDOER, MOERK = 21044178, 55285840, 20248754
TEAR_MONSTERS = (SCHEIREN, REINO, HAVNIS, MERRLI, RED)
TEAR_TRAPS = (SULLIEK, META, CRYME)
TEAR_SPELLS = (SCREAM, HEARTBEAT, 1329620)
FUSERS = {SCHEIREN, HAVNIS}
EXTRA_MILLS = (KELBEK, AGIDO)
RANK_FOUR = {DWELLER, REDOER, MOERK}
DRAW = "影依兽抽卡"
RECOVER = "墓地卡回手"
SEARCH = "哀唱检索本家怪兽"
RED_SEARCH = "检索哀唱"
META_SEARCH = "检索爪音"
CRYME_SEARCH = "检索反响"
RED_HAND = "哀唱可入手"
META_HAND = "爪音可入手"
SCREAM_HAND = "弦声通过抽牌入手"
PLANET_HAND = "珍珠世界通过抽牌入手"
SULL_REC = "鼓动回收本家陷阱"
META_REC = "爪音回收本家怪兽"
SHUFFLE = "墓地回洗可用"
MAIN_NEEDED = {DRAW: {BEAST}, SULL_REC: {HEARTBEAT}, SCREAM_HAND: {BEAST, SCREAM},
               PLANET_HAND: {BEAST, PLANET}, CRYME_SEARCH: {SCREAM, CRYME}}

RESOURCE_ENDPOINTS = (DRAW, RECOVER, META_REC, SULL_REC, SEARCH, RED_SEARCH, META_SEARCH, CRYME_SEARCH,
                      RED_HAND, META_HAND, SCREAM_HAND, PLANET_HAND, SHUFFLE)
EXTRA_ENDPOINTS = {RULK, DRAGO, WINDA, GRAPHA, KAL, MUD, KIT, IP, ELF, UNICORN, *RANK_FOUR, BARONNE}


class Trial:
    """Sample resource windows and record attainable targets using only own-deck state."""

    def __init__(self, stock, extra, revive, rng, rows):
        self.deck = stock.copy()
        self.rng = rng
        rng.shuffle(self.deck)
        self.extra, self.rows = extra, rows
        self.hand, self.field, self.grave = Counter(), Counter(), Counter()
        self.known_hand, self.blind_hand = Counter(), Counter()
        self.used, self.results, self.made_fusions = set(), set(), set()
        self.final_resources = resource_bundle(0, 0, 0, 0)
        if revive == RED:
            self.window(self.mill(2), inspect=False, more=False)
        self.field[revive] = 1
        self.grave[KIT] = 1

    def _add_hand(self, card, *, known):
        self.hand[card] += 1
        if known:
            self.known_hand[card] += 1
        else:
            self.blind_hand[card] += 1

    def _spend_hand(self, card):
        self.hand[card] -= 1
        if self.known_hand[card] > 0:
            self.known_hand[card] -= 1
        elif self.blind_hand[card] > 0:
            self.blind_hand[card] -= 1

    def mill(self, size):
        taken = [self.deck.pop() for _ in range(min(size, len(self.deck)))]
        self.grave.update(taken)
        return taken

    def search(self, choices):
        target = next((card for card in choices if card in self.deck), None)
        if target is not None:
            self.deck.remove(target)
            self.rng.shuffle(self.deck)
            self._add_hand(target, known=True)

    def retrieve(self, target):
        self.grave[target] -= 1
        self._add_hand(target, known=True)
        self.results.add(RECOVER)
        if target == SULLIEK:
            self.results.add(RED_HAND)
        if target == META:
            self.results.add(META_HAND)

    def log_fusions(self, pending):
        if not pending:
            return set(), False
        pool = self.grave + self.hand + self.field
        kit, king, beast = self.grave[KIT], pool[KING], pool[BEAST]
        aqua = sum(pool[card] for card in (SCHEIREN, HAVNIS, MERRLI, KING, KIT))
        reino = self.grave[REINO] + self.hand[REINO]
        feasible = {
            RULK: bool(kit or king),
            DRAGO: bool(kit),
            WINDA: bool(beast),
            GRAPHA: bool(king),
            MUD: bool(beast),  # DARK Spellcaster Beast + the DARK Aqua trigger.
            KAL: (reino > 0 and aqua >= 2) or (king > 0 and aqua >= 3),
            KIT: self.extra[KIT] >= 2 and (aqua > 1 or reino > 0 or pool[RED] > 0),
        }
        fusions = {card for card, legal in feasible.items() if legal and card in self.extra}
        self.results.update(fusions)
        self.made_fusions.update(fusions)
        # Two different fusion triggers and two distinct material sources let
        # later summon checks use both level-8 bodies.
        double_eight = len(pending) == 2 and {RULK, DRAGO} <= fusions and bool(king)
        return fusions, double_eight

    def log_field(self, fusions, double_eight, shuffle_ready):
        bodies = self.field.total()
        four = self.field[SCHEIREN] + self.field[REINO]
        free_grave_hand = self.grave.total() + self.hand.total() - 1
        snow = self.grave[SNOW] > 0 and free_grave_hand >= 7
        instant = self.hand[INSTANT] > 0 and MUD in self.extra
        all_fusions = self.made_fusions | fusions
        generic_fusion = any(card in all_fusions for card in (RULK, DRAGO, GRAPHA, MUD, KIT))
        # These witnesses can use GY fusion materials and leave the visible board intact.
        # Preserve two GY materials before charging Snow's seven-card cost.
        another_body = instant or snow or generic_fusion
        three_bodies = (bodies >= 3 or (bodies >= 2 and another_body)
                        or (bodies >= 1 and (double_eight or (instant and (snow or generic_fusion))
                            or (snow and generic_fusion and free_grave_hand >= 9))))
        field_goals = set()
        if bodies >= 2 or (bodies == 1 and another_body):
            if IP in self.extra:
                field_goals.add(IP)
            if ELF in self.extra and (self.field[MERRLI] or (IP in self.extra and three_bodies)):
                field_goals.add(ELF)
        if IP in self.extra and UNICORN in self.extra and three_bodies:
            field_goals.add(UNICORN)
        if four >= 2 or (four and (snow or instant or MUD in all_fusions)) or (
                snow and (instant or (MUD in all_fusions and free_grave_hand >= 9))):
            field_goals.update(self.extra.keys() & RANK_FOUR)
        # Keep a level-8 Fusion for the Synchro. The other bodies make Elf,
        # which revives Orange (level 2 Tuner). A second level-8 can be spent on Elf.
        if {ELF, BARONNE} <= self.extra.keys() and self.field[MERRLI] and self.grave[ORANGE]:
            if (RULK in all_fusions or DRAGO in all_fusions) and (bodies >= 2 or double_eight or instant):
                field_goals.add(BARONNE)
        self.results.update(field_goals)

        # Deduct hand cards committed as fusion materials so they are not double-counted.
        hand_material_used = 0
        if (all_fusions & {WINDA, MUD}) and self.grave[BEAST] == 0 and self.hand[BEAST] > 0:
            hand_material_used += 1
        if GRAPHA in all_fusions and self.grave[KING] == 0 and self.field[KING] == 0 and self.hand[KING] > 0:
            hand_material_used += 1
        known_hand = self.known_hand.total()
        blind_hand = self.blind_hand.total() + max(0, self.hand.total() - known_hand - self.blind_hand.total())
        while hand_material_used > 0 and (blind_hand > 0 or known_hand > 0):
            if blind_hand > 0:
                blind_hand -= 1
            else:
                known_hand -= 1
            hand_material_used -= 1
        if shuffle_ready:
            known_hand += 1

        grave_terminal_count = 0
        has_kit_fusion = bool(all_fusions & {RULK, DRAGO} & self.made_fusions) or (
            bool(self.grave[KIT]) and bool(all_fusions & {RULK, DRAGO}))
        has_winda = bool(all_fusions & {WINDA, MUD} & self.made_fusions) or (
            bool(self.grave[BEAST] or self.hand[BEAST]) and bool(all_fusions & {WINDA, MUD}))
        has_grapha = (GRAPHA in self.made_fusions) or (
            bool(self.grave[KING] or self.hand[KING]) and GRAPHA in all_fusions)
        if double_eight or (has_kit_fusion and (has_winda or has_grapha)):
            grave_terminal_count = 2
        elif has_kit_fusion or has_winda or has_grapha:
            grave_terminal_count = 1
        field_terminal = ((bodies >= 2 and (IP in field_goals or (self.field[MERRLI] and ELF in field_goals)))
                          or (four >= 2 and bool(field_goals & RANK_FOUR))
                          or BARONNE in field_goals)
        terminals = grave_terminal_count + int(bool(field_terminal))
        spare = max(0, bodies - (2 if field_terminal else 0))
        self.final_resources = resource_bundle(terminals, known_hand, blind_hand, spare)

    def window(self, hits, *, inspect=True, more=True):
        now = set(hits) - self.used
        pending = FUSERS & now
        cost = None
        if REINO in now:
            # Its optional GY effect needs a legal hand card at activation.
            cost = next((card for card in (*TEAR_TRAPS, *TEAR_SPELLS, MERRLI, HAVNIS, RED, SCHEIREN, REINO)
                         if self.hand[card]), None)
        fusions, double_eight = self.log_fusions(pending) if inspect else (set(), False)
        if SCREAM in now:
            choices = tuple(card for card in TEAR_TRAPS if card in self.deck)
            if choices:
                self.used.add(SCREAM)
                if SULLIEK in choices:
                    self.results.update((RED_SEARCH, RED_HAND))
                if META in choices:
                    self.results.update((META_SEARCH, META_HAND))
                if CRYME in choices:
                    self.results.add(CRYME_SEARCH)
                self.search(choices)
        if SULLIEK in now:
            choices = tuple(card for card in TEAR_MONSTERS if card in self.deck)
            if choices:
                self.used.add(SULLIEK)
                self.results.add(SEARCH)
                self.search(tuple(card for card in choices if not self.hand[card]) + choices)
        if HEARTBEAT in now:
            choices = tuple(card for card in TEAR_TRAPS if self.grave[card])
            if choices:
                self.used.add(HEARTBEAT)
                self.results.add(SULL_REC)
                if SULLIEK in choices:
                    self.results.add(RED_HAND)
                if META in choices:
                    self.results.add(META_HAND)
                self.retrieve(next((card for card in choices if not self.hand[card]), choices[0]))
        if META in now:
            # Keep the actual pending trigger and any planned Reino revival in GY.
            choices = tuple(card for card in (REINO, SCHEIREN, MERRLI, HAVNIS, RED)
                            if self.grave[card] > int(card in pending or card == REINO and cost is not None))
            if choices:
                self.used.add(META)
                self.results.add(META_REC)
                self.retrieve(next((card for card in choices if not self.hand[card]), choices[0]))
        if BEAST in now and self.deck:
            self.used.add(BEAST)
            drawn = self.deck.pop()
            self._add_hand(drawn, known=False)
            self.results.add(DRAW)
            landed = {SULLIEK: RED_HAND, META: META_HAND, SCREAM: SCREAM_HAND, PLANET: PLANET_HAND}.get(drawn)
            if landed:
                self.results.add(landed)
        after = []
        if cost is not None:
            self.used.add(REINO)
            self._spend_hand(cost)
            self.grave[REINO] -= 1
            self.grave[cost] += 1
            self.field[REINO] += 1
            after.append(cost)
        shuffle_ready = bool((self.grave[KELDO] or self.grave[MUDORA]) and self.grave.total() > 1)
        if shuffle_ready:
            self.results.add(SHUFFLE)
        if inspect:
            self.log_field(fusions, double_eight, shuffle_ready)
        if more:
            for trigger in EXTRA_MILLS:
                if trigger in now and len(self.deck) >= 5:
                    self.used.add(trigger)
                    after.extend(self.mill(5))
        return after

    def next_windows(self, hits):
        while hits:
            hits = self.window(hits)

    def scheiren(self):
        if not self.hand[SCHEIREN] or len(self.deck) < 3:
            return
        cost = next((card for card in (REINO, KELBEK, AGIDO, MERRLI, HAVNIS, KING, ORANGE, BEAST, RED)
                     if self.hand[card]), None)
        if cost is None:
            cost = next((card for card, count in self.hand.items()
                         if count > int(card == SCHEIREN) and self.rows[card]['type'] & 1), None)
        if cost is None:
            return
        self._spend_hand(SCHEIREN)
        self._spend_hand(cost)
        self.field[SCHEIREN] += 1
        self.grave[cost] += 1
        self.next_windows([cost, *self.mill(3)])


def sample_endpoints(stock, extra, revive, rows, *, trials, seed, deadline=None):
    rng = random.Random(seed)
    initial, extended = Counter(), Counter()
    initial_resources, extended_resources = Counter(), Counter()
    count = 0
    for index in range(trials):
        if deadline is not None and time.monotonic() >= deadline:
            break
        sim = Trial(stock, extra, revive, rng, rows)
        new = sim.window(sim.mill(8))
        initial.update(sim.results)
        initial_resources[sim.final_resources] += 1
        sim.next_windows(new)
        sim.scheiren()
        extended.update(sim.results)
        extended_resources[sim.final_resources] += 1
        count += 1
    return initial, extended, count, initial_resources, extended_resources

def profile_candidates(task, deck, assets):
    """Bind the known 2207/2210 Tearlaments line from today's candidate, not a saved deck or witness."""
    from .build_contracts import BuildTask
    if (not isinstance(task, BuildTask) or task.goal.get('route_goal') is not None
            or task.environment.get('release_cutoff') not in ('2022-09-30', '2022-12-31')
            or not {REINO, MERRLI} <= set(deck.main) or KIT not in deck.extra):
        return ()
    from .basic_cb_inference import derived_candidate, fusion_material_moves
    from .construction_binding import CardTagAssessment
    from .construction_logic import LogicTag
    from .effect_mechanisms import MechanismCatalog, SEMANTIC_VERSION
    from .fusion_witness import material_destinations

    start = dict(player=0, turn=1, requires_opening_hand=[REINO])
    blind = derived_candidate(task, deck,
        dict(kind='effect_resolution', card_id=MERRLI, starting_conditions=start,
             effect_objective=dict(kind='mill', effect_index=1, minimum=3)), (MERRLI, KIT))
    result = [(blind, True, partial(preferred_choice, send=MERRLI, blind=True))]
    if RULK in deck.extra:
        catalog = MechanismCatalog(assets, tuple(set(deck.main + deck.extra)))
        for card in (SCHEIREN, HAVNIS):
            if card not in deck.main:
                continue
            profile = catalog.card(card)
            for effect in profile.effects:
                if effect.trigger.get('event') != 'sent_to_grave':
                    continue
                for move in fusion_material_moves(effect, assets.rows[card]['type']):
                    destinations = material_destinations(move)
                    if (16 not in destinations and 1 in destinations and 64 in destinations
                            and ('grave' in move.get('from_zones', ()) or 'graveyard' in move.get('from_zones', ()))):
                        assessment = CardTagAssessment(card, LogicTag('effect_type', 'fusion_summon'), 'satisfied',
                            profile.cards_sha256, profile.text_sha256, effect.text[:512],
                            SEMANTIC_VERSION, 'Grave Fusion material operation and native receipt required.')
                        direct = derived_candidate(task, deck,
                            dict(kind='fusion_summon', card_id=RULK, starting_conditions=start,
                                 fusion_witness=dict(minimum_materials=2, required_source_zones=[16],
                                     allowed_destination_zones=destinations, effect_assessments=[asdict(assessment)])),
                            (card,))
                        return (*result, (direct, False, partial(preferred_choice, send=card, blind=False)))
    return tuple(result)


def preferred_choice(request, action, *, send, blind):
    """Rank already-admitted public selections for the declared mainline."""
    if request.observation.observer != 0:
        return False
    cards = {c.ref: (c.zone, c.card_id) for c in (*request.observation.cards, *request.selection_choices)
             if c.controller == 0}
    cards.update({c.ref: ('deck', c.card_id) for c in request.search_choices})
    has_kit = any(c.zone == 'monster' and c.card_id == KIT for c in request.observation.cards if c.controller == 0)
    if has_kit and request.prompt.message == 14:
        return action.value == SEND_TO_GRAVE_OPTION
    if action.details and action.details.operation in ('remove', 'cancel'):
        return False
    choices = [cards[ref] for ref in action.card_refs if ref in cards]
    if action.kind == 'select':
        return (('deck', send if has_kit else MERRLI) in choices
                or (has_kit and blind and ('graveyard', MERRLI) in choices)
                or (not has_kit and ('extra', KIT) in choices))
    return (blind and request.prompt.message == 16 and action.kind == 'activate'
            and ('graveyard', KIT) in choices)


def confirmed_supply(native):
    """Check the two resolved quantities and declared own state, never use hit IDs."""
    evidence = native.get('route_evidence', {})
    scope = evidence.get('basic_cb_scope', {})
    known = {(row['zone'], row['card_id']): row['quantity'] for row in scope.get('known_outputs', ())
             if row['zone'] not in ('extra', 'deck')}
    if (known != {('monster', MERRLI): 1, ('graveyard', KIT): 1}
            or native.get('starting_condition', {}).get('requires_opening_hand') != [REINO]):
        return None
    links, quantities, blocked = {}, {}, set()
    active = None
    deck_moves, shuffled = [], False
    opening_delivered, own_actions_started = False, False
    outbound = (MERRLI, 1, 16)
    returned_materials = {(REINO, 4, 1), (MERRLI, 16, 1)}
    for event in evidence.get('core_event_audit_not_policy_input', ()):
        kind, link = event['kind'], event.get('link')
        if kind == 70 and event.get('player') == 0:
            own_actions_started = True
            code, description = event.get('public_card'), event.get('description', 0)
            links[link] = code, (description % 16 + 1 if isinstance(description, int) and description >= 10000 else None)
        elif kind in (75, 76):
            blocked.add(link)
        elif kind == 72:
            active = link
            quantities[link] = 0
        elif kind == 32 and event.get('player') == 0:
            shuffled = True
        elif kind == 90 and event.get('player') == 0 and event.get('count', 0) > 0:
            # The controlled initializer may emit a normal DRAW packet for the
            # declared hand before any own actions or Main Deck movements.
            if opening_delivered or own_actions_started or event['count'] != 1:
                return None
            opening_delivered = True
        elif kind == 50 and event.get('player') == 0:
            own_actions_started = True
            origin, destination = event.get('from_zone'), event.get('to_zone')
            if (origin, destination) == (1, 16) and active in links and links[active] in ((MERRLI, 1), (KIT, 3)):
                quantities[active] += 1
                if not event.get('reason', 0) & 0x40:
                    return None
            elif (origin == 1) != (destination == 1):
                deck_moves.append((event.get('public_card'), origin, destination))
                shuffled = False
        elif kind == 73:
            active = None
            stock_confirmed = (len(deck_moves) == 4 and deck_moves[0] == deck_moves[-1] == outbound
                               and set(deck_moves[1:3]) == returned_materials and shuffled)
            if (links == {1: (KIT, 3), 2: (MERRLI, 1)} and quantities == {1: 5, 2: 3}
                    and not blocked and link == 1 and stock_confirmed):
                return [dict(card_id=MERRLI, effect_index=1, quantity=3),
                        dict(card_id=KIT, effect_index=3, quantity=5)]
        elif kind == 74:
            links, quantities, blocked = {}, {}, set()
            active = None
    return None


def estimate_endpoints(deck, rows, native, *, deadline, samples=SAMPLES):
    batches = confirmed_supply(native)
    if batches is None:
        return dict(profile=PROFILE, status='unestimated', reason='expected_native_supply_not_confirmed')
    stock, extra = list(deck.main), Counter(deck.extra)
    stock.remove(MERRLI)
    first, extended, count, first_resources, extended_resources = sample_endpoints(
        stock, extra, MERRLI, rows, trials=samples, seed=7, deadline=deadline)
    if not count:
        return dict(profile=PROFILE, status='unestimated', reason='inference_budget_exhausted', batches=batches)

    def estimate(hits):
        return dict(hits=hits, probability=hits / count if hits else None,
                    status='estimated' if hits else 'not_seen')

    endpoints = []
    for target in (*RESOURCE_ENDPOINTS, *dict.fromkeys(deck.extra)):
        if isinstance(target, int):
            label = dict(kind='extra_summon', card_id=target)
            if target not in EXTRA_ENDPOINTS:
                endpoints.append(dict(label, status='uncovered'))
                continue
        else:
            if (not MAIN_NEEDED.get(target, set()) <= set(stock)
                    or target == SHUFFLE and not {KELDO, MUDORA}.intersection(stock)):
                endpoints.append(dict(kind=target, status='component_not_in_main'))
                continue
            label = dict(kind=target)
        endpoints.append(dict(label, first_window=estimate(first[target]), after_continuation=estimate(extended[target])))
    return dict(profile=PROFILE, status='estimated' if count == samples else 'sample_budget_limited',
                method='own_inventory_sampling', samples=count, deck_cards_before_mill=len(stock),
                batches=batches, opening=[REINO], opponents_considered=False, full_random_routes_enumerated=False,
                resource_score=dict(first_window=average_resource_score(first_resources),
                                    after_continuation=average_resource_score(extended_resources)),
                endpoints=endpoints)


def _grave_draws(stock, catalog, used_codes, deadline):
    """One fresh, unconditional self draw triggered by being milled by effect."""
    result = {}
    for code in stock:
        if time.monotonic() >= deadline:
            break
        if code in used_codes:
            continue
        for record in catalog.effect_records(code):
            trigger, operations = record['trigger'], record['operations']
            if (trigger.get('event') != 'sent_to_grave' or trigger.get('zone') != 'grave'
                    or trigger.get('reason') not in (None, 'effect') or trigger.get('origin') not in (None, 'deck')
                    or trigger.get('additional_conditions') != 'none_in_recognized_activation_clause'
                    or record['conditions'].get('status') != 'recognized' or record.get('unknown')
                    or any(record.get(k) for k in ('costs','targets','restrictions','card_restrictions',
                                                   'activation_requirements','activation_state_conditions'))
                    or any(limit.get('status') != 'known' or limit.get('scope') not in
                           ('same_name_shared_effects','same_name_all_effects','same_name_effect','this_card_effect')
                           or limit.get('maximum',0) < 1 for limit in record.get('count_limits', ()))
                    or len(operations) != 1):
                continue
            op = operations[0]
            if (op['kind'] == 'draw' and op.get('owner') == 'self' and op.get('from_zones') == ['deck']
                    and op.get('reason') == 'effect' and type(op.get('quantity')) is int and op['quantity'] > 0
                    and not op.get('depends_on') and not op.get('optional')):
                result[code] = max(result.get(code,0), op['quantity'])
    return result


def estimate_supply_window(deck, route, native, *, deadline, samples=128, assets=None):
    """Estimate physical end-zone resources after fixed, native-confirmed random transfers.

    The native audit supplies counts and provenance. Sample identities come
    exclusively from the candidate inventory. Never turn an unseen combo
    continuation into a proven summon or interruption.
    """
    from .route_search import effect_goal_witness
    evidence = native.get('route_evidence', {})
    scope = evidence.get('basic_cb_scope', {})
    events = evidence.get('core_event_audit_not_policy_input', ())
    observation = evidence.get('final_observation', {})
    effects = {e['order']:e for e in evidence.get('basic_cb_resource_effects', ())}
    held = sum(item['quantity'] for item in scope.get('known_outputs', ()) if item['zone'] == 'hand')
    bodies = sum(item['quantity'] for item in scope.get('known_outputs', ()) if item['zone'] == 'monster')
    terminal = route['kind'] != 'effect_resolution' and any(item['zone'] == 'monster' and
        item['card_id'] == route['card_id'] and item['quantity'] > 0 for item in scope.get('known_outputs', ()))
    def unknown(reason):
        return dict(profile=STOCK_PROFILE, status='unestimated', reason=reason)
    batches, observed_effects = [], set()
    for step in scope.get('steps', ()):
        outputs = step.get('random_outputs', ())
        if not outputs:
            continue
        if len(step.get('card_ids', ())) != 1:
            return unknown('ambiguous_random_effect')
        code, index = step['card_ids'][0], effects.get(step['order'], {}).get('effect_index')
        payments = [op for op in outputs if op.get('phase') == 'activation_payment']
        if payments:
            payment = payments[0]
            paid = [e for e in events if e.get('player') == 0 and e['kind'] == 50 and e.get('reason',0) & 0x80
                    and e.get('from_zone') == 1 and e.get('to_zone') == 32]
            actors = [e.get('public_card') for e in events if e['kind'] == 70 and e.get('player') == 0]
            if (len(payments) != 1 or actors != [code] or payment.get('kind') != 'banish'
                    or payment.get('reason') != 'cost' or payment.get('from_zones') != ['deck']
                    or payment.get('random') is not True or payment.get('owner') != 'self'
                    or not paid or len(paid) != payment.get('quantity')):
                return unknown('random_payment_unconfirmed')
            batches.append(dict(card_id=code,effect_index=index,zone='banished',quantity=len(paid),reason='cost'))
        resolved = [op for op in outputs if op.get('phase') == 'resolution']
        if len(resolved) != 1 or len(outputs) != len(payments) + len(resolved):
            return unknown('ambiguous_random_resolution')
        op = resolved[0]
        kind = op['kind']
        if (op.get('phase') != 'resolution' or op.get('reason') != 'effect' or op.get('owner') != 'self'
                or op.get('optional') or type(op.get('quantity')) is not int or op['quantity'] <= 0
                or not (kind == 'draw' or kind in ('mill', 'send_grave') and op.get('random') is True
                        and op.get('to_zone') in ('grave', 'graveyard') and op.get('from_zones') == ['deck'])):
            return unknown('unsupported_random_transfer')
        if type(index) is not int or (code, index) in observed_effects:
            return unknown('ambiguous_random_resolution')
        observed_effects.add((code, index))
        objective = dict(kind='draw' if kind == 'draw' else 'mill', minimum=op['quantity'], effect_index=index)
        witness = effect_goal_witness(dict(card_id=code, effect_objective=objective), events)
        if not witness or witness['quantity'] != op['quantity']:
            return unknown('random_supply_unconfirmed')
        batches.append(dict(card_id=code, effect_index=index, zone='hand' if kind == 'draw' else 'graveyard',
                            quantity=witness['quantity'], reason='effect'))
    fixed = resource_bundle(int(terminal), held, 0, max(0, bodies - int(terminal)))
    if not batches:
        if route.get('effect_objective', {}).get('kind') in ('draw','mill'):
            return unknown('random_supply_unconfirmed')
        return dict(status='deterministic', resource_score=average_resource_score({fixed:1}))
    # A later top-deck arrangement or return from a random destination
    # changes the conditional stock. Keep its probabilities open.
    if any(op.get('kind') in ('reorder', 'reorder_deck', 'excavate', 'top_deck', 'place_deck_top', 'reveal', 'reveal_deck', 'return_deck')
           for step in scope['steps'] for op in step.get('operations', ())):
        return unknown('ordered_deck_window')
    stock = Counter(deck.main)
    for item in scope.get('known_outputs', ()):
        if item['zone'] not in ('extra', 'deck') and item['card_id'] in stock:
            stock[item['card_id']] -= item['quantity']
    size = sum(b['quantity'] for b in batches)
    counts = observation.get('deck_counts', ())
    if (not counts or min(stock.values(), default=0) < 0 or stock.total() != counts[0] + size
            or observation.get('observer') != 0 or not observation.get('hand_counts')
            or observation['hand_counts'][0] != held + sum(b['quantity'] for b in batches if b['zone'] == 'hand')):
        return unknown('remaining_stock_unconfirmed')
    sampled = list(stock.elements())
    drawn = sum(b['quantity'] for b in batches if b['zone'] == 'hand')
    bonuses = {}
    if (assets is not None and any(b['zone'] == 'graveyard' for b in batches)
            and not any(item['zone'] in ('monster','spell_trap') for item in scope.get('known_outputs', ()))
            and not any(effect.get('restrictions') for effect in effects.values())):
        from .effect_mechanisms import MechanismCatalog
        catalog = MechanismCatalog(assets, tuple(+stock))
        used_codes = {e['public_card'] for e in events if e['kind'] == 70 and e.get('public_card')}
        bonuses = _grave_draws(+stock,catalog,used_codes,deadline)
    rng, hits, scores, continuation_hits = random.Random(7), Counter(), Counter(), Counter()
    for _ in range(samples):
        if time.monotonic() >= deadline:
            break
        cards = iter(rng.sample(sampled, size))
        reached = {(b['zone'], next(cards)) for b in batches for _ in range(b['quantity'])}
        hits.update(reached)
        continuations = {c for zone,c in reached if zone == 'graveyard' and c in bonuses
                         and bonuses[c] <= len(sampled) - size}
        continuation_hits.update(continuations)
        # Choose a single attainable continuation; shared limits and competing
        # effects cannot turn mutually exclusive draws into a larger bundle.
        gain = max((bonuses[c] for c in continuations), default=0)
        scores[resource_bundle(int(terminal), held, drawn + gain, max(0, bodies - int(terminal)))] += 1
    count = scores.total()
    if not count:
        return unknown('inference_budget_exhausted')
    return dict(profile=STOCK_PROFILE, status='estimated' if count == samples else 'sample_budget_limited',
                method='own_inventory_sampling', samples=count, seed=7, deck_cards_before_transfer=len(sampled),
                batches=batches, opponents_considered=False, further_activations='one_unconditional_grave_draw',
                continuation_endpoints=[dict(kind='grave_draw',card_id=c,quantity=n,hits=continuation_hits[c],
                                             probability=continuation_hits[c]/count) for c,n in sorted(bonuses.items())],
                resource_score=average_resource_score(scores), endpoints=[
                    dict(zone=zone, card_id=c, hits=hits[zone,c], probability=hits[zone,c]/count)
                    for zone in sorted({b['zone'] for b in batches}) for c in sorted(+stock)])
