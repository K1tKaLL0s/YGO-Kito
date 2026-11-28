"""Card fact store, static predicate inverted index, train-only cooccurrence PMI, and versioned mechanism library."""
from collections import Counter, defaultdict
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
import sqlite3
from typing import Any, Optional

from .contracts import canonical_digest

EXTRA_TYPE_MASK = 0x40 | 0x2000 | 0x800000 | 0x4000000
TOKEN_TYPE_MASK = 0x4000
RITUAL_MONSTER_MASK = 0x81
RITUAL_SPELL_MASK = 0x82
IGNORE_BANLIST = "ignore"

# Broad/generic tags & setcodes that do NOT constitute a cohesive playable deck axis on their own
GENERIC_EXCLUDED_SETCODES = frozenset({0x1b2, 0x48, 0xcf})  # 欢聚友伴, No., 混沌
GENERIC_EXCLUDED_FIELDS = frozenset({"欢聚友伴", "No.", "CNo.", "混沌"})
_QUOTE_REF_RE = re.compile(r"「([^「」]{1,28})」")

_EFFECT_ROLE_MAP = {
    "检索": "search",
    "加入手牌": "search",
    "特召": "special_summon",
    "送墓": "send_grave",
    "卡组送墓": "send_grave",
    "回收": "recover",
    "回手": "recover",
    "回卡组": "recover",
    "融合召唤": "fusion",
    "同调召唤": "synchro",
    "超量召唤": "xyz",
    "连接召唤": "link",
    "仪式召唤": "ritual",
    "效果无效": "negate_disrupt",
    "发动无效": "negate_disrupt",
    "响应限制": "negate_disrupt",
    "破坏": "removal",
    "除外": "removal",
    "抽卡": "draw",
    "效果破坏保护": "protection",
    "战斗破坏保护": "protection",
    "破坏代替": "protection",
    "效果不受": "protection",
    "取对象保护": "protection",
    "无效化保护": "protection",
    "卡名变更": "name_alias",
    "等级变更": "level_mod",
}
_COST_ROLE_MAP = {
    "送墓": "cost_send_grave",
    "除外": "cost_banish",
    "丢弃手卡": "cost_discard",
    "解放": "cost_tribute",
    "支付LP": "cost_lp",
}
_QUICK_CONNECTORS = frozenset({"效果发动时", "对方回合", "被破坏", "破坏送墓", "被效果送墓"})


def _normalize_banlist_section(section: Optional[str]) -> str:
    if not section:
        return "2026.10"
    s = str(section).strip()
    low = s.lower()
    if low in ("ignore", "none", "off", "env:banlist_ignored"):
        return IGNORE_BANLIST
    core = low
    if core.startswith("env:"):
        core = core[4:]
    if core.endswith("_ocg"):
        core = core[:-4]
    m_full = re.fullmatch(r"(20\d{2})\.0?(\d{1,2})", core)
    if m_full:
        return f"{m_full.group(1)}.{int(m_full.group(2))}"
    m_short = re.fullmatch(r"(\d{2})\.0?(\d{1,2})", core)
    if m_short:
        return f"20{m_short.group(1)}.{int(m_short.group(2))}"
    m_compact = re.fullmatch(r"(\d{2})(\d{2})", core)
    if m_compact:
        return f"20{m_compact.group(1)}.{int(m_compact.group(2))}"
    return s


def _extract_quoted_refs(name: str, desc: str) -> tuple[str, ...]:
    cleaned = desc or ""
    if name:
        cleaned = cleaned.replace(f"「{name}」的", "")
        cleaned = cleaned.replace(f"「{name}」", f"«SELF:{name}»" if "「" not in name else "")
    cleaned = re.sub(r"这个卡名[^。]*。", "", cleaned)
    cleaned = cleaned.replace("「欢聚友伴」怪兽的效果", "")
    refs = []
    seen = set()
    for m in _QUOTE_REF_RE.findall(cleaned):
        q = m.strip()
        if not q or q == name or q in GENERIC_EXCLUDED_FIELDS or q in seen:
            continue
        seen.add(q)
        refs.append(q)
    return tuple(refs)


