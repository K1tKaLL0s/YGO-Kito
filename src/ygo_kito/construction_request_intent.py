"""Read construction requirements before the build task's executable subset."""
from datetime import date
import re
import unicodedata

from .build_intent import DEFAULT_LEXICON, classify_build_intent
from .course_construction_request import (
    _CARD_COUNT, _COMPETITIVE_GOAL, _NEGATED_BUILD, _NEGATED_GOAL, _OTHER_OPERATION,
    _PERIOD_PATTERNS, _checked_text, _parse_course_request, validate_construction_request,
)
from .validation import ContractError, text as validate_text

_LATEST = re.compile(
    r"最新\s*(?:の\s*)?(?:OCG\s*)?(?:環境|环境|禁限卡表|リミットレギュレーション|卡池)"
    r"|(?:the\s+)?(?:latest|current)\s+(?:OCG\s+)?(?:format|environment|banlist)", re.I,
)
_OPENING = re.compile(
    r"(?P<pseudo>[伪偽]一[卡枚]动|(?:準|擬似)\s*[1１一]枚初動|pseudo[- ]one[- ]card(?:\s+starter)?)"
    r"|(?P<single>单卡动|一卡动|[1１一]枚初動|\bone[- ]card(?:\s+starter)?)", re.I,
)
_ALTERNATIVE = re.compile(r"或者|或|または|もしくは|若しくは|\bor\b|[/／]", re.I)
_TOGETHER = re.compile(r"同时|两种都|両方|\bboth\b", re.I)
_RELIANCE = re.compile(
    r"(?P<soft>(?:尽可能|尽量)[^，。；\n]{0,16}?不(?:去)?依赖[^，。；\n]{0,10}?(?:特定卡片|指定卡片|特定卡|指定卡)"
    r"|(?:minimi[sz]e|reduce)\s+(?:the\s+)?dependen(?:ce|cy)\s+on\s+(?:any\s+)?one\s+specific\s+card"
    r"|できるだけ[^、。\n]{0,30}?特定の[1１一]枚に依存せず)"
    r"|(?P<hard>(?:不得|禁止|不能)\s*依赖[^，。；\n]{0,12}?(?:特定卡片|指定卡片|特定卡|指定卡)"
    r"|must not depend on (?:any\s+)?one\s+specific\s+card"
    r"|特定の[1１一]枚に依存しないこと)", re.I,
)
_END_BOARD = re.compile(r"终场(?:中)?|最终盘面|最終盤面|終盤面|\b(?:end[- ]board|final board)\b", re.I)
_STOP = r"(?=\s*(?:以及|(?:和|与|\band\b)(?=\s*(?:至少|恰好|正好|另有|at least|exactly))|と(?=[、，,])|[、，,。.;；!?！？\n]|$))"
_NAME = r"(?P<name>[^、，,。.;；!?！？\n]{1,64}?)"
_CARD_PATTERNS = (
    ("excluded", re.compile(
        r"(?:不要(?:放|有|包含)|不得(?:有|包含)|不能(?:有|包含)|must not (?:include|contain)|do not (?:include|put))\s*"
        + _NAME + _STOP, re.I)),
    ("preferred", re.compile(
        r"(?:最好(?:有|包含)|尽量(?:有|包含)|prefer(?:ably)?\s+(?:to\s+)?(?:include|contain|have))\s*"
        + _NAME + _STOP, re.I)),
    ("preferred", re.compile(r"^\s*(?:に(?:は)?)?\s*" + _NAME + r"(?:は|を)?(?:できれば|可能なら)(?:入れたい|採用したい|置きたい)")),
    ("required", re.compile(
        r"(?:必须(?:有|包含)|包含|至少有|must (?:include|contain|have)|(?:should|needs to) (?:include|contain|have)|include|contain)"
        r"\s*" + _NAME + _STOP, re.I)),
    ("required", re.compile(r"^\s*(?:に(?:は)?)\s*" + _NAME + r"と(?=[、，,])")),
)
_CARD_BEFORE_BOARD = re.compile(
    r"\b(?P<marker>require|must (?:include|have)|prefer (?:to include|to have)|exclude)\s+"
    + _NAME + r"\s+(?:on|in)\s+the\s*$", re.I,
)
_NUMBER = r"[0-9０-９]+|[零〇一二两兩三四五六七八九十]{1,3}|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten)\b"
_MODIFIER = r"至少|不低于|恰好|正好|at least|no fewer than|exactly|ちょうど"
_COUNTS = (
    re.compile(rf"(?:(?P<before>{_MODIFIER})\s*)?(?P<number>{_NUMBER})\s*(?:个|個|次|つ|回)?"
               r"\s*(?P<after>以上)?\s*(?:の)?\s*(?P<other>其他|另外|额外|別の|other|additional)?"
               r"\s*(?:可用\s*)?(?:阻抗|妨害|interruptions?\b)", re.I),
    re.compile(rf"妨害(?:は|が)?(?:合計(?:で)?)?\s*(?P<before>ちょうど)?"
               rf"\s*(?P<number>{_NUMBER})\s*(?:つ|回|個)?\s*(?P<after>以上)?\s*(?:必要|必須)"),
    re.compile(rf"阻抗(?:总数|总计|合计)\s*(?P<before>{_MODIFIER})\s*"
               rf"(?P<number>{_NUMBER})\s*(?:个|次)?\s*(?P<after>以上)?"),
)
_OTHER = re.compile(r"其他|另外|额外|另有|別に|別の|\b(?:other|additional|besides)\b", re.I)
_TOTAL = re.compile(r"总数|总计|合计|合計|\b(?:total|including)\b", re.I)
_NEGATED_COUNT = re.compile(
    r"(?:不要|不能|不应|不得|并非|不是|禁止)\s*(?:有|达到)?\s*$"
    r"|\b(?:not|never|without)\s+(?:(?:have|include|contain|reach)\s+)?$"
    r"|^\s*(?:ではない|は不可|は認めない|は避け)", re.I)
