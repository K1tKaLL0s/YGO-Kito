"""D4 workflow: screen CandidateCardPool from card-ID-free ConstructionPool and re-screen gaps."""
from collections import Counter, defaultdict
import re
from typing import Any, Iterable, Optional

from .contracts import SCHEMA_VERSION, canonical_digest
from .facts_and_index import (
    CardFact,
    CardFactStore,
    EXTRA_TYPE_MASK,
    GENERIC_EXCLUDED_FIELDS,
    GENERIC_EXCLUDED_SETCODES,
    PredicateInvertedIndex,
)
from .mechanism_enrichment import build_cross_effect_links, extract_summon_procedures, stratify_mechanism_package

# Universal mechanic setcodes/fields that represent a general summoning/game mechanic,
# not a closed monster archetype (e.g. 0x46 = 融合 / Polymerization family).
_UNIVERSAL_MECHANIC_SETCODES = frozenset({0x46})
_UNIVERSAL_MECHANIC_FIELDS = frozenset({"融合"})
_GENERIC_UTILITY_ROLES = frozenset({
    "handtrap",
    "consistency_spell",
    "board_breaker",
    "trap_disruption",
    "generic_extra",
})

_TAG_TO_ROLES = {
    "检索": ("search",),
    "加入手牌": ("search",),
    "特召": ("special_summon",),
    "送墓": ("send_grave",),
    "卡组送墓": ("send_grave",),
    "盲堆": ("send_grave",),
    "精堆": ("send_grave",),
    "墓地送墓": ("send_grave",),
    "融合召唤": ("fusion",),
    "同调召唤": ("synchro",),
    "超量召唤": ("xyz",),
    "连接召唤": ("link",),
    "仪式召唤": ("ritual",),
    "效果无效": ("negate_disrupt",),
    "发动无效": ("negate_disrupt",),
    "妨碍": ("negate_disrupt", "removal"),
    "干扰": ("negate_disrupt", "removal"),
    "破坏": ("removal",),
    "除外": ("removal",),
    "回收": ("recover",),
    "抽卡": ("draw",),
    "泛用": ("standalone_generic",),
    "手坑": ("standalone_generic",),
}

_RACE_TEXT_MAP = {
    0x1: "战士族",
    0x2: "魔法师族",
    0x4: "天使族",
    0x8: "恶魔族",
    0x10: "不死族",
    0x20: "机械族",
    0x40: "水族",
    0x80: "炎族",
    0x100: "岩石族",
    0x200: "鸟兽族",
    0x400: "植物族",
    0x800: "昆虫族",
    0x1000: "雷族",
    0x2000: "龙族",
    0x4000: "兽族",
    0x8000: "兽战士族",
    0x10000: "恐龙族",
    0x20000: "鱼族",
    0x40000: "海龙族",
    0x80000: "爬虫类族",
    0x100000: "念动力族",
    0x800000: "幻龙族",
    0x1000000: "电子界族",
    0x2000000: "幻想魔族",
}
_ATTR_TEXT_MAP = {
    0x1: "地属性",
    0x2: "水属性",
    0x4: "炎属性",
    0x8: "风属性",
    0x10: "光属性",
    0x20: "暗属性",
    0x40: "神属性",
}

_HAND_ACTIVATE_MARKERS = (
    "把这张卡从手卡送去墓地",
    "把这张卡从手卡丢弃",
    "从手卡把这张卡送去墓地",
    "从手卡把这张卡丢弃",
    "把手卡的这张卡送去墓地",
    "把手卡的这张卡丢弃",
    "把手卡·场上的这张卡送去墓地",
    "把这张卡从手卡除外",
    "把手卡的这张卡给对方观看",
)
_GENERIC_EXTRA_MAT_RE = re.compile(
    r"(?:^\d+星怪兽×2(?:只以上)?$"
    r"|^(?:衍生物以外的|连接怪兽以外的)?(?:效果|卡名不同的|相同属性(?:而种族不同)?的|属性相同的|种族相同的)?怪兽(?:×[23]|[234]只(?:以上)?)$"
    r"|^调整[＋+]调整以外的怪兽1只以上$"
    r"|^衍生物以外的场上的(?:暗|光|水|炎|地|风)属性怪兽×2$)"
)
_EXACT_LEVEL_REQ_RE = re.compile(r"1只([1-9]|1[0-2])星怪兽")
_OPTIONAL_QUOTE_RE_TMPL = r"(?:那之后|再)[^。]*「{}」"
_NARROW_GIMMICK_MARKERS = (
    "通常怪兽",
    "仪式怪兽",
    "仪式魔法",
    "卡通",
    "投掷骰子",
    "抛硬币",
    "硬币",
    "骰子",
    "装备怪兽",
    "二重怪兽",
    "灵魂怪兽",
    "同盟怪兽",
)
_SUBTYPE_TEXT_TO_MASK = (
    ("灵魂怪兽", 0x200),      # TYPE_SPIRIT
    ("卡通怪兽", 0x400000),   # TYPE_TOON
    ("卡通卡", 0x400000),     # TYPE_TOON
    ("二重怪兽", 0x800),      # TYPE_DUAL
    ("同盟怪兽", 0x400),      # TYPE_UNION
    ("反转怪兽", 0x200000),   # TYPE_FLIP
    ("仪式怪兽", 0x80),       # TYPE_RITUAL
    ("仪式魔法", 0x80),       # TYPE_RITUAL
    ("灵摆怪兽", 0x1000000),  # TYPE_PENDULUM
)
_SUBTYPE_MASKS = frozenset(mask for _, mask in _SUBTYPE_TEXT_TO_MASK)


def _setcode_matches(card_setcodes: Iterable[int], target_sc: int) -> bool:
    """YGOPro card::is_set_card semantics: low 12 bits match and requested subtype bits present."""
    base = target_sc & 0xFFF
    sub = target_sc & 0xF000
    return any((sc & 0xFFF) == base and (sc & sub) == sub for sc in card_setcodes)


def _match_predicate(fact: CardFact, pred: dict[str, Any]) -> bool:
    if not isinstance(pred, dict):
        return False
    if "all" in pred:
        return all(_match_predicate(fact, p) for p in (pred.get("all") or ()))
    if "any" in pred:
        return any(_match_predicate(fact, p) for p in (pred.get("any") or ()))
    if "not" in pred:
        return not _match_predicate(fact, pred["not"])

    field = pred.get("field")
    value = pred.get("value")
    if field == "setcode":
        try:
            target_sc = int(value, 16) if isinstance(value, str) and value.startswith("0x") else int(value)
            return _setcode_matches(fact.setcodes, target_sc)
        except (TypeError, ValueError):
            return False
    if field == "card_ids":
        return isinstance(value, (list, tuple, set, frozenset)) and fact.card_id in value
    if field == "race":
        try:
            v = int(value)
            return fact.race == v or bool(fact.race & v)
        except (TypeError, ValueError):
            return fact.race == value
    if field == "race_any":
        try:
            return bool(fact.race & int(value))
        except (TypeError, ValueError):
            return False
    if field == "attribute":
        try:
            v = int(value)
            return fact.attribute == v or bool(fact.attribute & v)
        except (TypeError, ValueError):
            return fact.attribute == value
    if field == "attribute_any":
        try:
            return bool(fact.attribute & int(value))
        except (TypeError, ValueError):
            return False
    if field == "type_all":
        try:
            v = int(value)
            return (fact.card_type & v) == v
        except (TypeError, ValueError):
            return False
    if field == "type_mask":
        try:
            return bool(fact.card_type & int(value))
        except (TypeError, ValueError):
            return False
    if field == "level_between":
        if isinstance(value, (list, tuple)) and len(value) == 2:
            try:
                return int(value[0]) <= fact.printed_level <= int(value[1])
            except (TypeError, ValueError):
                return False
        return False
    if field == "name_contains":
        return isinstance(value, str) and value in fact.name
    if field == "archetype_field":
        return isinstance(value, str) and value in fact.archetype_fields
    return False