def _derive_semantic_profile(
    *,
    name: str,
    desc: str,
    card_type: int,
    setcodes: tuple[int, ...],
    tags: dict[str, tuple[str, ...]],
    connectors: tuple[str, ...],
    quoted_refs: tuple[str, ...],
) -> tuple[tuple[str, ...], bool, bool, bool, Optional[str]]:
    roles = set()
    for eff in tags.get("effect", ()):
        if eff in _EFFECT_ROLE_MAP:
            roles.add(_EFFECT_ROLE_MAP[eff])
    for cst in tags.get("cost", ()):
        if cst in _COST_ROLE_MAP:
            roles.add(_COST_ROLE_MAP[cst])
    if tags.get("restriction"):
        roles.add("has_restriction")
    conn_set = set(connectors)
    if conn_set & _QUICK_CONNECTORS:
        roles.add("quick_reactive")
    if "ss" in conn_set:
        roles.add("special_summon")
    if "起动" in conn_set:
        roles.add("ignition")

    is_extra = bool(card_type & EXTRA_TYPE_MASK)
    is_monster = bool(card_type & 0x1)
    is_normal = bool(card_type & 0x10) and not bool(card_type & 0x20)
    is_spell = bool(card_type & 0x2)
    is_trap = bool(card_type & 0x4)
    is_ritual_monster = (card_type & RITUAL_MONSTER_MASK) == RITUAL_MONSTER_MASK
    is_ritual_spell = (card_type & RITUAL_SPELL_MASK) == RITUAL_SPELL_MASK
    mentions_ritual = is_ritual_monster or is_ritual_spell or ("仪式魔法" in desc and "仪式怪兽" in desc)
    if mentions_ritual:
        roles.add("ritual")

    archetype_fields = [f for f in tags.get("field", ()) if f not in GENERIC_EXCLUDED_FIELDS]
    archetype_scs = [sc for sc in setcodes if sc not in GENERIC_EXCLUDED_SETCODES]
    has_archetype = bool(archetype_fields or archetype_scs)

    generic_role: Optional[str] = None
    if is_normal:
        generic_role = "normal_filler"
    elif is_extra:
        if not has_archetype or (set(tags.get("field", ())) <= GENERIC_EXCLUDED_FIELDS and not quoted_refs):
            generic_role = "generic_extra"
    elif not has_archetype and not quoted_refs and not mentions_ritual:
        if is_monster:
            if (
                ("quick_reactive" in roles or "对方回合" in desc or "手卡丢弃" in desc or "从手卡送去墓地" in desc)
                and ({"negate_disrupt", "draw", "removal", "cost_send_grave", "cost_discard"} & roles or "这个回合" in desc)
            ):
                generic_role = "handtrap"
        elif is_spell:
            if "draw" in roles or "search" in roles or "send_grave" in roles:
                generic_role = "consistency_spell"
            elif "removal" in roles or "negate_disrupt" in roles:
                generic_role = "board_breaker"
        elif is_trap:
            if "negate_disrupt" in roles or "removal" in roles:
                generic_role = "trap_disruption"
    elif is_monster and (set(tags.get("field", ())) <= GENERIC_EXCLUDED_FIELDS) and (0x1b2 in setcodes):
        generic_role = "handtrap"

    if generic_role:
        roles.add("standalone_generic")

    return tuple(sorted(roles)), is_ritual_spell, is_ritual_monster, mentions_ritual, generic_role


