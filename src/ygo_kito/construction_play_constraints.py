"""Check original play requirements against a candidate's locked rule witnesses."""
from collections import Counter, defaultdict
from copy import deepcopy

from .build_contracts import digest
from .card_identity import canonical_card_id
from .validation import ContractError, array, fields, integer, member, text


def apply_play_constraints(goal, request, pool, rows):
    play = request.get("play_constraints")
    if not play:
        return
    goal["play_constraints"] = deepcopy(play)
    for target in play.get("endboard", {}).get("cards", ()):
        if target["strength"] == "excluded":
            continue  # An excluded terminal may still be used on its way there.
        code = canonical_card_id(rows, target["card_id"])
        prints = [c for c in pool if canonical_card_id(rows, c) == code]
        if not prints:
            if target["strength"] == "required":
                raise ContractError("required end-board card absent from the period pool")
            continue
        predicate = dict(id="request-card-"+str(code), zones=["main", "extra"],
                         predicate=dict(field="card_ids", value=prints))
        if target["strength"] == "required":
            goal["constraints"].append(dict(predicate, minimum=1, maximum=3))
        else:
            goal["preferences"].append(dict(predicate, weight=1.0))


def validate_play_constraints(value):
    fields(value, set(), {"opening", "single_card_dependency", "endboard"})
    if not value:
        raise ContractError("empty play requirements")
    if "opening" in value:
        row = fields(value["opening"], {"modes", "relation", "source"})
        modes = array(row["modes"], "opening modes")
        if not 1 <= len(modes) <= 2 or len(set(modes)) != len(modes):
            raise ContractError("opening modes must be distinct")
        for mode in modes:
            member(mode, "opening mode", ("one_card", "pseudo_one_card"))
        member(row["relation"], "opening relation", ("any_of", "all_of"))
        text(row["source"], "opening wording")
    if "single_card_dependency" in value:
        row = fields(value["single_card_dependency"], {"strength", "source"})
        member(row["strength"], "card dependence", ("preference", "required"))
        text(row["source"], "dependency wording")
    if "endboard" in value:
        board = fields(value["endboard"], {"cards", "interruptions"})
        cards = array(board["cards"], "end-board cards")
        counts = array(board["interruptions"], "end-board interruption counts")
        if not cards and not counts:
            raise ContractError("empty end-board condition")
        names = {}
        for card in cards:
            fields(card, {"name", "card_id", "strength", "source"}, {"require_active_effect"})
            integer(card["card_id"], "end-board card identity", 1, 0xffffffff)
            text(card["name"], "end-board card name")
            text(card["source"], "end-board wording")
            member(card["strength"], "end-board card requirement", ("required", "preferred", "excluded"))
            if card["name"] in names or type(card.get("require_active_effect", False)) is not bool:
                raise ContractError("invalid end-board card condition")
            names[card["name"]] = card
        for count in counts:
            fields(count, {"count", "comparison", "scope", "source"}, {"excluding_card"})
            integer(count["count"], "end-board count", 0)
            text(count["source"], "end-board count wording")
            member(count["comparison"], "end-board count operator", ("at_least", "exactly"))
            member(count["scope"], "end-board count scope", ("total", "other"))
            if count["scope"] == "other":
                if names.get(count.get("excluding_card"), {}).get("strength") != "required":
                    raise ContractError("additional interruptions need an identified reference card")
            elif "excluding_card" in count:
                raise ContractError("total interruptions cannot exclude a card")


def _passive_effects(quality, codes):
    """Index fully decoded callback-free opposing continuous restrictions."""
    by_key = {e["record"]["effect_key"]: e["record"] for detail in quality.get("coverage_details", {}).values()
              for e in detail.get("effects", ()) if isinstance(e.get("record"), dict) and "effect_key" in e["record"]}
    known = defaultdict(set)
    complete = not quality.get("rule_source_error")
    for code in codes:
        classified = quality.get("static_rules", {}).get(str(code))
        if not classified or classified.get("diagnostics") or "registrations" not in classified:
            complete = False
            continue
        for item in classified["registrations"]:
            record = by_key.get(item.get("effect"))
            if (item["status"] != "function" or item.get("coarse") or not record or record.get("unknown")
                    or record.get("trigger", {}).get("event") != "continuous"
                    or record["trigger"].get("opposing_player_range") != 1
                    or record["trigger"].get("zone") != "field" or item["rule"].get("callbacks") != {}
                    or not item["rule"].get("property", 0) & 0x20000  # EFFECT_FLAG_PLAYER_TARGET
                    or not record.get("operations")):
                complete = False
                continue
            for op in record["operations"]:
                if (op.get("owner") == "opponent" and op.get("phase") == "continuous"
                        and op.get("kind", "").startswith("prevent_")):
                    known[code].add(op["kind"])
                else:
                    complete = False
    return known, complete