def _extract_pool_spec(construction_pool: dict[str, Any], theme_predicates: Iterable[dict[str, Any]] = ()) -> dict[str, Any]:
    predicates: list[dict[str, Any]] = [dict(p) for p in theme_predicates if isinstance(p, dict)]
    for p in construction_pool.get("theme_predicates") or ():
        if isinstance(p, dict) and p not in predicates:
            predicates.append(dict(p))

    desired_functions: list[str] = []
    node_reqs: list[dict[str, Any]] = []
    for f in construction_pool.get("desired_functions") or ():
        s = str(f).strip()
        if s and s not in desired_functions:
            desired_functions.append(s)
    for node in construction_pool.get("nodes") or ():
        if not isinstance(node, dict):
            continue
        tags = [
            t.get("value")
            for t in (node.get("tags") or ())
            if isinstance(t, dict) and t.get("dimension") in ("effect", "effect_type", "role") and t.get("value")
        ]
        for tv in tags:
            if tv not in desired_functions:
                desired_functions.append(tv)
        for t in node.get("tags") or ():
            if isinstance(t, dict) and t.get("dimension") == "field" and isinstance(t.get("value"), str) and t["value"].startswith("setcode:"):
                sc_str = t["value"].split(":", 1)[1].strip()
                try:
                    # LogicTag("field", "setcode:<hex>") always encodes YGOPro setcodes in hex
                    # (e.g. "setcode:181" == 0x181 Tearlaments, NOT decimal 181 == 0xB5 Ritual Beast!).
                    sc_val = int(sc_str, 16)
                except ValueError:
                    continue
                sc_pred = {"field": "setcode", "value": sc_val}
                if sc_pred not in predicates:
                    predicates.append(sc_pred)
        reqs = node.get("requirements") or {}
        if reqs or tags:
            node_reqs.append({"node_id": str(node.get("node_id") or ""), "tags": tags, "requirements": dict(reqs)})

    return {
        "predicates": predicates,
        "desired_functions": desired_functions,
        "node_reqs": node_reqs,
        "connectors": list(construction_pool.get("connectors") or ()),
    }


def _banlist_max_copies(
    cid: int,
    fact: CardFact,
    banlist_limits: Optional[dict[int, int]],
) -> int:
    if not banlist_limits:
        return 3
    canon = fact.alias if (fact.alias and fact.alias in banlist_limits) else cid
    return int(banlist_limits.get(canon, banlist_limits.get(cid, 3)))


def _canonical_id(fact: CardFact) -> int:
    return fact.alias if fact.alias else fact.card_id


def _explicit_predicate_setcodes(predicates: Iterable[dict[str, Any]]) -> set[int]:
    out: set[int] = set()
    for p in predicates:
        if not isinstance(p, dict):
            continue
        if p.get("field") == "setcode":
            val = p.get("value")
            try:
                out.add(int(val, 16) if isinstance(val, str) and val.startswith("0x") else int(val))
            except (TypeError, ValueError):
                pass
        elif "all" in p:
            out.update(_explicit_predicate_setcodes(p.get("all") or ()))
        elif "any" in p:
            out.update(_explicit_predicate_setcodes(p.get("any") or ()))
    return out


def _collect_core_context(
    eligible_facts: list[tuple[CardFact, int]],
    spec: dict[str, Any],
    pred: Optional[PredicateInvertedIndex] = None,
) -> dict[str, Any]:
    """Derive strict axis_core identity and mechanical profile ONLY from spec['predicates']."""
    predicates = spec.get("predicates") or []
    explicit_scs = _explicit_predicate_setcodes(predicates)

    core_facts: list[CardFact] = []
    if predicates:
        for fact, _ in eligible_facts:
            if any(_match_predicate(fact, p) for p in predicates):
                core_facts.append(fact)

    core_names: set[str] = {f.name for f in core_facts if f.name}
    field_counts: Counter[str] = Counter()
    sc_counts: Counter[int] = Counter()
    quote_counts: Counter[str] = Counter()
    core_races: Counter[int] = Counter()
    core_main_races: Counter[int] = Counter()
    core_attrs: Counter[int] = Counter()
    core_main_attrs: Counter[int] = Counter()
    core_levels: Counter[int] = Counter()
    core_roles: Counter[str] = Counter()
    core_summon_kinds: set[str] = set()
    core_subtypes: set[int] = set()
    core_has_tuner = False
    core_has_field_spell = False
    core_has_spsummon = False
    core_has_normal = False

    for f in core_facts:
        for af in f.archetype_fields:
            if af not in _UNIVERSAL_MECHANIC_FIELDS:
                field_counts[af] += 1
        for sc in f.archetype_setcodes:
            if sc not in GENERIC_EXCLUDED_SETCODES and sc not in _UNIVERSAL_MECHANIC_SETCODES:
                sc_counts[sc] += 1
        for qr in f.quoted_refs:
            if qr and not qr.endswith("衍生物") and qr not in _UNIVERSAL_MECHANIC_FIELDS:
                quote_counts[qr] += 1
        if f.is_monster:
            if f.race:
                core_races[f.race] += 1
                if not f.is_extra:
                    core_main_races[f.race] += 1
            if f.attribute:
                core_attrs[f.attribute] += 1
                if not f.is_extra:
                    core_main_attrs[f.attribute] += 1
            if not f.is_extra and f.printed_level > 0:
                core_levels[f.printed_level] += 1
            if not f.is_extra and (f.card_type & 0x2000000):
                core_has_spsummon = True
            if not f.is_extra and f.is_normal:
                core_has_normal = True
            if f.is_tuner or "调整" in (f.desc or ""):
                core_has_tuner = True
            if f.card_type & 0x40:
                core_summon_kinds.add("fusion")
            if f.card_type & 0x2000:
                core_summon_kinds.add("synchro")
            if f.card_type & 0x800000:
                core_summon_kinds.add("xyz")
            if f.card_type & 0x4000000:
                core_summon_kinds.add("link")
            if f.is_ritual_monster:
                core_summon_kinds.add("ritual")
            for smask in _SUBTYPE_MASKS:
                if f.card_type & smask:
                    core_subtypes.add(smask)
        if (f.card_type & 0x80002) == 0x80002:
            core_has_field_spell = True
        for role in f.semantic_roles:
            core_roles[role] += 1
            if role in ("fusion", "synchro", "xyz", "link", "ritual"):
                core_summon_kinds.add(role)

    # Also infer summon/grave intent from card-ID-free desired_functions
    desired = set(spec.get("desired_functions") or ())
    if desired & {"融合召唤", "墓地融合"}:
        core_summon_kinds.add("fusion")
    if "同调召唤" in desired:
        core_summon_kinds.add("synchro")
    if "超量召唤" in desired:
        core_summon_kinds.add("xyz")
    if "连接召唤" in desired:
        core_summon_kinds.add("link")
    if "仪式召唤" in desired:
        core_summon_kinds.add("ritual")
        core_subtypes.add(0x80)

    n_core = len(core_facts)
    min_field_freq = 1 if n_core <= 2 else max(2, int(n_core * 0.25))
    primary_core_fields: set[str] = {
        af for af, cnt in field_counts.items() if cnt >= min_field_freq
    }
    for p in predicates:
        if isinstance(p, dict) and p.get("field") in ("archetype_field", "name_contains") and isinstance(p.get("value"), str):
            primary_core_fields.add(p["value"])

    direct_core_setcodes: set[int] = set(explicit_scs)
    if not direct_core_setcodes and sc_counts:
        min_sc_freq = 1 if n_core <= 2 else max(2, int(n_core * 0.30))
        direct_core_setcodes.update(sc for sc, cnt in sc_counts.items() if cnt >= min_sc_freq)

    # Secondary lore/sub-archetype refs (e.g. Visas / 哈特 in Tearlaments) kept separate from primary theme refs.
    # Only high-frequency quoted anchors (>=35% of core cards, e.g. Fallen of Albaz in Branded)
    # qualify to pull third-party support cards into theme_support.
    secondary_core_setcodes: set[int] = set(sc_counts.keys()) - direct_core_setcodes
    min_anchor_freq = 1 if n_core <= 2 else max(3, int(n_core * 0.35))
    core_quoted_anchors: set[str] = {
        q for q, cnt in quote_counts.items() if cnt >= min_anchor_freq
    }
    secondary_core_refs: set[str] = (set(field_counts.keys()) | set(quote_counts.keys())) - primary_core_fields - core_quoted_anchors
    known_archetype_fields: frozenset[str] = (
        frozenset(pred.by_field.keys()) if (pred is not None and hasattr(pred, "by_field")) else frozenset()
    )

    # Detect if any direct-ref card is a Field Spell (e.g., 壹世坏-珍珠世界)
    if not core_has_field_spell and (primary_core_fields or core_names or core_quoted_anchors):
        direct_ref_vocab = primary_core_fields | core_names | core_quoted_anchors
        for fact, _ in eligible_facts:
            if (fact.card_type & 0x80002) == 0x80002:
                if any(q in direct_ref_vocab for q in fact.quoted_refs):
                    core_has_field_spell = True
                    break

    core_uses_grave = bool(
        (desired & {"送墓", "卡组送墓", "盲堆", "精堆", "墓地融合", "墓地效果"})
        or core_roles.get("send_grave", 0) >= max(2, int(n_core * 0.25))
        or any(
            (nr.get("requirements") or {}).get("to_zone") == "grave"
            or (nr.get("requirements") or {}).get("trigger") == "sent_to_grave"
            for nr in (spec.get("node_reqs") or ())
        )
    )

    return {
        "core_count": n_core,
        "core_names": core_names,
        "primary_core_fields": primary_core_fields,
        "core_quoted_anchors": core_quoted_anchors,
        "direct_core_setcodes": direct_core_setcodes,
        "secondary_core_setcodes": secondary_core_setcodes,
        "secondary_core_refs": secondary_core_refs,
        "known_archetype_fields": known_archetype_fields,
        "core_races": core_races,
        "core_main_races": core_main_races or core_races,
        "core_attrs": core_attrs,
        "core_main_attrs": core_main_attrs or core_attrs,
        "core_levels": core_levels,
        "core_summon_kinds": core_summon_kinds,
        "core_subtypes": core_subtypes,
        "core_has_tuner": core_has_tuner,
        "core_has_field_spell": core_has_field_spell,
        "core_has_spsummon": core_has_spsummon,
        "core_has_normal": core_has_normal,
        "core_uses_grave": core_uses_grave,
    }