@dataclass(frozen=True)
class CardFact:
    card_id: int
    alias: int
    name: str
    desc: str
    card_type: int
    attribute: int
    race: int
    level: int
    atk: int
    defense: int
    setcodes: tuple[int, ...]
    ot: int
    limit: int
    tags: dict[str, tuple[str, ...]]
    connectors: tuple[str, ...]
    payload: Optional[dict[str, Any]] = None
    semantic_roles: tuple[str, ...] = ()
    quoted_refs: tuple[str, ...] = ()
    is_ritual_spell: bool = False
    is_ritual_monster: bool = False
    mentions_ritual: bool = False
    generic_role: Optional[str] = None

    @property
    def is_extra(self) -> bool:
        return bool(self.card_type & EXTRA_TYPE_MASK)

    @property
    def is_monster(self) -> bool:
        return bool(self.card_type & 0x1)

    @property
    def is_normal(self) -> bool:
        return bool(self.card_type & 0x10) and not bool(self.card_type & 0x20)

    @property
    def is_tuner(self) -> bool:
        return bool(self.card_type & 0x1000)

    @property
    def is_spell(self) -> bool:
        return bool(self.card_type & 0x2)

    @property
    def is_trap(self) -> bool:
        return bool(self.card_type & 0x4)

    @property
    def link_rating(self) -> int:
        return (self.level & 0xFF) if (self.card_type & 0x4000000) else 0

    @property
    def printed_level(self) -> int:
        return 0 if (self.card_type & 0x4000000) else (self.level & 0xFF)

    @property
    def archetype_fields(self) -> tuple[str, ...]:
        return tuple(f for f in self.tags.get("field", ()) if f not in GENERIC_EXCLUDED_FIELDS)

    @property
    def archetype_setcodes(self) -> tuple[int, ...]:
        return tuple(sc for sc in self.setcodes if sc not in GENERIC_EXCLUDED_SETCODES)


def list_lflist_sections(path: Path) -> list[str]:
    """Return all `!section` names declared in `lflist.conf` in file order."""
    sections: list[str] = []
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        s = line.strip()
        if s.startswith("!") and len(s) > 1:
            sections.append(s[1:].strip())
    return sections


def parse_lflist(path: Path, section: str = "2026.10", *, strict: bool = False) -> dict[int, int]:
    target = _normalize_banlist_section(section)
    if target == IGNORE_BANLIST:
        return {}
    active, found, limits = False, False, {}
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line.startswith("!"):
            active = (line[1:].strip() == target)
            found |= active
        elif active and line and line[0].isdigit():
            parts = line.split()
            limits[int(parts[0])] = int(parts[1])
    if not found:
        if strict:
            raise ValueError(f"Unknown banlist section {section!r} (normalized={target!r}) in {path}")
        # Legacy fallback: take first section if requested section missing in non-strict mode
        for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line.startswith("!"):
                if active:
                    break
                active = True
            elif active and line and line[0].isdigit():
                parts = line.split()
                limits[int(parts[0])] = int(parts[1])
    return limits


def _unpack_setcodes(raw_setcode: int) -> tuple[int, ...]:
    packed = raw_setcode % (1 << 64)
    vals = []
    for i in range(4):
        sc = (packed >> (16 * i)) & 0xFFFF
        if sc:
            vals.append(sc)
    return tuple(vals)


