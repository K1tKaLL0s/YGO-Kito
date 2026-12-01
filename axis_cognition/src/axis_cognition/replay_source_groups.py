"""Keep related replay seats together before deduplication or split assignment."""
from collections import Counter, defaultdict
from contextlib import closing, nullcontext
import json
from pathlib import Path
import sqlite3

from networkx.utils import UnionFind

from .contracts import canonical_digest


def partition_replay_seats(records, store, *, rng, holdout_names=(), links=(), deck_index=None):
    seats = {}
    components = UnionFind()
    first_owner = {}
    inventories = {}
    reserved = set()

    def bind(key, seat_id):
        components.union(first_owner.setdefault(key, seat_id), seat_id)

    database = (closing(sqlite3.connect(Path(deck_index).resolve().as_uri() + '?mode=ro', uri=True))
                if deck_index is not None else nullcontext(None))
    with database as index:
        for replay in records:
            if replay.get('status') != 'ok':
                continue
            match = replay['replay_sha256']
            for seat, deck in enumerate(replay['decks']):
                identity = f'yrp:{match}:{seat}'
                if Path(replay['path']).name in holdout_names:
                    reserved.add(identity)
                if identity in seats:
                    continue
                bind(('match', match), identity)
                counts = Counter()
                by_zone = Counter()
                sections = {}
                canonical = {}
                unknown = set()
                setcodes = Counter()
                for zone in ('main', 'extra', 'side'):
                    sections[zone] = deck.get(zone)
                    if sections[zone] is None:
                        continue
                    zone_counts = Counter()
                    for code, quantity in sections[zone]:
                        if type(code) is not int or code <= 0 or type(quantity) is not int or quantity <= 0:
                            raise ValueError('replay deck requires positive card IDs and quantities')
                        fact = store.get(code)
                        aid = (fact.alias or code) if fact else code
                        if fact is None:
                            unknown.add(code)
                        zone_counts[aid] += quantity
                        by_zone[zone, aid] += quantity
                        if zone != 'side':
                            counts[code] += quantity
                            if fact:
                                for sc in fact.archetype_setcodes:
                                    setcodes[sc] += quantity
                    canonical[zone] = sorted(zone_counts.items())
                dominant = min(setcodes, key=lambda sc: (-setcodes[sc], sc)) if setcodes else None
                if dominant is not None:
                    bind(('dominant_setcode', dominant), identity)
                deck_key = canonical_digest(canonical)
                index_row = None
                if sections['main'] is not None and sections['extra'] is not None:
                    bind(('observed_inventory', deck_key), identity)
                    if index is not None:
                        key = json.dumps([canonical['main'], canonical['extra']], separators=(',', ':'))
                        result = index.execute('SELECT rowid FROM decks WHERE identity=?', (key,)).fetchone()
                        index_row = result[0] if result else None
                        if index_row is not None:
                            bind(('index_row', index_row), identity)
                    inventories.setdefault(deck_key, (identity, by_zone, set(canonical)))
                seats[identity] = dict(record_id=identity, match_id=match, seat=seat, path=replay['path'],
                    deck=sections, counts=dict(counts), unknown_cards=sorted(unknown), deck_identity=deck_key,
                    observed={zone: value is not None for zone, value in sections.items()}, index_row=index_row,
                    dominant_setcode=dominant, setcodes=sorted(setcodes))

    for link in links:
        if link.get('kind') not in ('variant', 'comparison') or any(link.get(k) not in seats for k in ('left', 'right')):
            raise ValueError('variant/comparison link must identify two observed seats')
        components.union(link['left'], link['right'])

    # Two replacements, insertions or deletions across observed zones. An
    # unrecorded Side supplies no differences. Explicit known Sides do.
    previous = []
    for identity, inventory, observed in inventories.values():
        for other_id, other, other_observed in previous:
            if components[identity] == components[other_id]:
                continue
            zones = observed & other_observed
            if any(abs(sum(n for (z, _), n in inventory.items() if z == zone)
                       - sum(n for (z, _), n in other.items() if z == zone)) > 2 for zone in zones):
                continue
            added = sum(n for (zone, _), n in (inventory - other).items() if zone in zones)
            removed = sum(n for (zone, _), n in (other - inventory).items() if zone in zones)
            if max(added, removed) <= 2:
                components.union(identity, other_id)
        previous.append((identity, inventory, observed))

    groups = defaultdict(list)
    for identity in seats:
        groups[components[identity]].append(identity)
    partitions = {}
    for members in groups.values():
        group = 'replay:' + canonical_digest(sorted(members))[:24]
        for key in members:
            seats[key]['source_group_id'] = group
        partitions[group] = 'reserved' if reserved.intersection(members) else None
    candidates = sorted(g for g, partition in partitions.items() if partition is None)
    rng.shuffle(candidates)
    count = len(candidates)
    train_end = min(max(1, int(.75 * count)), max(1, count - 2))
    dev_end = min(max(train_end + 1, int(.9 * count)), max(2, count - 1))
    for i, group in enumerate(candidates):
        partitions[group] = 'train' if i < train_end else 'dev' if i < dev_end else 'calibration'
    for row in seats.values():
        row['split'] = partitions[row['source_group_id']]
    return list(seats.values())