def _match_function(fact: CardFact, func: str, card_eff_tags: set[str]) -> bool:
    desc = fact.desc or ""
    roles = set(fact.semantic_roles)
    if func == "墓地融合":
        return (
            "墓地融合" in card_eff_tags
            or ("fusion" in roles and "墓地" in desc and ("融合召唤" in desc or "送去墓地" in desc))
        )
    if func == "卡组送墓":
        return (
            "卡组送墓" in card_eff_tags
            or ("send_grave" in roles and "卡组" in desc and "送去墓地" in desc)
        )
    if func == "盲堆":
        return (
            ("send_grave" in roles or "卡组送墓" in card_eff_tags)
            and ("从卡组上面把" in desc or "从双方卡组上面把" in desc or "random" in desc)
        )
    if func == "精堆":
        return (
            ("send_grave" in roles or "卡组送墓" in card_eff_tags)
            and "从卡组" in desc
            and "送去墓地" in desc
            and "从卡组上面把" not in desc
            and "从双方卡组上面把" not in desc
        )
    if func == "墓地效果":
        return "墓地" in desc and any(
            m in desc for m in ("被送去墓地", "送去墓地的场合", "墓地的这张卡", "墓地存在的场合")
        )
    if func in card_eff_tags:
        return True
    mapped = _TAG_TO_ROLES.get(func)
    return bool(mapped and (set(mapped) & roles))


def _match_node_req(fact: CardFact, nr: dict[str, Any], card_eff_tags: set[str]) -> bool:
    desc = fact.desc or ""
    reqs = nr.get("requirements") or {}
    tags = nr.get("tags") or ()
    has_explicit_req = any(k in reqs for k in ("from_zone", "to_zone", "trigger", "trigger_reason"))
    req_ok = True
    if has_explicit_req:
        if reqs.get("from_zone") == "deck" and reqs.get("to_zone") == "grave":
            req_ok = req_ok and (
                "卡组送墓" in card_eff_tags
                or ("send_grave" in fact.semantic_roles and "卡组" in desc and "送去墓地" in desc)
            )
        if reqs.get("trigger") == "sent_to_grave":
            if reqs.get("trigger_reason") == "effect":
                req_ok = req_ok and ("被效果送去墓地" in desc or "从手卡·卡组送去墓地" in desc)
            else:
                req_ok = req_ok and any(
                    m in desc for m in ("被效果送去墓地", "从手卡·卡组送去墓地", "送去墓地的场合", "被送去墓地")
                )
        if not req_ok:
            return False
        if not tags:
            return True
    tag_ok = any(_match_function(fact, t, card_eff_tags) for t in tags)
    if has_explicit_req:
        # Both requirement and tag (or grave trigger matching mill) satisfied
        return req_ok and (tag_ok or reqs.get("trigger") == "sent_to_grave")
    return tag_ok


def _first_material_line(desc: str) -> str:
    if not desc:
        return ""
    return desc.replace("\r", "").split("\n", 1)[0].strip()


def _is_generic_material_extra(fact: CardFact) -> bool:
    if not fact.is_extra:
        return False
    mat = _first_material_line(fact.desc)
    if not mat or "「" in mat:
        return False
    if _GENERIC_EXTRA_MAT_RE.match(mat):
        return True
    if "在自己场上的超量怪兽上面重叠来超量召唤" in (fact.desc or ""):
        return True
    return False


def _quote_is_optional_bonus_only(desc: str, quote: str) -> bool:
    """Return True if a quoted card only appears in an optional post-effect bonus clause."""
    if not desc or not quote:
        return False
    quoted = f"「{quote}」"
    occurrences = [m.start() for m in re.finditer(re.escape(quoted), desc)]
    if not occurrences:
        return False
    for pos in occurrences:
        # Inspect ONLY the prefix of the SAME sentence BEFORE the quoted ref
        # (never crossing past '。' into a subsequent sentence like 调律's "。那之后")
        sent_start = max(desc.rfind("。", 0, pos), desc.rfind("\n", 0, pos)) + 1
        sent_end = desc.find("。", pos)
        if sent_end < 0:
            sent_end = len(desc)
        prefix = desc[sent_start:pos]
        full_sent = desc[sent_start:sent_end]
        if not ("那之后" in prefix or ("存在的场合" in full_sent and "可以再" in full_sent)):
            return False
    return True


def _is_foreign_archetype_locked(
    fact: CardFact,
    core_ctx: dict[str, Any],
    *,
    archetype_hit: bool,
    direct_ref_hit: bool,
) -> bool:
    """General check whether a card is locked to an unrelated foreign archetype."""
    if archetype_hit or direct_ref_hit:
        return False

    # Generic-material Extra Deck monsters (e.g. Unicorn, Accesscode, Starving Venom) are playable standalone
    if fact.is_extra and _is_generic_material_extra(fact):
        return False

    direct_scs = core_ctx["direct_core_setcodes"]
    primary_fields = core_ctx["primary_core_fields"]
    core_anchors = core_ctx["core_quoted_anchors"] | core_ctx["core_names"]
    desc = fact.desc or ""

    non_token_qrefs = [
        q for q in fact.quoted_refs
        if q and not q.endswith("衍生物") and q not in _UNIVERSAL_MECHANIC_FIELDS
    ]
    foreign_qrefs = [
        q for q in non_token_qrefs
        if q not in primary_fields and q not in core_anchors
    ]

    foreign_scs = [
        sc for sc in fact.archetype_setcodes
        if sc not in _UNIVERSAL_MECHANIC_SETCODES
        and not any(_setcode_matches((sc,), csc) for csc in direct_scs)
    ]
    foreign_fields = [
        af for af in fact.archetype_fields
        if af not in _UNIVERSAL_MECHANIC_FIELDS and af not in primary_fields
    ]

    # A card carrying a universal mechanic setcode (0x46 = Fusion) PLUS a foreign archetype
    # setcode (e.g. Thunder Dragon Fusion 0x46 + 0x11c) is an archetype Fusion spell, NOT generic!
    if foreign_scs and (set(fact.archetype_setcodes) & _UNIVERSAL_MECHANIC_SETCODES):
        return True

    # Spell/Trap with a nominal setcode (e.g. Harpie's Feather Duster) is mechanically generic
    # ONLY if it has no foreign_qrefs, does not mention its archetype field, AND does not lock
    # to a specific monster race absent from core.
    if not fact.is_monster and not foreign_qrefs:
        core_race_names = {_RACE_TEXT_MAP[r] for r in core_ctx["core_races"] if r in _RACE_TEXT_MAP}
        mentioned_races = [rn for rn in _RACE_TEXT_MAP.values() if rn in desc]
        off_core_race = bool(mentioned_races and core_race_names and not any(rn in core_race_names for rn in mentioned_races))
        if not off_core_race and not any(af in desc for af in foreign_fields):
            return False

    if foreign_scs or foreign_fields:
        return True

    if foreign_qrefs:
        # Allow non-archetype monsters whose only quoted ref is an optional post-effect bonus
        # (e.g. Ishizu millers whose primary effect mills 5 unconditionally when sent to grave).
        if all(_quote_is_optional_bonus_only(desc, q) for q in foreign_qrefs):
            return False
        return True

    return False