class CardFactStore:
    """Read-only unified view over cards.cdb, effect-blocks-v1.sqlite3, and lflist.conf."""

    def __init__(self, cards_cdb: Path, effect_blocks_db: Path, lflist_path: Optional[Path] = None, banlist_section: str = "2026.10"):
        self.cards_cdb = Path(cards_cdb)
        self.effect_blocks_db = Path(effect_blocks_db)
        self.lflist_path = Path(lflist_path) if lflist_path else None
        self.banlist_section = _normalize_banlist_section(banlist_section)
        self.available_banlist_sections: tuple[str, ...] = (
            tuple(list_lflist_sections(self.lflist_path))
            if (self.lflist_path and self.lflist_path.exists())
            else ()
        )
        self.banlist_limits: dict[str, dict[int, int]] = {}
        if self.lflist_path and self.lflist_path.exists():
            for sec in sorted({self.banlist_section, "2026.10", "2026.7"}):
                if sec != IGNORE_BANLIST:
                    self.banlist_limits[sec] = parse_lflist(self.lflist_path, sec)
        self.limits = self.banlist_limits.get(self.banlist_section, {})

        self.cards_sha256 = canonical_digest({"path": self.cards_cdb.name, "size": self.cards_cdb.stat().st_size})
        self.effect_sha256 = canonical_digest({"path": self.effect_blocks_db.name, "size": self.effect_blocks_db.stat().st_size})

        self.facts: dict[int, CardFact] = {}
        self._load()

    def get_banlist_limits(self, banlist_section: str) -> dict[int, int]:
        """Return limit map for any historical section in `lflist.conf`, loading lazily on demand."""
        sec = _normalize_banlist_section(banlist_section)
        if sec == IGNORE_BANLIST:
            return {}
        if sec not in self.banlist_limits:
            if self.lflist_path and self.lflist_path.exists():
                self.banlist_limits[sec] = parse_lflist(self.lflist_path, sec, strict=True)
            else:
                raise ValueError(f"No lflist.conf configured to load banlist section {banlist_section!r}")
        return self.banlist_limits[sec]

    def limit_for(
        self,
        card_id: int,
        banlist_section: Optional[str] = None,
        *,
        custom_limits: Optional[dict[int, int]] = None,
    ) -> int:
        fact = self.facts.get(card_id)
        alias_id = (fact.alias or card_id) if fact is not None else card_id
        if custom_limits is not None:
            if card_id in custom_limits:
                return int(custom_limits[card_id])
            if alias_id in custom_limits:
                return int(custom_limits[alias_id])
            return 3
        if banlist_section is not None:
            sec = _normalize_banlist_section(banlist_section)
            if sec == IGNORE_BANLIST:
                return 3
            limits = self.get_banlist_limits(sec)
            if card_id in limits:
                return limits[card_id]
            if alias_id in limits:
                return limits[alias_id]
            return 3
        if card_id in self.limits:
            return self.limits[card_id]
        if alias_id in self.limits:
            return self.limits[alias_id]
        if fact is not None:
            return fact.limit
        return 3

    def _load(self):
        cdb = sqlite3.connect(self.cards_cdb.resolve().as_uri() + "?mode=ro", uri=True)
        cdb.row_factory = sqlite3.Row
        rows = {
            r["id"]: dict(r)
            for r in cdb.execute("SELECT d.*, t.name, t.desc FROM datas d JOIN texts t ON d.id = t.id")
        }
        cdb.close()

        eb = sqlite3.connect(self.effect_blocks_db.resolve().as_uri() + "?mode=ro", uri=True)
        tags_map: dict[int, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        for cid, dim, val in eb.execute("SELECT card_id, dimension, value FROM tags"):
            if val not in tags_map[cid][dim]:
                tags_map[cid][dim].append(val)
        conn_map: dict[int, list[str]] = defaultdict(list)
        for cid, kind in eb.execute("SELECT card_id, kind FROM connectors"):
            if kind not in conn_map[cid]:
                conn_map[cid].append(kind)
        payload_map: dict[int, dict[str, Any]] = {}
        for cid, payload_str in eb.execute("SELECT card_id, payload FROM cards"):
            if payload_str:
                try:
                    payload_map[cid] = json.loads(payload_str)
                except Exception:
                    pass
        eb.close()

        for cid, r in rows.items():
            alias = r["alias"] or cid
            limit = self.limits.get(cid, self.limits.get(alias, 3))
            raw_tags = tags_map.get(cid) or (tags_map.get(alias) if alias != cid else {}) or {}
            raw_conns = conn_map.get(cid) or (conn_map.get(alias) if alias != cid else ()) or ()
            tdict = {dim: tuple(vals) for dim, vals in raw_tags.items()}
            conns = tuple(raw_conns)
            scs = _unpack_setcodes(r["setcode"])
            name = r["name"] or ""
            desc = r["desc"] or ""
            qrefs = _extract_quoted_refs(name, desc)
            roles, is_r_spell, is_r_mon, mentions_r, g_role = _derive_semantic_profile(
                name=name,
                desc=desc,
                card_type=r["type"],
                setcodes=scs,
                tags=tdict,
                connectors=conns,
                quoted_refs=qrefs,
            )
            self.facts[cid] = CardFact(
                card_id=cid,
                alias=r["alias"],
                name=name,
                desc=desc,
                card_type=r["type"],
                attribute=r["attribute"],
                race=r["race"],
                level=r["level"],
                atk=r["atk"],
                defense=r["def"],
                setcodes=scs,
                ot=r["ot"],
                limit=limit,
                tags=tdict,
                connectors=conns,
                payload=payload_map.get(cid),
                semantic_roles=roles,
                quoted_refs=qrefs,
                is_ritual_spell=is_r_spell,
                is_ritual_monster=is_r_mon,
                mentions_ritual=mentions_r,
                generic_role=g_role,
            )

    def get(self, card_id: int) -> Optional[CardFact]:
        return self.facts.get(card_id)

    def snapshot_key(self) -> str:
        return canonical_digest({
            "cards_count": len(self.facts),
            "banlist_section": self.banlist_section,
            "limits_digest": canonical_digest(sorted(self.limits.items())),
        })


class PredicateInvertedIndex:
    """Channel 1: static effect-predicate & text-reference inverted index over legal cards (Section 3.2)."""

    def __init__(self, store: CardFactStore):
        self.store = store
        self.by_tag: dict[tuple[str, str], set[int]] = defaultdict(set)
        self.by_connector: dict[str, set[int]] = defaultdict(set)
        self.by_field: dict[str, set[int]] = defaultdict(set)
        self.by_setcode: dict[int, set[int]] = defaultdict(set)
        self.by_race: dict[int, set[int]] = defaultdict(set)
        self.by_attr: dict[int, set[int]] = defaultdict(set)
        self.by_level: dict[int, set[int]] = defaultdict(set)
        self.by_name: dict[str, set[int]] = defaultdict(set)
        self.by_quoted_ref: dict[str, set[int]] = defaultdict(set)
        self.ritual_cards: set[int] = set()
        self.card_predicates: dict[int, set[str]] = defaultdict(set)
        self._build()

    def _build(self):
        for cid, fact in self.store.facts.items():
            if fact.card_type & TOKEN_TYPE_MASK or not (fact.ot & 1):
                continue
            for dim, vals in fact.tags.items():
                for val in vals:
                    self.by_tag[(dim, val)].add(cid)
                    self.card_predicates[cid].add(f"{dim}:{val}")
                    if dim == "field" and val not in GENERIC_EXCLUDED_FIELDS:
                        self.by_field[val].add(cid)
            for conn in fact.connectors:
                self.by_connector[conn].add(cid)
                self.card_predicates[cid].add(f"conn:{conn}")
            for role in fact.semantic_roles:
                self.card_predicates[cid].add(f"role:{role}")
            for sc in fact.archetype_setcodes:
                self.by_setcode[sc].add(cid)
            if fact.name:
                self.by_name[fact.name].add(cid)
            for qr in fact.quoted_refs:
                self.by_quoted_ref[qr].add(cid)
            if fact.mentions_ritual:
                self.ritual_cards.add(cid)
            if fact.is_monster:
                if fact.race:
                    self.by_race[fact.race].add(cid)
                if fact.attribute:
                    self.by_attr[fact.attribute].add(cid)
                if fact.printed_level:
                    self.by_level[fact.printed_level].add(cid)

    def query_predicates(self, card_id: int) -> set[str]:
        return set(self.card_predicates.get(card_id, ()))

    def _explicit_ref_match(self, fa: CardFact, fb: CardFact) -> bool:
        if any(
            q == fb.name or q in fb.archetype_fields or (len(q) >= 2 and q in fb.name and not fb.is_normal)
            for q in fa.quoted_refs
        ):
            return True
        if any(
            q == fa.name or q in fa.archetype_fields or (len(q) >= 2 and q in fa.name and not fa.is_normal)
            for q in fb.quoted_refs
        ):
            return True
        return False

    def static_link_score(self, a: int, b: int) -> tuple[float, tuple[str, ...]]:
        """Compute static supply/demand/shared-archetype/text-reference compatibility between two cards."""
        fa = self.store.get(a)
        fb = self.store.get(b)
        if fa is None or fb is None or a == b:
            return 0.0, ()

        has_explicit_ref = self._explicit_ref_match(fa, fb)
        shared_fields = set(fa.archetype_fields) & set(fb.archetype_fields)
        shared_sc = set(fa.archetype_setcodes) & set(fb.archetype_setcodes)
        is_ritual_pair = (
            (fa.is_ritual_spell and fb.is_ritual_monster)
            or (fb.is_ritual_spell and fa.is_ritual_monster)
            or (fa.mentions_ritual and (fb.is_ritual_spell or fb.is_ritual_monster) and not fa.is_extra)
            or (fb.mentions_ritual and (fa.is_ritual_spell or fa.is_ritual_monster) and not fb.is_extra)
        )

        # Standalone generics (e.g. Ash + S:P, Mulcharmy + Mulcharmy, random vanilla + generic) never form an axis
        # unless connected by an explicit card-name/archetype/ritual reference.
        both_standalone = bool(fa.generic_role and fb.generic_role)
        any_vanilla = bool(fa.is_normal or fb.is_normal)
        if not has_explicit_ref and not shared_fields and not shared_sc and not is_ritual_pair:
            if both_standalone or any_vanilla:
                return 0.0, ()
            if fa.generic_role in ("handtrap", "board_breaker", "consistency_spell", "trap_disruption"):
                return 0.0, ()
            if fb.generic_role in ("handtrap", "board_breaker", "consistency_spell", "trap_disruption"):
                return 0.0, ()

        reasons = []
        score = 0.0

        if has_explicit_ref:
            score += 0.65
            reasons.append("explicit_name_ref")
        if shared_fields or shared_sc:
            score += 0.55
            reasons.append("shared_archetype_field")
        if is_ritual_pair:
            score += 0.50
            reasons.append("ritual_supply_link")

        ra, rb = set(fa.semantic_roles), set(fb.semantic_roles)
        # Meaningful supply-demand or extension inside compatible archetypes/monsters
        compatible_profile = (
            has_explicit_ref
            or bool(shared_fields)
            or bool(shared_sc)
            or is_ritual_pair
            or (fa.is_monster and fb.is_monster and (
                (fa.race and fa.race == fb.race)
                or (fa.attribute and fa.attribute == fb.attribute)
                or (fa.printed_level and fa.printed_level == fb.printed_level and not fa.is_extra and not fb.is_extra)
            ))
        )
        if compatible_profile:
            if (("send_grave" in ra or "cost_send_grave" in ra) and ({"recover", "fusion", "special_summon"} & rb)) or (
                ("send_grave" in rb or "cost_send_grave" in rb) and ({"recover", "fusion", "special_summon"} & ra)
            ):
                score += 0.25
                reasons.append("grave_supply_to_consumer")
            if ("search" in ra and not fb.is_normal) or ("search" in rb and not fa.is_normal):
                score += 0.20
                reasons.append("search_to_target")
            if ({"special_summon", "fusion", "synchro", "xyz", "link", "ritual"} & ra) and (
                {"special_summon", "fusion", "synchro", "xyz", "link", "ritual"} & rb
            ):
                score += 0.15
                reasons.append("extension_chain_connectors")

        if not has_explicit_ref and not shared_fields and not shared_sc and not is_ritual_pair:
            # Cap non-archetype incidental race/attr similarity well below strong-axis threshold (0.45)
            score = min(score, 0.35)

        return min(1.0, round(score, 4)), tuple(sorted(set(reasons)))

    def deck_candidate_pairs(self, deck_card_ids: list[int], max_pairs: int = 4096) -> list[tuple[float, int, int, tuple[str, ...]]]:
        """Prioritized inverted-bucket pair retrieval (immune to deck-size ascending-ID truncation)."""
        uniq = sorted(set(deck_card_ids))
        deck_set = set(uniq)
        candidate_pairs: set[tuple[int, int]] = set()

        # 1. Explicit text-reference & archetype buckets
        for a in uniq:
            fa = self.store.get(a)
            if fa is None:
                continue
            for qr in fa.quoted_refs:
                for b in self.by_name.get(qr, set()) & deck_set:
                    if b != a:
                        candidate_pairs.add((min(a, b), max(a, b)))
                for b in self.by_field.get(qr, set()) & deck_set:
                    if b != a:
                        candidate_pairs.add((min(a, b), max(a, b)))
                if len(qr) >= 2:
                    for b in uniq:
                        if b != a:
                            fb = self.store.get(b)
                            if fb is not None and not fb.is_normal and qr in fb.name:
                                candidate_pairs.add((min(a, b), max(a, b)))
            for ftag in fa.archetype_fields:
                for b in self.by_field.get(ftag, set()) & deck_set:
                    if b != a:
                        candidate_pairs.add((min(a, b), max(a, b)))
            for sc in fa.archetype_setcodes:
                for b in self.by_setcode.get(sc, set()) & deck_set:
                    if b != a:
                        candidate_pairs.add((min(a, b), max(a, b)))

        # 2. Ritual bridge pairs within the deck
        deck_rituals = sorted(deck_set & self.ritual_cards)
        for i, a in enumerate(deck_rituals):
            for b in deck_rituals[i + 1:]:
                candidate_pairs.add((a, b))

        # 3. Same-race/attribute/level non-generic fallback for smaller pools
        non_gen = [
            c for c in uniq
            if self.store.get(c) is not None and not self.store.get(c).generic_role
        ]
        if len(non_gen) <= 45:
            for i, a in enumerate(non_gen):
                fa = self.store.get(a)
                for b in non_gen[i + 1:]:
                    fb = self.store.get(b)
                    if fa.is_monster and fb.is_monster and (
                        (fa.race and fa.race == fb.race)
                        or (fa.attribute and fa.attribute == fb.attribute)
                        or (fa.printed_level and fa.printed_level == fb.printed_level and not fa.is_extra and not fb.is_extra)
                    ):
                        candidate_pairs.add((a, b))

        scored = []
        for a, b in sorted(candidate_pairs):
            sc, reasons = self.static_link_score(a, b)
            if sc > 0.0:
                scored.append((sc, a, b, reasons))
        scored.sort(key=lambda x: (-x[0], x[1], x[2]))
        return scored[:max_pairs]

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "version": "1.3.2-predicate-index",
            "indexed_cards": len(self.card_predicates),
            "tag_buckets": len(self.by_tag),
            "connector_buckets": len(self.by_connector),
            "field_buckets": len(self.by_field),
            "setcode_buckets": len(self.by_setcode),
            "quoted_ref_buckets": len(self.by_quoted_ref),
        }


