"""Own-card use from a game's effective list and visible native settlement."""

from collections import defaultdict

from .build_contracts import DeckParts, digest
from .contracts import Observation
from .validation import ContractError


# Locked core common.h movement-reason flags.
REASON_MATERIAL = 0x8
REASON_COST = 0x80
SUMMON_ATTEMPTS = (60, 62, 64)
SUMMON_CONFIRMED = (61, 63, 65)
OFFER_KINDS = ("activate", "attack", "summon", "special_summon", "yes")


def _slot(location, code):
    return (location.controller, location.zone, location.sequence, code)


def game_card_use(deck, observation, steps):
    if not isinstance(deck, DeckParts) or not isinstance(observation, Observation):
        raise ContractError("effective own list and terminal seat observation required")
    seat = observation.observer
    listed = set(deck.main+deck.extra)
    use, opportunities = defaultdict(list), {}
    foreign, attempts = set(), defaultdict(list)

    def used(code, event, mechanism):
        witness = {"event": event, "kind": mechanism}
        if code in listed and len(use[code]) < 4 and witness not in use[code]:
            use[code].append(witness)

    for event in observation.public_history:
        d = event.details
        if d is None:
            continue
        if d.message in SUMMON_CONFIRMED:
            for slot in attempts.pop(d.message-1, ()):
                used(slot[-1], event.event_id, "summon")
        if d.message in (40, 41, 74, 75):
            attempts.clear()
        if not event.card_ids:
            continue
        code = event.card_ids[0]
        first = d.locations[0] if d.locations else None
        if d.message == 50 and len(d.locations) == 2:
            before, after = d.locations
            mover = _slot(before, code)
            if before.zone == "monster":
                for attempt in attempts.values():
                    if mover in attempt:
                        attempt.remove(mover)
            foreign_before = mover in foreign
            foreign.discard(mover)
            if after.controller == seat and (foreign_before or before.controller != seat):
                foreign.add(_slot(after, code))
            if before.controller == seat and not foreign_before:
                reason = d.reason or 0
                if reason & REASON_MATERIAL:
                    used(code, event.event_id, "material")
                if reason & REASON_COST:
                    used(code, event.event_id, "cost")
        elif d.player == seat and (first is None or _slot(first, code) not in foreign):
            if d.message == 70:
                used(code, event.event_id, "activation")
            elif d.message in SUMMON_ATTEMPTS and first is not None:
                attempts[d.message].append(_slot(first, code))

    for step in steps:
        request = step["request"]
        if request.observation.observer != seat or request.context.seed is not None:
            raise ContractError("card use opportunities require the same seed-free seat")
        available = {card.ref: card.card_id for card in request.observation.cards
                     if card.owner == seat and card.card_id in listed}
        for action in request.actions:
            if action.kind not in OFFER_KINDS:
                continue
            for ref in action.card_refs:
                if ref in available:
                    opportunities.setdefault(available[ref], request.decision_id)
    return {"effective_deck_sha256": digest(deck.to_dict()), "listed": sorted(listed),
            "used": {str(code): values for code, values in sorted(use.items()) if values},
            "opportunities": {str(code): decision for code, decision in sorted(opportunities.items())}}


def construction_card_use(records, build_sha256, *, task_sha256=None, minimum_games=20, severe_rate=.05):
    cards = {}
    seen = {}
    for record in records:
        game = record.get("card_use")
        if (record.get("status") != "completed" or not game or game.get("construction_sha256") != build_sha256
                or (task_sha256 is not None and game.get("task_sha256") != task_sha256)):
            continue
        key = (record["match_id"], record["game_number"])
        if key in seen:
            if seen[key] != game:
                raise ContractError("conflicting card-use evidence for the same small game")
            continue
        seen[key] = game
        for code in game["listed"]:
            use, offer = game["used"].get(str(code)), game["opportunities"].get(str(code))
            row = cards.setdefault(code, {"card_id": code, "listed_games": 0, "used_games": 0,
                                          "known_opportunity_games": 0, "examples": []})
            row["listed_games"] += 1
            row["used_games"] += bool(use)
            row["known_opportunity_games"] += bool(use or offer)
            if (use or offer) and len(row["examples"]) < 3:
                example = {"match_id": key[0], "game_number": key[1], "use": use, "offered_in": offer}
                artifact_id = (record.get("data") or {}).get("artifact_id")
                if artifact_id is not None:
                    example["artifact_id"] = artifact_id
                row["examples"].append(example)
    report = []
    for code, row in sorted(cards.items()):
        row["use_rate"] = row["used_games"]/row["listed_games"]
        row["severely_low"] = (row["listed_games"] >= minimum_games and row["known_opportunity_games"] >= 5
                               and row["use_rate"] <= severe_rate)
        report.append(row)
    return {"construction_sha256": build_sha256, "completed_games": len(seen), "minimum_listed_games": minimum_games,
            "minimum_known_opportunity_games": 5, "severe_use_rate_threshold": severe_rate,
            "cards": report, "severely_low_cards": [row for row in report if row["severely_low"]]}