def _effective_generic_role(fact: CardFact) -> Optional[str]:
    """Identify true standalone generic utility role without single-card hardcoding."""
    gr = fact.generic_role
    if gr in _GENERIC_UTILITY_ROLES:
        return gr
    desc = fact.desc or ""
    roles = set(fact.semantic_roles)

    # Extra Deck monsters with completely generic materials and standalone active effects
    # (e.g. Accesscode Talker, Knightmare Unicorn) — exclude cards whose primary effect requires their archetype
    if fact.is_extra and _is_generic_material_extra(fact) and not fact.is_normal:
        first_eff = desc.split("②：", 1)[0]
        arch_dependent = any(f"「{af}」" in first_eff for af in fact.archetype_fields) or any(
            f"「{q}」" in first_eff for q in fact.quoted_refs if q and not q.endswith("衍生物")
        )
        if not arch_dependent and (roles & {"negate_disrupt", "removal", "recover", "send_grave", "quick_reactive", "protection", "link"}):
            return "generic_extra"

    # Monster whose only quoted_refs are self-generated Tokens (e.g. Nibiru)
    non_token_qrefs = [q for q in fact.quoted_refs if q and not q.endswith("衍生物")]
    if (
        fact.is_monster
        and not fact.is_extra
        and not fact.archetype_setcodes
        and not fact.archetype_fields
        and not non_token_qrefs
        and not fact.mentions_ritual
        and ("对方" in desc)
        and ("从手卡特殊召唤" in desc)
        and ("解放" in desc or "破坏" in desc or "无效" in desc)
        and ("对方回合" in desc or "对方回合" in fact.connectors)
    ):
        return "handtrap"

    # Generic board-clearing / negation Spells/Traps with nominal setcode not referenced in text
    if (
        not fact.is_monster
        and not fact.is_extra
        and not non_token_qrefs
        and not fact.mentions_ritual
        and not any(af in desc for af in fact.archetype_fields)
        and not (set(fact.archetype_setcodes) & _UNIVERSAL_MECHANIC_SETCODES)
    ):
        if fact.is_spell and ("removal" in roles or "negate_disrupt" in roles):
            if "对方场上的" in desc and ("全部破坏" in desc or "效果" in desc and "无效" in desc):
                return "board_breaker"
    return None


def _has_absent_subtype_lock(fact: CardFact, core_ctx: dict[str, Any]) -> bool:
    """Return True if a non-core card locks its effect onto a monster subtype absent from axis_core."""
    desc = fact.desc or ""
    if not desc:
        return False
    core_subtypes = core_ctx.get("core_subtypes") or set()
    for marker, mask in _SUBTYPE_TEXT_TO_MASK:
        if marker in desc and mask not in core_subtypes:
            return True
    return False