def _route_witness(receipt, deck_sha, deck, rows, passive, passive_complete):
    query = receipt.get("query", {})
    prefix = receipt.get("stock_prefix")
    chain = receipt.get("chain") or {}
    direct = (query.get("setup") == "opening_board" and receipt.get("status") == "opening_board_observed"
              and query.get("card") in {c["card_id"] for c in receipt.get("opening_board") or ()})
    if (receipt.get("deck_sha256") != deck_sha or query.get("seat") != 0 or query.get("side_swaps")
            or not query.get("opening") or Counter(query["opening"]) - Counter(deck.main)):
        return None
    if not direct and (receipt.get("status") != "settled" or not receipt.get("resolved") or not prefix
                       or prefix.get("opening") != query["opening"] or chain.get("turn") not in (1, 2)):
        return None
    identity = lambda c: canonical_card_id(rows, c)
    hand = tuple(sorted(map(identity, query["opening"])))
    # Keep all physical dependencies of this replay, including paid/selected
    # resources. Two different starters that both require the same card do
    # not establish independence.
    needed = {*hand, identity(query["card"])}
    needed.update(identity(m["card"]) for m in (prefix or {}).get("prepared_moves", ()))
    for event in receipt.get("native_executions", ()):
        for stock in event.get("stock") or ():
            needed.add(identity(stock["card"]))
    board = receipt.get("opening_board")
    active = defaultdict(set)
    if board is not None:
        for card in board:
            if card["zone"] == "monster" and card["disabled"] is False:
                for kind in passive.get(card["card_id"], ()):
                    active[("continuous", kind)].add(identity(card["card_id"]))
    # Negation plus destruction resolving on the same link is one response.
    if board is not None and query.get("setup") == "response" and chain.get("turn") == 2:
        if any(move.get("kind") in ("negate", "negate_summon", "destroy", "banish", "return")
               and move.get("reason") == "effect" for move in receipt.get("field_moves", ())):
            active[("response", chain["opened"])].add(identity(query["card"]))
    # A missing public effect, unpriced activation, or unsupported registration
    # leaves the upper bound open. Observing N usable responses proves >= N.
    costs = {identity(e["public_card"]) for e in receipt.get("payments", ())
             if e.get("kind") == 50 and e.get("from_zone") == 2 and e.get("player") == 0 and e.get("public_card")}
    return dict(id=receipt["receipt"], hand=hand, needed=needed, costs=costs, direct=direct,
                board=None if board is None else {identity(c["card_id"]) for c in board},
                active=active, exact=board is not None and passive_complete
                and all(c["zone"] == "monster" and c["disabled"] is not None for c in board))


def _board_matches(board, witness, rows):
    required = [row for row in board["cards"] if row["strength"] != "preferred"]
    if (required or board["interruptions"]) and witness["board"] is None:
        return False
    ids = {c["name"]: canonical_card_id(rows, c["card_id"]) for c in board["cards"]}
    active = witness["active"].values()
    for card in required:
        code = ids[card["name"]]
        if (code in witness["board"]) != (card["strength"] == "required"):
            return False
        if card.get("require_active_effect") and not any(code in sources for sources in active):
            return False
    for count in board["interruptions"]:
        excluded = ids.get(count.get("excluding_card"))
        available = sum(bool(sources - {excluded}) for sources in active)
        if available < count["count"] or (count["comparison"] == "exactly"
                and (not witness["exact"] or available != count["count"])):
            return False
    return True


def play_constraint_receipt(task, deck, rows, quality):
    play = task.goal["play_constraints"]
    deck_sha = digest(deck.to_dict())
    bound = (quality and quality.get("task_sha256") == task.sha256 and quality.get("deck_sha256") == deck_sha
             and (quality.get("native_rule_evidence") or {}).get("authority") == "locked_period_core")
    quality = quality if bound else {}
    passive, complete = _passive_effects(quality, set(deck.main + deck.extra))
    witnesses = [w for receipt in quality.get("native_rule_evidence", {}).get("receipts", ())
                 if (w := _route_witness(receipt, deck_sha, deck, rows, passive, complete)) is not None]
    board = play.get("endboard", {"cards": [], "interruptions": []})
    hard_board = any(c["strength"] != "preferred" for c in board["cards"]) or bool(board["interruptions"])
    matching = [w for w in witnesses if _board_matches(board, w, rows)]
    reasons = []
    if hard_board and not matching:
        reasons.append("endboard_witness_missing")
    opening = play.get("opening")
    if opening:
        starters = defaultdict(list)
        pairs = defaultdict(lambda: defaultdict(list))
        stock = Counter(canonical_card_id(rows, c) for c in deck.main)
        for w in matching:
            if w["direct"] and not hard_board:
                continue
            hand = w["hand"]
            if len(hand) == 1:
                starters["one_card"].append(w)
            elif len(hand) == 2:
                for first, second in (hand, hand[::-1]):
                    if second in w["costs"]:
                        pairs[first][second].append(w)
        # A specific two-card combination is insufficient. Every possible
        # second card in this actual Main must admit a compatible witness.
        for first, fillers in pairs.items():
            possible = {c for c, n in stock.items() if n > int(c == first)}
            if possible and possible <= fillers.keys():
                starters["pseudo_one_card"].extend(w for c in possible for w in fillers[c])
        modes = [bool(starters[m]) for m in opening["modes"]]
        if not (all(modes) if opening["relation"] == "all_of" else any(modes)):
            reasons.append("opening_witness_missing")
        matching = [w for m in opening["modes"] for w in starters[m]]
    dependency = play.get("single_card_dependency")
    common = set.intersection(*(w["needed"] for w in matching)) if matching else None
    if dependency and dependency["strength"] == "required" and common != set():
        reasons.append("independent_route_witnesses_missing")
    return dict(task_sha256=task.sha256, deck_sha256=deck_sha, requirements=play,
                status="pending" if reasons else "passed", reasons=reasons,
                verified_routes=sorted({w["id"] for w in matching}),
                common_required_cards=sorted(common) if common is not None else None)