_NAMED_AXIS = re.compile(
    r"\b(?:built around|centered on|based on)\s+(?P<after>.+?)(?=\s+(?:in|for|using|with)\b|[.,;!?\n]|$)"
    r"|(?P<before>[^\s、。,.]{1,36})(?:を軸に|を中心に)", re.I)
_DIGITS = dict(zip("零一二三四五六七八九", range(10)), 〇=0, 两=2, 兩=2)
_ENGLISH = dict(zip("zero one two three four five six seven eight nine ten".split(), range(11)))


def _number(text):
    if text.isdecimal():
        return int(text)
    if text.lower() in _ENGLISH:
        return _ENGLISH[text.lower()]
    if text in _DIGITS:
        return _DIGITS[text]
    tens, separator, units = text.partition("十")
    if separator and (not tens or tens in _DIGITS) and (not units or units in _DIGITS):
        return _DIGITS.get(tens, 1) * 10 + _DIGITS.get(units, 0)
    return None


def _environment(text, latest_environment):
    mentions = [(period, match) for period, pattern in _PERIOD_PATTERNS.items()
                if (match := pattern.search(text))]
    latest = _LATEST.search(text)
    if latest:
        mentions.append(("latest", latest))
    mentions.sort(key=lambda item: item[1].start())
    periods = [period for period, _ in mentions]
    if len(mentions) > 1:
        separators = [text[left.end():right.start()] for (_, left), (_, right) in zip(mentions, mentions[1:])]
        relation = "alternatives" if all(_ALTERNATIVE.search(part) for part in separators) else "conflicting"
        return {"mode": relation, "alternatives": periods, "period_id": None}
    if periods == ["latest"]:
        result = {"mode": "latest", "period_id": None, "source": latest.group()}
        if latest_environment is not None:
            try:
                period = latest_environment["period_id"]
                cutoff = latest_environment["release_cutoff"]
                date.fromisoformat(cutoff)
                if not re.fullmatch(r"\d{4}-(?:0[1-9]|1[0-2])", period):
                    raise ValueError
            except (KeyError, TypeError, ValueError) as error:
                raise ContractError("latest environment must provide a loaded period and release cutoff") from error
            result.update(period_id=period, release_cutoff=cutoff)
            if (section := latest_environment.get("banlist_section")) is not None:
                result["banlist_section"] = validate_text(section, "latest environment banlist section")
        return result
    return {"mode": "explicit" if periods else "unspecified", "period_id": periods[0] if periods else None}


def _opening(text):
    matches = list(_OPENING.finditer(text))
    if not matches:
        return None
    modes = list(dict.fromkeys("pseudo_one_card" if m["pseudo"] else "one_card" for m in matches))
    source = text[matches[0].start():matches[-1].end()]
    prefix = text[max(0, matches[0].start()-24):matches[0].start()]
    if re.search(r"(?:不要|不接受|禁止|without|not|no)\s*(?:a\s+)?$", prefix, re.I):
        relation = "unspecified"
    elif len(modes) == 1 or _ALTERNATIVE.search(source):
        relation = "any_of"
    elif _TOGETHER.search(text[max(0, matches[0].start()-12):matches[-1].end()+6]):
        relation = "all_of"
    else:
        relation = "unspecified"
    return {"relation": relation, "modes": modes, "source": source}