def _score_generic_utility(
    fact: CardFact,
    g_role: str,
    core_ctx: dict[str, Any],
    spec: dict[str, Any],
    max_copies: int,
    filled_functions: list[str],
    matched_nodes: list[str],
) -> tuple[float, bool]:
    """Score a standalone generic utility card purely by general mechanical breadth & core fit.

    Returns `(score, is_high_quality_staple)`.
    """
    desc = fact.desc or ""
    roles = set(fact.semantic_roles)
    conns = set(fact.connectors)
    limited_bonus = 1.15 if max_copies == 1 else (0.75 if max_copies == 2 else 0.0)
    gimmick_pen = -2.5 if any(m in desc for m in _NARROW_GIMMICK_MARKERS) else 0.0
    score = 9.0 + limited_bonus + gimmick_pen
    if _has_absent_subtype_lock(fact, core_ctx):
        return round(score - 5.0, 4), False

    if g_role == "handtrap":
        from_hand = any(m in desc for m in _HAND_ACTIVATE_MARKERS) or (
            "从手卡特殊召唤" in desc and "对方把" in desc and ("解放" in desc or "无效" in desc)
        )
        reactive = (
            "效果发动时" in conns
            or "对方回合" in conns
            or "对方回合" in desc
            or "对方主要阶段" in desc
            or "对方把" in desc
        )
        if not (from_hand and reactive):
            # Demote non-handtrap monsters (e.g. Summoner Monk, Necro Gardna) out of top handtraps
            return round(score - 5.5, 4), False

        # Reject battle-only or tribal-locked handtraps whose required race is absent from core
        core_race_names = {_RACE_TEXT_MAP[r] for r in core_ctx["core_races"] if r in _RACE_TEXT_MAP}
        mentioned_races = [rn for rn in _RACE_TEXT_MAP.values() if rn in desc]
        if "攻击宣言时" in desc or "伤害步骤" in desc:
            return round(score - 4.5, 4), False
        if mentioned_races and not any(rn in core_race_names for rn in mentioned_races):
            return round(score - 4.5, 4), False
        if "自己场上有" in desc and mentioned_races:
            return round(score - 4.0, 4), False
        if "自己墓地" in desc and mentioned_races:
            return round(score - 4.0, 4), False

        if "negate_disrupt" in roles or "效果无效" in fact.tags.get("effect", ()) or "发动无效" in fact.tags.get("effect", ()):
            score += 2.1
        if "draw" in roles and "对方" in desc and "特殊召唤" in desc:
            score += 2.8
        if "removal" in roles and ("墓地" in desc or "场上的" in desc):
            score += 1.4
        if "不能从卡组把卡加入手卡" in desc or "不去墓地而除外" in desc or "尽可能解放" in desc:
            score += 1.8
        # Penalize narrow battle-only or burn-only handtraps
        if "攻击无效" in fact.tags.get("effect", ()) or ("伤害变更" in fact.tags.get("effect", ()) and "negate_disrupt" not in roles):
            score -= 2.5
        if "回复LP" in fact.tags.get("effect", ()) and "negate_disrupt" not in roles and "draw" not in roles:
            score -= 2.0
        # Prefer universal single-card hand cost over requiring another specific-race card in hand
        if any(f"1只{rname}" in desc for rname in _RACE_TEXT_MAP.values()):
            score -= 0.7
        # Extra bonus for broadly triggered game actions (Deck / Special Summon / GY / Effect Monster)
        if any(k in desc for k in ("从卡组", "特殊召唤", "对方场上1只效果怪兽", "对方墓地1张卡")):
            score += 1.0
        return round(min(14.0, score), 4), True

    if g_role == "consistency_spell":
        is_normal_or_quick = fact.card_type in (0x2, 0x10002)
        if not is_normal_or_quick:
            score -= 2.2
        if "从卡组" not in desc and "抽" not in desc:
            score -= 1.5
        # Reject gimmick / unfulfilled-prerequisite consistency spells
        if "不能通常召唤" in desc and not core_ctx.get("core_has_spsummon"):
            return round(score - 4.5, 4), False
        if "效果怪兽以外的" in desc and not core_ctx.get("core_has_normal"):
            return round(score - 4.5, 4), False
        if "卡组最上面的卡翻开" in desc and "宣言" in desc:
            return round(score - 4.5, 4), False
        # Reject passive destruction-floater bluff spells (e.g. Quick Booster) whose search
        # only triggers when destroyed on field by the opponent
        if "被对方破坏送去墓地的场合" in desc and "从卡组" in desc:
            return round(score - 4.5, 4), False
        if "光·暗属性" in desc and not (0x10 in core_ctx["core_attrs"] and 0x20 in core_ctx["core_attrs"]):
            return round(score - 4.0, 4), False
        lvl_m = _EXACT_LEVEL_REQ_RE.search(desc)
        if lvl_m and core_ctx["core_levels"] and int(lvl_m.group(1)) not in core_ctx["core_levels"]:
            return round(score - 4.0, 4), False

        # Reward concise, low-condition deck access
        if len(desc) <= 45 and "从卡组" in desc:
            score += 1.2
        elif len(desc) <= 80 and "从卡组" in desc:
            score += 0.5
        # Penalize symmetrical hand-swap cards that hand the opponent free cards
        if "双方玩家" in desc and "各自从卡组抽" in desc:
            score -= 1.6
        # Core mechanism fit
        if core_ctx["core_uses_grave"] and ("卡组送墓" in fact.tags.get("effect", ()) or ("从卡组" in desc and "送去墓地" in desc)):
            score += 2.4
        if core_ctx["core_has_field_spell"] and "场地魔法卡" in desc and "加入手卡" in desc:
            score += 2.0
        # Reward race/attribute searchers ONLY if that race/attribute is actually in core!
        core_race_names = {_RACE_TEXT_MAP[r] for r in core_ctx["core_races"] if r in _RACE_TEXT_MAP}
        core_attr_names = {_ATTR_TEXT_MAP[a] for a in core_ctx["core_attrs"] if a in _ATTR_TEXT_MAP}
        mentioned_races = [rn for rn in _RACE_TEXT_MAP.values() if rn in desc]
        mentioned_attrs = [an for an in _ATTR_TEXT_MAP.values() if an in desc]
        if mentioned_races:
            if any(rn in core_race_names for rn in mentioned_races):
                score += 1.2
            else:
                return round(score - 3.5, 4), False
        if mentioned_attrs:
            if any(an in core_attr_names for an in mentioned_attrs):
                score += 0.8
            else:
                return round(score - 3.5, 4), False
        # Versatile multi-choice draw/control (e.g. Triple Tactics Talent)
        if "●" in desc and "抽2张" in desc:
            score += 2.2
        if "抽2张" in desc and "从手卡" not in desc and "双方" not in desc:
            score += 1.0
        score += 0.35 * min(2, len(filled_functions))
        return round(min(14.0, score), 4), is_normal_or_quick and gimmick_pen == 0.0

    if g_role == "board_breaker":
        is_normal_or_quick = fact.card_type in (0x2, 0x10002)
        if not is_normal_or_quick:
            score -= 2.4
        # True board breakers / quick-play negates must affect the opponent or universal board
        affects_opp = ("对方" in desc) or ("宣言1个卡名" in desc) or ("场上" in desc and "全部破坏" in desc)
        if not affects_opp:
            return round(score - 4.5, 4), False
        if any(m in desc for m in ("攻击宣言时", "战斗阶段开始时", "伤害步骤", "选自己场上盖放的2张卡")):
            return round(score - 4.5, 4), False
        if fact.card_type == 0x10002:
            score += 1.1  # Quick-Play utility both going 1st & 2nd
        if "不能对应这张卡的发动" in desc:
            score += 1.8
        if "negate_disrupt" in roles and "removal" in roles and ("墓地" in desc or "宣言1个卡名" in desc):
            score += 2.2  # Called by the Grave / Crossout Designator class
        if "对方场上的" in desc and ("全部破坏" in desc or ("全部表侧表示怪兽" in desc and "无效" in desc)):
            score += 2.0  # Raigeki / Feather Duster / Lightning Storm / DRNM class
        if "场上" in desc and "全部破坏" in desc and "对方场上的" not in desc:
            score += 0.8
        if "里侧守备表示" in desc and "全部" in desc:
            score += 1.0
        # Penalize narrow single-race/attribute hate spells
        if any(rn in desc for rn in _RACE_TEXT_MAP.values()) or any(an in desc for an in _ATTR_TEXT_MAP.values()):
            return round(score - 3.5, 4), False
        if "装备" in desc or ("攻守变更" in fact.tags.get("effect", ()) and "无效" not in desc):
            score -= 1.5
        score += 0.25 * min(2, len(filled_functions))
        return round(min(14.0, score), 4), is_normal_or_quick and gimmick_pen == 0.0

    if g_role == "trap_disruption":
        from_hand = "从手卡也能" in desc or "从手卡发动" in desc
        is_counter = bool(fact.card_type & 0x100000)
        # Reject ultra-narrow chain-link, burn-only, or heavy multi-card discard traps
        if any(m in desc for m in ("连锁3以后", "连锁4以后", "给与伤害的", "攻击宣言时", "伤害步骤")):
            return round(score - 4.5, 4), False
        if "丢弃2张手卡" in desc or "手卡全部丢弃" in desc:
            return round(score - 3.5, 4), False
        if any(rn in desc for rn in _RACE_TEXT_MAP.values()) or any(an in desc for an in _ATTR_TEXT_MAP.values()):
            return round(score - 3.5, 4), False
        if from_hand:
            score += 3.0  # Hand-activatable traps (Infinite Impermanence / Evenly / Red Reboot)
        if is_counter and "negate_disrupt" in roles:
            score += 1.6
            if "支付基本分" in desc or "cost_lp" in roles:
                score += 0.8
            if any(k in desc for k in ("怪兽的效果", "魔法·陷阱卡", "召唤·特殊召唤")):
                score += 0.5
        if "negate_disrupt" in roles and ("表侧表示怪兽" in desc or "全部" in desc):
            score += 1.0
        score += 0.25 * min(2, len(filled_functions))
        return round(min(14.0, score), 4), (from_hand or is_counter or "negate_disrupt" in roles) and gimmick_pen == 0.0

    if g_role == "generic_extra":
        if not _is_generic_material_extra(fact):
            return round(score - 5.0, 4), False
        mat = _first_material_line(desc)
        is_fusion = bool(fact.card_type & 0x40)
        is_synchro = bool(fact.card_type & 0x2000)
        is_xyz = bool(fact.card_type & 0x800000)
        is_link = bool(fact.card_type & 0x4000000)

        # Penalize battle-only Extra Deck monsters
        if any(m in desc for m in ("攻击宣言时", "伤害计算时", "伤害步骤")) and "negate_disrupt" not in roles:
            score -= 2.5

        # Core summonability compatibility
        summonable_fit = 0.0
        max_lvl_cnt = max(core_ctx["core_levels"].values(), default=0)
        if is_xyz:
            if "在自己场上的超量怪兽上面重叠来超量召唤" in desc:
                summonable_fit += 2.2
            elif fact.printed_level in core_ctx["core_levels"]:
                # Prefer the dominant level of core monsters (e.g. Rank 4 for Lv4-heavy cores)
                lvl_cnt = core_ctx["core_levels"][fact.printed_level]
                summonable_fit += 2.1 if (lvl_cnt >= 2 or lvl_cnt == max_lvl_cnt) else 1.1
            elif core_ctx["core_levels"]:
                # Unsummonable Xyz rank (no matching level in core Main Deck monsters)
                return round(score - 5.0, 4), False
        elif is_fusion:
            if "fusion" in core_ctx["core_summon_kinds"]:
                summonable_fit += 2.0
                if "相同属性" in mat or "暗属性" in mat:
                    summonable_fit += 1.8
            else:
                summonable_fit -= 1.6
        elif is_synchro:
            if "synchro" in core_ctx["core_summon_kinds"] or core_ctx["core_has_tuner"]:
                summonable_fit += 1.8
            else:
                summonable_fit -= 1.8
        elif is_link:
            summonable_fit += 1.5
            if fact.link_rating in (2, 3, 4):
                summonable_fit += 0.4

        score += summonable_fit

        # Active interaction / disruption / utility value
        if "quick_reactive" in roles and "negate_disrupt" in roles:
            score += 2.0  # Abyss Dweller, Apollousa, Baronne
        elif "negate_disrupt" in roles:
            score += 1.1
        if "quick_reactive" in roles and "send_grave" in roles and "场上的其他卡全部送去墓地" in desc:
            score += 2.2  # Zeus
        if "对方不能把墓地的卡的效果发动" in desc:
            score += 1.2
        if "对方主要阶段" in desc and "连接召唤" in desc:
            score += 1.5  # I:P Masquerena
        if "对方场上" in desc and ("破坏" in desc or "回到卡组" in desc or "除外" in desc or "作为连接素材" in desc):
            score += 1.0
        if "相同属性的场上的怪兽作为效果的对象" in desc or "保护" in " ".join(fact.tags.get("effect", ())):
            score += 1.1
        # Demote Extra monsters whose primary effect depends on a foreign archetype or non-core race
        if any(f"「{af}」" in desc for af in fact.archetype_fields if af not in _UNIVERSAL_MECHANIC_FIELDS):
            score -= 4.0
        core_race_names = {_RACE_TEXT_MAP[r] for r in core_ctx["core_races"] if r in _RACE_TEXT_MAP}
        core_attr_names = {_ATTR_TEXT_MAP[a] for a in core_ctx["core_attrs"] if a in _ATTR_TEXT_MAP}
        if any(rn in mat and rn not in core_race_names for rn in _RACE_TEXT_MAP.values()):
            score -= 2.5
        if any(an in mat and an not in core_attr_names for an in _ATTR_TEXT_MAP.values()):
            score -= 1.5
        # Penalize Extra monsters whose effects target a specific race absent from core (e.g. Insect/Dragon/Cyberse)
        eff_races = [rn for rn in _RACE_TEXT_MAP.values() if rn in desc and rn not in mat]
        if eff_races and core_race_names and not any(rn in core_race_names for rn in eff_races):
            score -= 2.2
        score += 0.2 * min(2, len(matched_nodes))
        return round(min(14.0, score), 4), True

    return round(score - 4.0, 4), False