class CooccurrencePriorIndex:
    """Channel 2: deduplicated train-deck co-occurrence & smoothed PMI (weak ranking prior ONLY)."""

    def __init__(self, smoothing: float = 1.0):
        self.smoothing = smoothing
        self.deck_count = 0
        self.card_freq: Counter[int] = Counter()
        self.pair_freq: Counter[tuple[int, int]] = Counter()
        self.allowed_group_ids: set[str] = set()

    def fit_decks(self, decks_with_groups: list[tuple[str, list[int]]]):
        """Fit strictly on deduplicated training decks."""
        seen_sigs = set()
        for group_id, codes in decks_with_groups:
            uniq = tuple(sorted(set(codes)))
            if len(uniq) < 2:
                continue
            sig = canonical_digest(uniq)
            if sig in seen_sigs:
                continue
            seen_sigs.add(sig)
            self.allowed_group_ids.add(group_id)
            self.deck_count += 1
            for c in uniq:
                self.card_freq[c] += 1
            for i in range(len(uniq)):
                ci = uniq[i]
                for j in range(i + 1, len(uniq)):
                    self.pair_freq[(ci, uniq[j])] += 1

    def pair_count(self, a: int, b: int) -> int:
        if a == b:
            return self.card_freq[a]
        key = (min(a, b), max(a, b))
        return self.pair_freq.get(key, 0)

    def smoothed_pmi(self, a: int, b: int) -> float:
        if self.deck_count == 0 or a == b:
            return 0.0
        n = self.deck_count + self.smoothing * 4.0
        pa = (self.card_freq.get(a, 0) + self.smoothing) / n
        pb = (self.card_freq.get(b, 0) + self.smoothing) / n
        pab = (self.pair_count(a, b) + self.smoothing * 0.25) / n
        return round(math.log2(max(pab, 1e-12) / max(pa * pb, 1e-12)), 4)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": "1.3.2-train-cooccurrence-v1",
            "smoothing": self.smoothing,
            "deck_count": self.deck_count,
            "allowed_group_count": len(self.allowed_group_ids),
            "card_freq": {str(k): v for k, v in self.card_freq.items()},
            "pair_freq": {f"{a}:{b}": v for (a, b), v in self.pair_freq.items() if v > 0},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CooccurrencePriorIndex":
        obj = cls(smoothing=float(data.get("smoothing", 1.0)))
        obj.deck_count = int(data.get("deck_count", 0))
        obj.card_freq = Counter({int(k): int(v) for k, v in (data.get("card_freq") or {}).items()})
        pairs = {}
        for k, v in (data.get("pair_freq") or {}).items():
            a, b = k.split(":")
            pairs[(int(a), int(b))] = int(v)
        obj.pair_freq = Counter(pairs)
        return obj