def _endboard(text, card_aliases):
    marker = _END_BOARD.search(text)
    if not marker:
        return None
    clause = text[marker.end():]
    cards = []
    selected = next(((strength, match) for strength, pattern in _CARD_PATTERNS
                     if (match := pattern.search(clause))), None)
    if selected is None:
        before_board = re.split(r"[。.;；!?！？\n]", text[:marker.start()])[-1]
        match = _CARD_BEFORE_BOARD.search(before_board)
        if match:
            marker_word = match["marker"].lower()
            strength = ("preferred" if marker_word.startswith("prefer")
                        else "excluded" if marker_word == "exclude" else "required")
            selected = strength, match
    if selected is not None:
        strength, match = selected
        name = match["name"].strip(" \t「」『』《》\"“”")
        if any(pattern.search(name) for pattern in _COUNTS):
            selected = None
    if selected is not None:
        key = unicodedata.normalize("NFKC", name).casefold()
        code = (card_aliases or {}).get(key)
        if not name or (code is not None and (type(code) is not int or not 1 <= code <= 0xffffffff)):
            raise ContractError("invalid end-board card name or catalog identity")
        cards.append({"name": name, "card_id": code, "strength": strength, "source": match.group().strip()})
    counts = []
    for pattern in _COUNTS:
        for match in pattern.finditer(clause):
            number = _number(match["number"])
            if number is None:
                continue
            modifier = (match["before"] or match["after"] or "").strip().lower()
            comparison = ("at_least" if modifier in ("至少", "不低于", "at least", "no fewer than", "以上")
                          else "exactly" if modifier in ("恰好", "正好", "exactly", "ちょうど") else "unspecified")
            # Nearby wording marks this count's scope, not the card's inclusion.
            before = re.split(r"[。;；\n]", clause[:match.start()])[-1][-20:]
            after = re.split(r"[。;；\n]", clause[match.end():])[0][:20]
            nearby = before + match.group() + after
            scope = "other" if _OTHER.search(nearby) else "total" if _TOTAL.search(nearby) or not cards else "unspecified"
            counts.append({"comparison": comparison, "count": number, "scope": scope, "source": match.group().strip()})
    if len(cards) == 1 and cards[0]["strength"] == "required":
        for count in counts:
            if count["scope"] == "other":
                count["excluding_card"] = cards[0]["name"]
                cards[0]["require_active_effect"] = True
        if counts and re.search(r"including its lock|包含其封锁|含该卡封锁|ロックを含", clause, re.I):
            cards[0]["require_active_effect"] = True
    return {"cards": cards, "interruptions": counts}


def catalog_card_aliases(rows):
    from .card_identity import canonical_card_id
    aliases = {}
    for code, row in rows.items():
        if name := row.get("name"):
            key = unicodedata.normalize("NFKC", name.strip()).casefold()
            identity = canonical_card_id(rows, code)
            aliases[key] = identity if aliases.get(key, identity) == identity else None
    return aliases