def _score_pool_card(
    fact: CardFact,
    spec: dict[str, Any],
    *,
    max_copies: int,
    core_ctx: dict[str, Any],
    missing_queries: list[dict[str, Any]] = (),
    current_deck: Optional[dict[int, int]] = None,
) -> dict[str, Any]:
    predicates = spec.get("predicates") or []
    archetype_hit = any(_match_predicate(fact, p) for p in predicates)

    direct_scs = core_ctx["direct_core_setcodes"]
    known_arch_fields = core_ctx.get("known_archetype_fields") or frozenset()
    has_own_foreign_arch = bool(
        any(
            sc not in _UNIVERSAL_MECHANIC_SETCODES
            and not any(_setcode_matches((sc,), csc) for csc in direct_scs)
            for sc in fact.archetype_setcodes
        )
        or any(
            af not in _UNIVERSAL_MECHANIC_FIELDS and af not in core_ctx["primary_core_fields"]
            for af in fact.archetype_fields
        )
        or any(
            q in known_arch_fields
            and q not in _UNIVERSAL_MECHANIC_FIELDS
            and q not in core_ctx["primary_core_fields"]
            for q in fact.quoted_refs
        )
    )
    strict_theme_vocab = core_ctx["primary_core_fields"] | core_ctx["core_names"]
    direct_ref_vocab = strict_theme_vocab if has_own_foreign_arch else (strict_theme_vocab | core_ctx["core_quoted_anchors"])
    direct_ref_hit = (
        not archetype_hit
        and (
            any(q in direct_ref_vocab for q in fact.quoted_refs)
            or (not has_own_foreign_arch and fact.name in core_ctx["core_quoted_anchors"])
            or bool(set(fact.archetype_fields) & core_ctx["primary_core_fields"])
            or any(_setcode_matches(fact.archetype_setcodes, csc) for csc in direct_scs)
        )
    )
    secondary_ref_hit = (
        not archetype_hit
        and not direct_ref_hit
        and (
            any(q in core_ctx["secondary_core_refs"] for q in fact.quoted_refs)
            or bool(set(fact.archetype_setcodes) & core_ctx["secondary_core_setcodes"])
        )
    )

    card_eff_tags = set(fact.tags.get("effect", ())) | set(fact.semantic_roles) | set(fact.connectors)
    filled_functions = [
        func for func in (spec.get("desired_functions") or ())
        if _match_function(fact, func, card_eff_tags)
    ]
    matched_nodes = [
        nr["node_id"]
        for nr in (spec.get("node_reqs") or ())
        if _match_node_req(fact, nr, card_eff_tags)
    ]

    gap_hits = 0
    for q in missing_queries or ():
        if _match_predicate(fact, q):
            gap_hits += 1

    foreign_locked = _is_foreign_archetype_locked(
        fact,
        core_ctx,
        archetype_hit=archetype_hit,
        direct_ref_hit=direct_ref_hit,
    )
    eff_generic_role = None if (archetype_hit or direct_ref_hit or foreign_locked) else _effective_generic_role(fact)
    desc = fact.desc or ""
    roles = set(fact.semantic_roles)
    deck_bonus = 0.35 if (current_deck and fact.card_id in current_deck) else 0.0
    canon_bonus = 0.02 if fact.alias == 0 else 0.0

    # Strict, general tiering:
    #   1. axis_core           (>= 20.0): strictly matches spec["predicates"]
    #   2. theme_support       (14.5-19.5): direct_ref_hit (explicitly quotes/supports core theme)
    #   3. generic_utility     (8.5-14.0): strictly true standalone staples with balanced sub-roles
    #   4. cross_effect_bridge (5.0-12.5): non-foreign-locked mechanical/summon/grave/attr/race bridges
    #   5. candidate           (< 4.5): fallback only for tiny/synthetic pools
    role_bucket = "candidate"
    generic_subrole: Optional[str] = None

    if archetype_hit:
        role_bucket = "axis_core"
        score = (
            20.0
            + 0.8 * min(3, len(matched_nodes))
            + 0.45 * min(4, len(filled_functions))
            + (0.5 if not fact.is_normal else -1.5)
            + 0.8 * float(gap_hits)
            + deck_bonus
            + 0.05 * min(3, max_copies)
            + canon_bonus
        )
    elif direct_ref_hit:
        role_bucket = "summon_companion" if fact.is_extra else "theme_support"
        score = (
            15.5
            + 0.8 * min(3, len(matched_nodes))
            + 0.5 * min(4, len(filled_functions))
            + (0.9 if "search" in roles or "fusion" in roles or "special_summon" in roles else 0.0)
            + (0.5 if (fact.card_type & 0x80002) == 0x80002 else 0.0)
            + 0.9 * float(gap_hits)
            + deck_bonus
            + 0.05 * min(3, max_copies)
            + canon_bonus
        )
    elif eff_generic_role is not None:
        g_score, is_staple = _score_generic_utility(
            fact,
            eff_generic_role,
            core_ctx,
            spec,
            max_copies,
            filled_functions,
            matched_nodes,
        )
        if is_staple or gap_hits > 0:
            role_bucket = "generic_utility"
            generic_subrole = eff_generic_role
            score = min(14.0, g_score) + 1.5 * float(gap_hits) + deck_bonus + canon_bonus
        else:
            role_bucket = "candidate"
            score = max(0.3, g_score - 2.0) + deck_bonus + canon_bonus
    elif not foreign_locked and not fact.is_normal and (gap_hits > 0 or not _has_absent_subtype_lock(fact, core_ctx)):
        # True cross-effect bridges WITHOUT foreign-archetype or absent-subtype lock-in:
        # e.g., universal Fusion spells (Super Poly, Instant Fusion, King of the Swamp),
        # generic grave millers/shufflers (Agido, Kelbek, Keldo, Mudora),
        # or non-locked attribute/race/summon extenders sharing core profile.
        bridge_score = 0.0
        bridge_reasons: list[str] = []
        is_unconditional_blind_mill = ("从双方卡组上面把" in desc or "从卡组上面把" in desc) and "送去墓地" in desc

        # Universal fusion/summon mechanism bridge
        if "fusion" in core_ctx["core_summon_kinds"]:
            if ("fusion" in roles or "融合召唤" in desc) and not fact.is_extra:
                bridge_score += 3.2
                bridge_reasons.append("fusion_bridge")
                if "不能对应这张卡的发动" in desc or "对方场上的怪兽" in desc:
                    bridge_score += 1.4
                if "当作融合召唤" in desc:
                    bridge_score += 0.9
            if "融合素材的代替" in desc or "融合素材怪兽代用" in desc:
                bridge_score += 3.0
                bridge_reasons.append("fusion_substitute")

        # Grave-mill / grave-trigger / grave-shuffle synergy (non-locked!)
        if core_ctx["core_uses_grave"]:
            if is_unconditional_blind_mill:
                bridge_score += 3.6
                bridge_reasons.append("blind_mill_bridge")
                if "从手卡·卡组送去墓地的场合" in desc or "被效果送去墓地" in desc:
                    bridge_score += 1.4
            elif "卡组送墓" in card_eff_tags and "从卡组" in desc and "送去墓地" in desc:
                bridge_score += 2.4
                bridge_reasons.append("deck_mill_bridge")
            if "墓地的卡" in desc and "回到卡组" in desc and "quick_reactive" in roles:
                bridge_score += 2.5
                bridge_reasons.append("grave_shuffle_bridge")

        # Shared core race / attribute / level extender without archetype lock
        ref_races = core_ctx["core_main_races"] if not fact.is_extra else core_ctx["core_races"]
        ref_attrs = core_ctx["core_main_attrs"] if not fact.is_extra else core_ctx["core_attrs"]
        race_match = bool(fact.is_monster and fact.race in ref_races)
        attr_match = bool(fact.is_monster and fact.attribute in ref_attrs)
        level_match = bool(fact.is_monster and not fact.is_extra and fact.printed_level in core_ctx["core_levels"])
        if race_match and ("special_summon" in roles or "search" in roles or "send_grave" in roles):
            bridge_score += 1.4
            bridge_reasons.append("shared_race_extender")
        if attr_match and ("special_summon" in roles or "search" in roles or "send_grave" in roles):
            bridge_score += 0.7
        if level_match and (race_match or attr_match) and "special_summon" in roles:
            bridge_score += 0.6

        # Penalize Tribute-summon-only / cannot-be-Special-Summoned Main Deck bricks (e.g. Sky Scourge)
        if not fact.is_extra and "这张卡不能特殊召唤" in desc and "上级召唤" in desc:
            bridge_score -= 4.5

        # Penalize tribal/attribute-locked extenders whose text targets a race/attribute absent from core
        # (use Main-deck core races/attrs so Extra-only types like Fiend Kaleido-Heart don't unlock Main Fiend bricks).
        core_race_names = {_RACE_TEXT_MAP[r] for r in core_ctx["core_main_races"] if r in _RACE_TEXT_MAP}
        core_attr_names = {_ATTR_TEXT_MAP[a] for a in core_ctx["core_main_attrs"] if a in _ATTR_TEXT_MAP}
        if not is_unconditional_blind_mill and "grave_shuffle_bridge" not in bridge_reasons:
            mentioned_races = [rn for rn in _RACE_TEXT_MAP.values() if rn in desc]
            if mentioned_races and core_race_names and not any(rn in core_race_names for rn in mentioned_races):
                bridge_score -= 3.8
            mentioned_attrs = [an for an in _ATTR_TEXT_MAP.values() if an in desc]
            if mentioned_attrs and core_attr_names and not any(an in core_attr_names for an in mentioned_attrs):
                bridge_score -= 2.2

        if matched_nodes:
            bridge_score += 1.1 * min(2, len(matched_nodes))
        if filled_functions:
            bridge_score += 0.45 * min(3, len(filled_functions))
        if max_copies < 3:
            bridge_score += 0.6
        if gap_hits > 0:
            bridge_score += 2.0 * float(gap_hits)

        if bridge_score >= 2.2 or gap_hits > 0:
            role_bucket = "cross_effect_bridge"
            score = 5.5 + min(7.0, bridge_score) + deck_bonus + canon_bonus
        else:
            role_bucket = "candidate"
            score = 1.0 + max(0.0, 0.5 * bridge_score) + deck_bonus + canon_bonus
    elif secondary_ref_hit and not foreign_locked and not fact.is_normal:
        # Non-locked secondary lore-adjacent cards only (never foreign-archetype locked cards)
        role_bucket = "cross_effect_bridge"
        score = (
            6.2
            + 0.4 * min(2, len(matched_nodes))
            + 0.3 * min(2, len(filled_functions))
            + 1.2 * float(gap_hits)
            + deck_bonus
            + canon_bonus
        )
    else:
        # Foreign-archetype locked or normal filler: keep strictly out of core/bridge/utility!
        role_bucket = "candidate"
        score = (
            (1.8 * float(gap_hits) if gap_hits else 0.0)
            + 0.15 * min(2, len(filled_functions))
            + deck_bonus
            + canon_bonus
        )
        if fact.is_normal and gap_hits == 0:
            score = max(0.0, deck_bonus)

    if "has_restriction" in roles and role_bucket not in ("axis_core", "theme_support", "summon_companion"):
        score -= 0.08

    conditions: list[str] = []
    if max_copies < 3:
        conditions.append(f"banlist_limit={max_copies}")
    if "has_restriction" in roles and fact.tags.get("restriction"):
        conditions.extend(f"restriction:{r}" for r in fact.tags["restriction"][:3])
    if fact.tags.get("condition"):
        conditions.extend(f"condition:{c}" for c in fact.tags["condition"][:2])

    return {
        "card_id": fact.card_id,
        "canonical_id": _canonical_id(fact),
        "name": fact.name,
        "zone": "extra" if fact.is_extra else "main",
        "max_legal_copies": max_copies,
        "filled_functions": filled_functions,
        "matched_nodes": matched_nodes,
        "role_bucket": role_bucket,
        "generic_role": generic_subrole or fact.generic_role,
        "foreign_archetype_locked": foreign_locked,
        "conditions": conditions,
        "prerequisites": list(fact.quoted_refs[:4]),
        "score": round(score, 4),
        "evidence_refs": [
            f"bucket:{role_bucket}",
            *(["archetype_match"] if archetype_hit else []),
            *(["cross_ref_match"] if direct_ref_hit else []),
            *(["secondary_ref_match"] if secondary_ref_hit else []),
            *(["generic_staple:" + generic_subrole] if generic_subrole else []),
            *(["gap_match"] if gap_hits else []),
        ],
    }