class MechanismEvidenceLibrary:
    """Channel 3: versioned mechanism cache separating witness states from live readiness (Section 5.4)."""

    def __init__(self):
        self.entries: dict[str, dict[str, Any]] = {}
        self.negative_cache: dict[str, dict[str, Any]] = {}
        self.reverse_card_index: dict[int, set[str]] = defaultdict(set)

    @staticmethod
    def make_key(
        *,
        rule_version: str,
        script_hash: str,
        card_db_hash: str,
        scope: str,
        goal: Optional[str],
        state_key: str,
        budget_key: str,
    ) -> str:
        return canonical_digest({
            "rule_version": rule_version,
            "script_hash": script_hash,
            "card_db_hash": card_db_hash,
            "scope": scope,
            "goal": goal,
            "state_key": state_key,
            "budget_key": budget_key,
        })

    def put_witness(self, key: str, card_ids: list[int], record: dict[str, Any]):
        self.entries[key] = dict(record)
        for cid in card_ids:
            self.reverse_card_index[cid].add(key)

    def put_negative_or_not_found(self, key: str, card_ids: list[int], record: dict[str, Any]):
        self.negative_cache[key] = dict(record)
        for cid in card_ids:
            self.reverse_card_index[cid].add(key)

    def invalidate_cards(self, changed_cards: set[int]) -> dict[str, int]:
        invalidated_entries = 0
        invalidated_negatives = 0
        for cid in changed_cards:
            keys = list(self.reverse_card_index.pop(cid, ()))
            for k in keys:
                if k in self.entries:
                    del self.entries[k]
                    invalidated_entries += 1
                if k in self.negative_cache:
                    del self.negative_cache[k]
                    invalidated_negatives += 1
        return {
            "invalidated_witnesses": invalidated_entries,
            "invalidated_negative_caches": invalidated_negatives,
        }