def interpret_construction_request(text, *, latest_environment=None, card_aliases=None):
    """Preserve understood requirements even when the current builder cannot execute them."""
    text = _checked_text(text)
    normalized = unicodedata.normalize("NFKC", text)
    if _NEGATED_BUILD.search(normalized.casefold()):
        raise ContractError("construction request explicitly declines building a deck")
    environment = _environment(normalized, latest_environment)
    opening = _opening(text)
    reliance = _RELIANCE.search(text)
    dependency = None if reliance is None else {
        "strength": "preference" if reliance["soft"] else "required", "source": reliance.group(),
    }
    aliases = {}
    for name, code in (card_aliases or {}).items():
        key = unicodedata.normalize("NFKC", name).casefold()
        aliases[key] = code if aliases.get(key, code) == code else None
    endboard = _endboard(text, aliases)
    # A named terminal can contain a race or archetype word without setting the deck's theme.
    axis_text = normalized.replace("ティアラメンツ", "珠泪哀歌")
    for card in (endboard or {}).get("cards", ()):
        wording = unicodedata.normalize("NFKC", card["source"]).replace("ティアラメンツ", "珠泪哀歌")
        axis_text = axis_text.replace(wording, " ", 1)
    scope = classify_build_intent(axis_text)
    terms = {term.canonical: term.kind for term in DEFAULT_LEXICON.terms}
    themes = [{"name": name, "kind": terms[name]} for name in scope.narrow_terms if name in terms]
    unresolved = []
    if environment["period_id"] is None:
        unresolved.append("environment")
    if opening and opening["relation"] == "unspecified":
        unresolved.append("opening_relation")
    if endboard and any(card["card_id"] is None for card in endboard["cards"]):
        unresolved.append("endboard_card_identity")
    if endboard and (not endboard["cards"] and not endboard["interruptions"] or any(
            "unspecified" in (count["comparison"], count["scope"]) for count in endboard["interruptions"])):
        unresolved.append("endboard_conditions")
    if endboard and endboard["interruptions"]:
        clause = text[_END_BOARD.search(text).end():]
        spans = sorted({match.span() for pattern in _COUNTS for match in pattern.finditer(clause)})
        if (any(_NEGATED_COUNT.search(clause[:a]) or _NEGATED_COUNT.match(clause[b:]) for a,b in spans)
                or any(_ALTERNATIVE.search(clause[b:c]) for (_, b), (c, _) in zip(spans, spans[1:]))):
            unresolved.append("endboard_count_logic")
    if endboard and endboard["cards"]:
        # Never deliver a partially compiled conjunction. Polarity expressions
        # may overlap ("must not include" / "include") on the same card.
        clause = text[_END_BOARD.search(text).end():]
        if any(m["name"].strip(' \t「」『』《》"“”') not in {c["name"] for c in endboard["cards"]}
               and not any(p.search(m["name"]) for p in _COUNTS)
               for _, pat in _CARD_PATTERNS for m in pat.finditer(clause)):
            unresolved.append("endboard_card_conjunction")
    theme_ids = {"珠泪哀歌": "tearlaments", "植物族": "plant", "龙族": "dragon"}
    unsupported = []
    if (len(scope.narrow_terms) > 1 or any(name not in theme_ids for name in scope.narrow_terms)
            or scope.excluded_terms or "conflicting_or_alternative_scope" in scope.reasons):
        unsupported.append("theme")
    valid_names = {n.casefold() for t in DEFAULT_LEXICON.terms if t.canonical in scope.narrow_terms
                   for n in (t.canonical, *t.aliases)}
    if "theme" not in unsupported:
        for named in _NAMED_AXIS.finditer(axis_text):
            name = (named["after"] or named["before"]).strip(' 「」『』"').casefold()
            if named["before"]:
                name = re.split(r"環境(?:下)?で|(?:は|で)\s*", name)[-1].strip(' 「」『』"')
            if name not in valid_names:
                unsupported.append("theme")
                break
    if endboard and any(c["scope"] == "other" and "excluding_card" not in c for c in endboard["interruptions"]):
        unresolved.append("other_interruptions_reference")
    clauses = {key: value for key, value in (("opening", opening), ("single_card_dependency", dependency),
                                              ("endboard", endboard)) if value}
    formal_request = None
    if not unsupported and not unresolved:
        try:
            if clauses:
                lowered = normalized.casefold()
                stripped = lowered
                for marker in _OPENING.finditer(lowered):
                    stripped = stripped.replace(marker.group(), " ")
                if dependency:
                    stripped = stripped.replace(unicodedata.normalize("NFKC", dependency["source"]).casefold(), " ")
                if (_NEGATED_GOAL.search(lowered) or _OTHER_OPERATION.search(lowered) or
                        _CARD_COUNT.search(stripped) or scope.broad_terms):
                    raise ContractError("mixed or unsupported construction requirements")
                # A known race inside a named archetype cannot substitute for that archetype.
                from .course_construction_request import _DECK_WITH_DESCRIPTION, _COMPETITIVE_DECK, _FREE_AXIS
                for pattern in _DECK_WITH_DESCRIPTION:
                    for description in pattern.findall(axis_text.casefold()):
                        remainder = description.strip().rstrip("的の").strip()
                        for alias in sorted(valid_names, key=len, reverse=True):
                            remainder = remainder.replace(alias, " ")
                        remainder = remainder.strip().strip("的の").strip()
                        if remainder and not (_COMPETITIVE_DECK.fullmatch(remainder) or _FREE_AXIS.fullmatch(remainder)
                                or valid_names and remainder in ("均", "均构筑", "グッドスタッフ", "pile", "goodstuff", "-based")):
                            raise ContractError("unresolved named construction axis")
                formal_request = validate_construction_request(dict(text=text, period_id=environment["period_id"],
                    theme=theme_ids[themes[0]["name"]] if themes else None, play_constraints=clauses,
                    objective="competitive" if _COMPETITIVE_GOAL.search(lowered) else "satisfy_request"))
            else:
                formal_request = _parse_course_request(text)
        except ContractError:
            unresolved.append("formal_task")
    return {"text": text, "environment": environment, "themes": themes, "opening": opening,
            "single_card_dependency": dependency, "endboard": endboard, "unresolved": unresolved,
            "unsupported_for_construction": unsupported, "formal_request": formal_request}