def _select_balanced_candidates(
    scored_rows: list[dict[str, Any]],
    limit: int,
    *,
    current_deck: Optional[dict[int, int]] = None,
) -> list[dict[str, Any]]:
    """Select up to `limit` distinct-identity cards with strict tiering and balanced staple sub-quotas."""
    selected: list[dict[str, Any]] = []
    seen_cids: set[int] = set()
    seen_canons: set[int] = set()
    deck_set = set(current_deck.keys()) if current_deck else set()

    def _try_add(row: dict[str, Any], *, allow_dup_canon: bool = False) -> bool:
        if len(selected) >= limit:
            return False
        cid = row["card_id"]
        canon = row.get("canonical_id", cid)
        if cid in seen_cids:
            return False
        if not allow_dup_canon and canon in seen_canons and cid not in deck_set:
            return False
        selected.append(row)
        seen_cids.add(cid)
        seen_canons.add(canon)
        return True

    # 1. axis_core (up to 45% of limit, minimum 16 when limit >= 16)
    core_cap = max(min(limit, 16), int(limit * 0.45))
    taken = 0
    for row in scored_rows:
        if taken >= core_cap or len(selected) >= limit:
            break
        if row["role_bucket"] == "axis_core" and _try_add(row):
            taken += 1

    # 2. theme_support & summon_companion (direct explicit theme references — ALWAYS enter!)
    support_cap = max(min(limit, 12), int(limit * 0.25))
    taken = 0
    for row in scored_rows:
        if taken >= support_cap or len(selected) >= limit:
            break
        if row["role_bucket"] in ("theme_support", "summon_companion") and _try_add(row):
            taken += 1

    # 3. generic_utility with balanced sub-quotas across all 5 staple categories
    if limit >= 20:
        sub_quotas = (
            ("handtrap", max(3, round(limit * 0.09))),
            ("consistency_spell", max(3, round(limit * 0.08))),
            ("board_breaker", max(3, round(limit * 0.08))),
            ("trap_disruption", max(2, round(limit * 0.06))),
            ("generic_extra", max(4, round(limit * 0.12))),
        )
    else:
        sub_quotas = (
            ("handtrap", 1),
            ("consistency_spell", 1),
            ("board_breaker", 1),
            ("trap_disruption", 1),
            ("generic_extra", 1),
        )
    for subrole, cap in sub_quotas:
        taken = 0
        for row in scored_rows:
            if taken >= cap or len(selected) >= limit:
                break
            if row["role_bucket"] == "generic_utility" and row.get("generic_role") == subrole and _try_add(row):
                taken += 1

    # 4. cross_effect_bridge (non-foreign-locked mechanism/summon/grave/race/attr bridges)
    bridge_cap = max(8, int(limit * 0.35))
    taken = 0
    for row in scored_rows:
        if taken >= bridge_cap or len(selected) >= limit:
            break
        if row["role_bucket"] == "cross_effect_bridge" and _try_add(row):
            taken += 1

    # 5. Any remaining high-value axis_core / theme_support / generic_utility / cross_effect_bridge
    for row in scored_rows:
        if len(selected) >= limit:
            break
        if row["role_bucket"] != "candidate":
            _try_add(row)

    # 6. Fallback to candidate bucket ONLY if pool is small/synthetic and still under limit
    for row in scored_rows:
        if len(selected) >= limit:
            break
        if not row.get("foreign_archetype_locked"):
            _try_add(row)
    for row in scored_rows:
        if len(selected) >= limit:
            break
        _try_add(row)

    # Sort final selected list by descending score for clean downstream ordering
    selected.sort(key=lambda r: (-r["score"], 0 if r["zone"] == "main" else 1, r["card_id"]))
    return selected


def screen_candidates_for_pool(
    store: CardFactStore,
    pred: PredicateInvertedIndex,
    construction_pool: dict[str, Any],
    legal_pool: Iterable[int],
    *,
    banlist_limits: Optional[dict[int, int]] = None,
    banlist_section: Optional[str] = None,
    theme_predicates: Iterable[dict[str, Any]] = (),
    current_deck: Optional[dict[int, int]] = None,
    limit: int = 128,
    catalog: Any = None,
    assets: Any = None,
) -> dict[str, Any]:
    """D4 screening: project a card-ID-free ConstructionPool onto legal_pool to return CandidateCardPool."""
    _ = pred
    spec = _extract_pool_spec(construction_pool, theme_predicates)
    pool_sha = canonical_digest({"construction_pool": construction_pool, "theme_predicates": spec["predicates"]})
    legal_ids = [int(c) for c in legal_pool]

    eligible_facts: list[tuple[CardFact, int]] = []
    for cid in legal_ids:
        fact = store.get(cid)
        if fact is None:
            continue
        max_c = _banlist_max_copies(cid, fact, banlist_limits)
        if max_c <= 0:
            continue
        eligible_facts.append((fact, max_c))

    core_ctx = _collect_core_context(eligible_facts, spec, pred=pred)

    scored_rows = []
    for fact, max_c in eligible_facts:
        row = _score_pool_card(
            fact,
            spec,
            max_copies=max_c,
            core_ctx=core_ctx,
            current_deck=current_deck,
        )
        if row["score"] > 0.2 or (current_deck and fact.card_id in current_deck):
            scored_rows.append(row)

    scored_rows.sort(
        key=lambda r: (
            -r["score"],
            0 if r["card_id"] == r.get("canonical_id", r["card_id"]) else 1,
            0 if r["zone"] == "main" else 1,
            r["card_id"],
        )
    )
    selected = _select_balanced_candidates(scored_rows, limit, current_deck=current_deck)

    by_function: dict[str, list[int]] = defaultdict(list)
    for row in selected:
        for fn in row["filled_functions"]:
            by_function[fn].append(row["card_id"])
    unfilled_functions = [fn for fn in spec["desired_functions"] if not by_function.get(fn)]

    # Synthesize D1-stratified mechanism group summary over screened core/bridge cards
    screened_counts = {row["card_id"]: row["max_legal_copies"] for row in selected[:48]}
    summon_procs = extract_summon_procedures(store, screened_counts, catalog=catalog, assets=assets)
    cross_links = build_cross_effect_links(store, screened_counts, catalog=catalog, assets=assets)
    core_members = [
        row["card_id"]
        for row in selected
        if row["role_bucket"] in ("axis_core", "theme_support", "summon_companion", "cross_effect_bridge")
    ][:16]
    mechanism_groups = (
        [stratify_mechanism_package(store, core_members, screened_counts, summon_procs, cross_links, evidence_refs=("pool_screening",))]
        if core_members
        else []
    )

    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "candidate_card_pool",
        "construction_pool_sha256": pool_sha,
        "legal_pool_count": len(legal_ids),
        "screened_count": len(selected),
        "banlist_mode": "enforced" if (banlist_section or banlist_limits) else "ignored",
        "banlist_section": banlist_section,
        "candidates": selected,
        "candidate_ids": [r["card_id"] for r in selected],
        "by_function": dict(by_function),
        "unfilled_functions": unfilled_functions,
        "mechanism_groups": mechanism_groups,
    }


def supplement_candidates_for_gaps(
    store: CardFactStore,
    pred: PredicateInvertedIndex,
    construction_pool: dict[str, Any],
    legal_pool: Iterable[int],
    existing_candidate_pool: dict[str, Any],
    gaps: Iterable[dict[str, Any]],
    *,
    banlist_limits: Optional[dict[int, int]] = None,
    banlist_section: Optional[str] = None,
    current_deck: Optional[dict[int, int]] = None,
    limit: int = 48,
    catalog: Any = None,
    assets: Any = None,
) -> dict[str, Any]:
    """Re-screen legal_pool specifically targeting missing functions, material queries, or replacing dead cards."""
    _ = pred
    _ = (catalog, assets)
    spec = _extract_pool_spec(construction_pool)
    existing_ids = {int(c) for c in (existing_candidate_pool.get("candidate_ids") or ())}
    excluded_dead: set[int] = set()
    missing_queries: list[dict[str, Any]] = []
    gap_functions: list[str] = []

    for g in gaps or ():
        if not isinstance(g, dict):
            continue
        if g.get("kind") == "dead_slot" and isinstance(g.get("card_id"), int):
            excluded_dead.add(int(g["card_id"]))
        if isinstance(g.get("query"), dict):
            missing_queries.append(dict(g["query"]))
        for fn in (g.get("functions") or ()):
            s = str(fn).strip()
            if s and s not in gap_functions:
                gap_functions.append(s)
        if g.get("function"):
            s = str(g["function"]).strip()
            if s and s not in gap_functions:
                gap_functions.append(s)

    if gap_functions:
        spec = dict(spec, desired_functions=list(dict.fromkeys([*gap_functions, *spec["desired_functions"]])))

    eligible_facts: list[tuple[CardFact, int]] = []
    for raw_cid in legal_pool:
        cid = int(raw_cid)
        fact = store.get(cid)
        if fact is None:
            continue
        max_c = _banlist_max_copies(cid, fact, banlist_limits)
        if max_c <= 0:
            continue
        eligible_facts.append((fact, max_c))

    # Strictly derive core_ctx from spec['predicates'], NEVER from arbitrary existing_ids!
    core_ctx = _collect_core_context(eligible_facts, spec, pred=pred)

    existing_canons = {
        _canonical_id(f)
        for cid in (existing_ids - excluded_dead)
        if (f := store.get(cid)) is not None
    }

    scored_additions: list[dict[str, Any]] = []
    for fact, max_c in eligible_facts:
        cid = fact.card_id
        if cid in existing_ids or cid in excluded_dead:
            continue
        if _canonical_id(fact) in existing_canons:
            continue
        row = _score_pool_card(
            fact,
            spec,
            max_copies=max_c,
            core_ctx=core_ctx,
            missing_queries=missing_queries,
            current_deck=current_deck,
        )
        # Reject foreign-archetype-locked or absent-subtype-locked cards unless explicitly queried
        if (row.get("foreign_archetype_locked") or _has_absent_subtype_lock(fact, core_ctx)) and "gap_match" not in row["evidence_refs"]:
            continue
        if (
            any(fn in gap_functions for fn in row["filled_functions"])
            or "gap_match" in row["evidence_refs"]
            or row["role_bucket"] in ("axis_core", "theme_support", "summon_companion", "generic_utility", "cross_effect_bridge")
        ):
            scored_additions.append(row)

    scored_additions.sort(
        key=lambda r: (
            -r["score"],
            0 if r["card_id"] == r.get("canonical_id", r["card_id"]) else 1,
            0 if r["zone"] == "main" else 1,
            r["card_id"],
        )
    )
    added: list[dict[str, Any]] = []
    added_canons: set[int] = set()
    for row in scored_additions:
        if len(added) >= limit:
            break
        canon = row.get("canonical_id", row["card_id"])
        if canon in added_canons:
            continue
        added.append(row)
        added_canons.add(canon)

    base_cands = [dict(c) for c in (existing_candidate_pool.get("candidates") or ()) if int(c["card_id"]) not in excluded_dead]
    merged_cands = base_cands + added
    by_function: dict[str, list[int]] = defaultdict(list)
    for row in merged_cands:
        for fn in row.get("filled_functions") or ():
            by_function[fn].append(int(row["card_id"]))

    addressed = [fn for fn in gap_functions if by_function.get(fn)]
    remaining = [fn for fn in gap_functions if not by_function.get(fn)]

    merged_pool = {
        **existing_candidate_pool,
        "screened_count": len(merged_cands),
        "candidates": merged_cands,
        "candidate_ids": [int(r["card_id"]) for r in merged_cands],
        "by_function": dict(by_function),
        "unfilled_functions": [fn for fn in spec["desired_functions"] if not by_function.get(fn)],
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "supplement_round": int(existing_candidate_pool.get("supplement_round", 0)) + 1,
        "excluded_dead_cards": sorted(excluded_dead),
        "added_candidates": added,
        "added_ids": [int(r["card_id"]) for r in added],
        "addressed_gaps": addressed,
        "remaining_gaps": remaining,
        "merged_candidate_pool": merged_pool,
    }
