"""Generalized Lua extraction, cost, recipient, and summon-release mechanisms (v11)."""
import unittest

from ygo_kito import construction_static_rules as rules
from ygo_kito.build_contracts import digest
from ygo_kito.effect_lua import _functions, _parse


class _AstLuaHarness:
    """Minimal in-memory Lua stub for static_rule_specs mechanism tests."""

    def __init__(self, script, constants=None):
        self._constants = dict(rules._DEFAULT_CONSTANTS)
        if constants:
            self._constants.update(constants)
        root = _parse(script.encode("utf-8"))
        self._funcs = _functions(root)
        self._root = root
        self.scripts = {"c1.lua": (script.encode("utf-8"),)}

    def registered_callback(self, cb):
        if not cb:
            return None, {}
        name = cb["definition"] if isinstance(cb, dict) else cb
        return self._funcs.get(name), self._funcs

    def uses_ritual_procedure(self, rule):
        return False


def _rule(*, type_=0x10, event=0x3ea, category=0, range_=0x02, callbacks=None, scope="card"):
    return {
        "scope": scope,
        "type": type_,
        "event": event,
        "category": category,
        "range": range_,
        "labels": [],
        "description": 0,
        "count_code": 0,
        "count_maximum": 0,
        "count_persistent": False,
        "callbacks": dict(callbacks or {}),
    }


def _extract(script, *, type_=0x10, event=0x3ea, category=0, range_=0x02, cbs=None):
    lua = _AstLuaHarness(script)
    rule = _rule(type_=type_, event=event, category=category, range_=range_,
                 callbacks={k: {"file": "c1.lua", "lines": [1], "definition": v} for k, v in (cbs or {}).items()})
    trigger = {"event": "free_chain", "zone": "hand" if range_ == 0x02 else "field", "event_code": event}
    cost_rows, _ = rules._analyze_cost(lua, rule, 1, lua._constants, lua._funcs)
    op_node, _ = lua.registered_callback(rule["callbacks"].get("operation"))
    tgt_node, _ = lua.registered_callback(rule["callbacks"].get("target"))
    ext = rules._extract_general_operations(lua, rule, 1, lua._constants, trigger, cost_rows)
    rules._append_derived_operations(op_node, ext, constants=lua._constants, rule=rule, tgt_node=tgt_node)
    return lua, rule, cost_rows, ext


class StaticRuleMechanismsTests(unittest.TestCase):
    def test_cost_select_matching_card_indices_bitmask_dual_dedup_and_zone_norm(self):
        # Positive: Herald-style self send (REASON_COST+REASON_DISCARD) + 1 other hand monster via SelectMatchingCard
        script = """
function s.cost(e,tp,eg,ep,ev,re,r,rp,chk)
    local c=e:GetHandler()
    if chk==0 then return c:IsAbleToGraveAsCost()
        and Duel.IsExistingMatchingCard(s.cfilter,tp,LOCATION_HAND,0,1,c) end
    Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_TOGRAVE)
    local g=Duel.SelectMatchingCard(tp,s.cfilter,tp,LOCATION_HAND,0,1,1,c)
    g:AddCard(c)
    Duel.SendtoGrave(g,REASON_COST+REASON_DISCARD)
end
function s.cfilter(c) return c:IsType(TYPE_MONSTER) end
function s.op(e,tp,eg,ep,ev,re,r,rp) Duel.NegateActivation(ev) end
"""
        _, _, costs, _ = _extract(script, type_=0x100, range_=0x08, category=0x10000000,
                                  cbs={"cost": "s.cost", "operation": "s.op"})
        # Must preserve BOTH the self cost and the SelectMatchingCard hand cost (spell_trap -> field normalized)
        self.assertGreaterEqual(len(costs), 2)
        other = next(c for c in costs if c.get("subject") != "this_card")
        self.assertEqual(other["from_zones"], ["hand"])
        self.assertEqual(other["selector_query"], {"type": 1})
        self.assertEqual(other["kind"], "send_grave")

        # SelectMatchingCard -> Remove maps to banish + normalized zone on Spell/Trap self cost
        script_remove = """
function s.cost(e,tp,eg,ep,ev,re,r,rp,chk)
    local c=e:GetHandler()
    if chk==0 then return c:IsAbleToRemoveAsCost()
        and Duel.IsExistingMatchingCard(aux.TRUE,tp,LOCATION_SZONE,0,1,c) end
    local g=Duel.SelectMatchingCard(tp,aux.TRUE,tp,LOCATION_SZONE,0,1,1,c)
    Duel.Remove(c,POS_FACEUP,REASON_COST)
    Duel.Remove(g,POS_FACEUP,REASON_COST)
end
function s.op(e,tp,eg,ep,ev,re,r,rp) Duel.Draw(tp,1,REASON_EFFECT) end
"""
        _, _, costs_rm, _ = _extract(script_remove, range_=0x08, cbs={"cost": "s.cost", "operation": "s.op"})
        self.assertTrue(any(c.get("kind") == "banish" and c.get("from_zones") == ["field"] and c.get("subject") == "this_card"
                            for c in costs_rm))
        self.assertTrue(any(c.get("kind") == "banish" and c.get("from_zones") == ["field"] and c.get("subject") is None
                            for c in costs_rm))

    def test_cost_discard_deck_release_hand_and_dynamic_lp(self):
        script = """
function s.cost(e,tp,eg,ep,ev,re,r,rp,chk)
    if chk==0 then return Duel.IsPlayerCanDiscardDeckAsCost(tp,2) end
    Duel.DiscardDeck(tp,2,REASON_COST)
    Duel.SelectReleaseGroupCost(tp,Card.IsType,1,1,true,nil,nil,TYPE_MONSTER)
    Duel.PayLPCost(tp,lv*100)
end
function s.op(e,tp,eg,ep,ev,re,r,rp) Duel.Draw(tp,1,REASON_EFFECT) end
"""
        _, _, costs, _ = _extract(script, cbs={"cost": "s.cost", "operation": "s.op"})
        self.assertTrue(any(c.get("kind") == "send_grave" and c.get("from_zones") == ["deck"] and c.get("quantity") == 2 for c in costs))
        self.assertTrue(any(c.get("kind") == "release" and c.get("from_zones") == ["field", "hand"] for c in costs))
        self.assertTrue(any(c.get("resource") == "lp" and c.get("dynamic") is True for c in costs))

    def test_disable_vs_slumber_and_sulliek_companion_grave(self):
        # Freezing Curses style: CATEGORY_DISABLE + NegateRelatedChain + decktop Remove (single banish + negate)
        curses = """
function s.tgt(e,tp,eg,ep,ev,re,r,rp,chk)
    Duel.SelectTarget(tp,aux.NegateEffectMonsterFilter,tp,0,LOCATION_MZONE,1,1,nil)
end
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local tc=Duel.GetFirstTarget()
    Duel.NegateRelatedChain(tc,RESET_TURN_SET)
    local e1=Effect.CreateEffect(e:GetHandler())
    e1:SetCode(EFFECT_DISABLE)
    Duel.RegisterEffect(e1,tp)
    Duel.Remove(Duel.GetDecktopGroup(1-tp,3),POS_FACEUP,REASON_EFFECT)
end
"""
        _, _, _, ext_curses = _extract(curses, category=0x4000 | 0x4, cbs={"target": "s.tgt", "operation": "s.op"})
        kinds = [op["kind"] for op in ext_curses["operations"]]
        self.assertEqual(kinds, ["negate_effect", "banish"])
        self.assertTrue(ext_curses["operations"][1]["random"])
        self.assertEqual(ext_curses["operations"][1]["quantity"], 3)
        self.assertEqual(ext_curses["operations"][1]["from_zones"], ["deck"])

        # Slumber counterexample: CATEGORY_DISABLE set in metadata, NO EFFECT_DISABLE / NegateRelatedChain
        slumber = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local e1=Effect.CreateEffect(e:GetHandler())
    e1:SetCode(EFFECT_INDESTRUCTABLE_COUNT)
    local e2=Effect.CreateEffect(e:GetHandler())
    e2:SetCode(EFFECT_CANNOT_ATTACK)
    local g=Duel.GetDecktopGroup(1-tp,3)
    Duel.Remove(g,POS_FACEUP,REASON_EFFECT)
end
"""
        _, _, _, ext_slumber = _extract(slumber, category=0x4000 | 0x4, cbs={"operation": "s.op"})
        self.assertEqual(len(ext_slumber["operations"]), 1)
        self.assertEqual(ext_slumber["operations"][0]["kind"], "banish")
        self.assertTrue(ext_slumber["operations"][0]["random"])

        # Sulliek pattern: CATEGORY_DISABLE + CATEGORY_TOGRAVE emits negate_effect + own send_grave
        sulliek = """
function s.tgt(e,tp,eg,ep,ev,re,r,rp,chk)
    Duel.SelectTarget(tp,aux.NegateEffectMonsterFilter,tp,0,LOCATION_MZONE,1,1,nil)
end
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local tc=Duel.GetFirstTarget()
    Duel.NegateRelatedChain(tc,RESET_TURN_SET)
    local e1=Effect.CreateEffect(e:GetHandler())
    e1:SetCode(EFFECT_DISABLE)
    local g=Duel.SelectMatchingCard(tp,Card.IsType,tp,LOCATION_MZONE,0,1,1,nil,TYPE_MONSTER)
    Duel.SendtoGrave(g,REASON_EFFECT)
end
"""
        _, _, _, ext_sulliek = _extract(sulliek, category=0x4000 | 0x20, cbs={"target": "s.tgt", "operation": "s.op"})
        self.assertEqual([op["kind"] for op in ext_sulliek["operations"]], ["negate_effect", "send_grave"])
        self.assertEqual(ext_sulliek["operations"][1]["owner"], "self")

    def test_decktop_duality_vs_chaos_ruler_and_redoer_and_kelbek(self):
        # Pot of Duality: ConfirmDecktop + SendtoHand + SendtoGrave(REASON_RULE) -> pure search
        duality = """
function s.filter(c) return c:IsAbleToHand() end
function s.op(e,tp,eg,ep,ev,re,r,rp)
    Duel.ConfirmDecktop(tp,3)
    local g=Duel.GetDecktopGroup(tp,3)
    local sg=g:FilterSelect(tp,s.filter,1,1,nil)
    Duel.SendtoHand(sg,nil,REASON_EFFECT)
    Duel.SendtoGrave(sg,REASON_RULE)
end
"""
        _, _, _, ext_dual = _extract(duality, category=0x20000 | 0x8, cbs={"operation": "s.op"})
        self.assertEqual([op["kind"] for op in ext_dual["operations"]], ["search"])

        # Chaos Ruler: ConfirmDecktop + SendtoHand + SendtoGrave(REASON_EFFECT) -> search + blind mill
        ruler = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    Duel.ConfirmDecktop(tp,5)
    local g=Duel.GetDecktopGroup(tp,5)
    local sg=g:Select(tp,1,1,nil)
    Duel.SendtoHand(sg,nil,REASON_EFFECT)
    Duel.SendtoGrave(g,REASON_EFFECT)
end
"""
        _, _, _, ext_ruler = _extract(ruler, category=0x20000 | 0x8 | 0x40, cbs={"operation": "s.op"})
        self.assertEqual([op["kind"] for op in ext_ruler["operations"]], ["search", "send_grave"])
        self.assertEqual(ext_ruler["operations"][1]["quantity"], 5)
        self.assertTrue(ext_ruler["operations"][1]["random"])

        # Redoer: GetDecktopGroup + Overlay -> attach_xyz_material
        redoer = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local g=Duel.GetDecktopGroup(1-tp,1)
    Duel.Overlay(e:GetHandler(),g)
end
"""
        _, _, _, ext_redoer = _extract(redoer, range_=0x04, cbs={"operation": "s.op"})
        self.assertEqual(ext_redoer["operations"][0]["kind"], "attach_xyz_material")

        # Kelbek/Agido: dual DiscardDeck(tp) + DiscardDeck(1-tp)
        kelbek = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    Duel.DiscardDeck(tp,5,REASON_EFFECT)
    Duel.DiscardDeck(1-tp,5,REASON_EFFECT)
end
"""
        _, _, _, ext_kelbek = _extract(kelbek, category=0x40, cbs={"operation": "s.op"})
        self.assertEqual([(op["kind"], op["owner"], op["quantity"]) for op in ext_kelbek["operations"]],
                         [("send_grave", "self", 5), ("send_grave", "opponent", 5)])

    def test_draw_player_draw_until_self_ss_and_self_sendtodeck(self):
        # Opponent draw via SetTargetPlayer(1-tp)
        opp_draw = """
function s.tgt(e,tp,eg,ep,ev,re,r,rp,chk)
    Duel.SetTargetPlayer(1-tp)
    Duel.SetTargetParam(1)
end
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local p,d=Duel.GetChainInfo(0,CHAININFO_TARGET_PLAYER,CHAININFO_TARGET_PARAM)
    Duel.Draw(p,d,REASON_EFFECT)
end
"""
        _, _, _, ext_opp = _extract(opp_draw, category=0x10000, cbs={"target": "s.tgt", "operation": "s.op"})
        self.assertEqual(ext_opp["operations"][0]["kind"], "draw")
        self.assertEqual(ext_opp["operations"][0]["owner"], "opponent")

        # Card of Demise style N - GetFieldGroupCount
        demise = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local ct=Duel.GetFieldGroupCount(tp,LOCATION_HAND,0)
    Duel.Draw(tp,3-ct,REASON_EFFECT)
end
"""
        _, _, _, ext_demise = _extract(demise, category=0x10000, cbs={"operation": "s.op"})
        self.assertEqual(ext_demise["operations"][0]["quantity"], 3)
        self.assertEqual(ext_demise["operations"][0]["quantity_binding"], "draw_until")

        # Counter-negate with CATEGORY_NEGATE should NOT emit companion draw as self draw
        bribe = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    Duel.NegateActivation(ev)
    Duel.Draw(1-tp,1,REASON_EFFECT)
end
"""
        _, _, _, ext_bribe = _extract(bribe, type_=0x10, category=0x10000000 | 0x10000, cbs={"operation": "s.op"})
        self.assertEqual([op["kind"] for op in ext_bribe["operations"]], ["negate_activation"])

        # Mudora self-SS alongside own_sel MoveToField must stay subject="this_card"
        mudora = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local c=e:GetHandler()
    if Duel.SpecialSummon(c,0,tp,tp,false,false,POS_FACEUP)>0 then
        local g=Duel.SelectMatchingCard(tp,aux.TRUE,tp,LOCATION_DECK,0,1,1,nil)
        Duel.MoveToField(g:GetFirst(),tp,tp,LOCATION_SZONE,POS_FACEUP,true)
    end
end
"""
        _, _, _, ext_mudora = _extract(mudora, category=0x200, cbs={"operation": "s.op"})
        self.assertEqual(ext_mudora["operations"][0]["kind"], "special_summon")
        self.assertEqual(ext_mudora["operations"][0].get("subject"), "this_card")

        # Hugin self-return SendtoDeck must be owner="self", subject="this_card"
        hugin = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    Duel.SendtoDeck(e:GetHandler(),nil,SEQ_DECKSHUFFLE,REASON_EFFECT)
end
"""
        _, _, _, ext_hugin = _extract(hugin, range_=0x04, category=0x80000000, cbs={"operation": "s.op"})
        self.assertEqual(ext_hugin["operations"][0]["kind"], "return_deck")
        self.assertEqual(ext_hugin["operations"][0]["owner"], "self")
        self.assertEqual(ext_hugin["operations"][0]["subject"], "this_card")

    def test_destroy_recipient_chains_battle_and_field_group(self):
        multi_target = """
function s.tgt(e,tp,eg,ep,ev,re,r,rp,chk)
    Duel.SelectTarget(tp,aux.TRUE,tp,LOCATION_ONFIELD,0,1,1,nil)
    Duel.SelectTarget(tp,aux.TRUE,tp,0,LOCATION_ONFIELD,1,1,nil)
end
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local g=Duel.GetChainInfo(0,CHAININFO_TARGET_CARDS):Filter(Card.IsRelateToEffect,nil,e)
    Duel.Destroy(g,REASON_EFFECT)
end
"""
        _, _, _, ext_multi = _extract(multi_target, category=0x1, cbs={"target": "s.tgt", "operation": "s.op"})
        self.assertEqual(ext_multi["operations"][0]["kind"], "destroy")
        self.assertEqual(ext_multi["operations"][0]["owner"], "both")

        battle = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local tc=Duel.GetAttackTarget()
    Duel.Destroy(tc,REASON_EFFECT)
end
"""
        _, _, _, ext_battle = _extract(battle, category=0x1, cbs={"operation": "s.op"})
        self.assertEqual(ext_battle["operations"][0]["owner"], "opponent")
        self.assertEqual(ext_battle["operations"][0]["subject"], "battle_target")

        fg = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local g=Duel.GetFieldGroup(tp,0,LOCATION_MZONE)
    Duel.Destroy(g,REASON_EFFECT)
end
"""
        _, _, _, ext_fg = _extract(fg, category=0x1, cbs={"operation": "s.op"})
        self.assertEqual(ext_fg["operations"][0]["owner"], "opponent")
        self.assertTrue(ext_fg["operations"][0]["whole_group"])

    def test_summon_release_record_opponent_vs_self_counterexample(self):
        assets = type("A", (), {"receipt": {"resources": {"cards": digest("test")}}})()
        sphere = """
function s.op(e,tp,eg,ep,ev,re,r,rp,c,minc)
    local g=Duel.SelectTribute(1-tp,c,3,3)
    Duel.Release(g,REASON_SUMMON+REASON_MATERIAL)
end
"""
        lua_sp = _AstLuaHarness(sphere)
        rec_sp = rules._summon_release_record(
            lua_sp, _rule(type_=0x1, event=0x21, callbacks={"operation": {"file": "c1.lua", "lines": [1], "definition": "s.op"}}),
            11927, 0, assets,
        )
        self.assertIsNotNone(rec_sp)
        self.assertEqual(rec_sp["operations"][0]["kind"], "release")
        self.assertEqual(rec_sp["operations"][0]["owner"], "opponent")
        self.assertEqual(rec_sp["operations"][0]["quantity"], 3)

        kaiju = """
function s.cond(e,c)
    return Duel.IsExistingMatchingCard(Card.IsReleasable,tp,0,LOCATION_MZONE,1,nil)
end
function s.tgt(e,tp,eg,ep,ev,re,r,rp,chk,c)
    local g=Duel.SelectMatchingCard(tp,Card.IsReleasable,tp,0,LOCATION_MZONE,1,1,nil)
    g:KeepAlive()
    e:SetLabelObject(g)
end
function s.op(e,tp,eg,ep,ev,re,r,rp,c)
    local g=e:GetLabelObject()
    Duel.Release(g,REASON_SPSUMMON)
end
"""
        lua_kj = _AstLuaHarness(kaiju)
        rec_kj = rules._summon_release_record(
            lua_kj,
            _rule(type_=0x1, event=0x22, callbacks={
                "condition": {"file": "c1.lua", "lines": [1], "definition": "s.cond"},
                "target": {"file": "c1.lua", "lines": [4], "definition": "s.tgt"},
                "operation": {"file": "c1.lua", "lines": [9], "definition": "s.op"},
            }),
            55063751, 0, assets,
        )
        self.assertIsNotNone(rec_kj)
        self.assertEqual(rec_kj["operations"][0]["quantity"], 1)
        self.assertEqual(rec_kj["operations"][0]["owner"], "opponent")

        # Counterexample: self-only Tribute Summon procedure returns None
        self_trib = """
function s.op(e,tp,eg,ep,ev,re,r,rp,c,minc)
    local g=Duel.SelectTribute(tp,c,1,1)
    Duel.Release(g,REASON_SUMMON+REASON_MATERIAL)
end
"""
        lua_self = _AstLuaHarness(self_trib)
        self.assertIsNone(rules._summon_release_record(
            lua_self, _rule(type_=0x1, event=0x20, callbacks={"operation": {"file": "c1.lua", "lines": [1], "definition": "s.op"}}),
            1234, 0, assets,
        ))

    def test_compound_and_subtype_type_masks_and_query_merging(self):
        from ygo_kito.construction_inventory import matches, query_supported
        from ygo_kito.effect_lua import _selection_query, _type_mask_query

        # Roland pattern: c:IsType(TYPE_EQUIP) and c:IsType(TYPE_SPELL) -> Equip Spell ONLY
        roland = """
function s.tgfilter(c)
    return c:IsType(TYPE_EQUIP) and c:IsType(TYPE_SPELL) and c:IsAbleToGrave()
end
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local g=Duel.SelectMatchingCard(tp,s.tgfilter,tp,LOCATION_DECK,0,1,1,nil)
    Duel.SendtoGrave(g,REASON_EFFECT)
end
"""
        _, _, _, ext = _extract(roland, category=0x20, cbs={"operation": "s.op"})
        q = ext["operations"][0]["selector_query"]
        self.assertEqual(q, {"type_all": 0x40000, "type": 2})
        self.assertTrue(query_supported(q))
        self.assertTrue(matches({"id": 10, "type": 0x40002, "name": "EquipSpell", "desc": ""}, q))
        self.assertFalse(matches({"id": 11, "type": 0x2, "name": "NormalSpell", "desc": ""}, q))
        self.assertFalse(matches({"id": 12, "type": 0x10002, "name": "QuickPlay", "desc": ""}, q))
        self.assertFalse(matches({"id": 13, "type": 0x21, "name": "EffectMonster", "desc": ""}, q))

        # Single-bit subtypes always emit type_all, never type
        for mask in (0x10, 0x20, 0x40, 0x1000, 0x2000, 0x40000, 0x800000, 0x1000000, 0x4000000):
            self.assertEqual(_type_mask_query(mask), {"type_all": mask})

        # Multi-bit non-base disjunction: Fusion + Synchro + Xyz -> any of single-bit type_all
        extra_disj = """
function s.f(c)
    return c:IsSetCard(0x181,0x182) and c:IsType(TYPE_FUSION+TYPE_SYNCHRO+TYPE_XYZ)
end
"""
        lua_ex = _AstLuaHarness(extra_disj)
        q_ex, _ = rules._extract_filter_query(lua_ex._funcs["s.f"], lua_ex._funcs, lua_ex._constants, 100)
        self.assertTrue(query_supported(q_ex))
        self.assertTrue(matches({"id": 20, "type": 0x41, "setcode": 0x181, "name": "Fus", "desc": ""}, q_ex))
        self.assertTrue(matches({"id": 21, "type": 0x2001, "setcode": 0x182, "name": "Syn", "desc": ""}, q_ex))
        self.assertTrue(matches({"id": 22, "type": 0x800001, "setcode": 0x181, "name": "Xyz", "desc": ""}, q_ex))
        self.assertFalse(matches({"id": 23, "type": 0x21, "setcode": 0x181, "name": "MainEff", "desc": ""}, q_ex))
        self.assertFalse(matches({"id": 24, "type": 0x41, "setcode": 0x999, "name": "WrongSet", "desc": ""}, q_ex))

        # Conjunction of race/attribute masks intersects (NEVER bitwise-ORs!)
        merged_attr = rules._merge_queries({"attribute_any": 0x30}, {"attribute_any": 0x20})
        self.assertEqual(merged_attr, {"attribute_any": 0x20})
        disjoint_attr = rules._merge_queries({"attribute_any": 0x10}, {"attribute_any": 0x20})
        self.assertTrue(query_supported(disjoint_attr))
        self.assertFalse(matches({"id": 30, "type": 1, "attribute": 0x10, "name": "Light", "desc": ""}, disjoint_attr))
        self.assertFalse(matches({"id": 31, "type": 1, "attribute": 0x20, "name": "Dark", "desc": ""}, disjoint_attr))

        # Defense-in-depth in matches(): compound type outside base {1..7} requires ALL bits;
        # all base-type disjunctions {1,2,3,4,5,6,7} (incl. 3=Monster|Spell, 5=Monster|Trap) match via & != 0.
        self.assertFalse(matches({"id": 40, "type": 0x2, "name": "NormalSpell", "desc": ""}, {"type": 0x40002}))
        self.assertTrue(matches({"id": 41, "type": 0x40002, "name": "EquipSpell", "desc": ""}, {"type": 0x40002}))
        self.assertTrue(matches({"id": 42, "type": 0x4, "name": "Trap", "desc": ""}, {"type": 6}))
        self.assertEqual(_type_mask_query(3), {"type": 3})
        self.assertEqual(_type_mask_query(5), {"type": 5})
        self.assertTrue(matches({"id": 43, "type": 0x21, "name": "EffMonster", "desc": ""}, {"type": 3}))
        self.assertTrue(matches({"id": 44, "type": 0x2, "name": "Spell", "desc": ""}, {"type": 3}))
        self.assertFalse(matches({"id": 45, "type": 0x4, "name": "Trap", "desc": ""}, {"type": 3}))
        self.assertTrue(matches({"id": 46, "type": 0x21, "name": "EffMonster", "desc": ""}, {"type": 5}))
        self.assertTrue(matches({"id": 47, "type": 0x4, "name": "Trap", "desc": ""}, {"type": 5}))
        self.assertFalse(matches({"id": 48, "type": 0x2, "name": "Spell", "desc": ""}, {"type": 5}))

        # _selection_query directly handles subtypes and type_all conjunction
        root = _parse(b"function s.f(c) return c:IsType(TYPE_EFFECT) and c:IsType(TYPE_SYNCHRO) end")
        fn = _functions(root)["s.f"]
        expr = rules._return_expression(rules._body(fn)[1])
        self.assertEqual(_selection_query(expr, "c", rules._DEFAULT_CONSTANTS), {"type_all": 0x2020})

    def test_early_return_filter_guards_and_self_code_exclusion(self):
        from ygo_kito.construction_inventory import matches, query_supported

        # Bug 1c positive: `if not X then return false end` + final return requires BOTH X and final expr
        guard_script = """
local s,id=GetID()
function s.filter(c)
    if not c:IsType(TYPE_MONSTER) then return false end
    if c:IsCode(id) or c:IsType(TYPE_FUSION+TYPE_SYNCHRO) then return false end
    return c:IsSetCard(0x181) and c:IsAbleToHand()
end
"""
        lua = _AstLuaHarness(guard_script)
        q, meta = rules._extract_filter_query(lua._funcs["s.filter"], lua._funcs, lua._constants, 777001)
        self.assertTrue(query_supported(q))
        self.assertTrue(meta.get("exclude_this_card"))
        # Matches another Main Deck 0x181 monster
        self.assertTrue(matches({"id": 777002, "type": 0x21, "setcode": 0x181, "name": "Other", "desc": ""}, q))
        # Rejects self (id == 777001)
        self.assertFalse(matches({"id": 777001, "type": 0x21, "setcode": 0x181, "name": "Self", "desc": ""}, q))
        # Rejects Spell (not monster)
        self.assertFalse(matches({"id": 777003, "type": 0x2, "setcode": 0x181, "name": "Spell", "desc": ""}, q))
        # Rejects Fusion and Synchro (multi-bit negated IsType)
        self.assertFalse(matches({"id": 777004, "type": 0x41, "setcode": 0x181, "name": "Fus", "desc": ""}, q))
        self.assertFalse(matches({"id": 777005, "type": 0x2001, "setcode": 0x181, "name": "Syn", "desc": ""}, q))

        # Negative counterexample: filter WITHOUT `not c:IsCode` genuinely matches self copy
        self_allow = """
function s.cfilter(c)
    return c:IsType(TYPE_MONSTER) and c:IsRace(RACE_ALL) and c:IsAbleToHand()
end
"""
        lua2 = _AstLuaHarness(self_allow)
        q2, meta2 = rules._extract_filter_query(lua2._funcs["s.cfilter"], lua2._funcs, lua2._constants, 44335251)
        self.assertFalse(meta2.get("exclude_this_card"))
        self.assertTrue(matches({"id": 44335251, "type": 0x21, "race": 0x10000, "name": "Ovi", "desc": ""}, q2))

    def test_false_positive_hard_interruptions_vs_genuine_floodgates(self):
        # 1. Ancient Gear Engineer e1 (chained self-targeting trap protection), e3 (continuous self-protect), e4 (battle-only lock)
        engineer = """
function s.distg(e,c)
    if not c:IsType(TYPE_TRAP) or c:GetCardTargetCount()==0 then return false end
    return c:GetCardTarget():IsContains(e:GetHandler())
end
function s.disop(e,tp,eg,ep,ev,re,r,rp)
    local rc=re:GetHandler()
    if not rc:IsType(TYPE_TRAP) then return end
    if not re:IsHasProperty(EFFECT_FLAG_CARD_TARGET) then return end
    local g=Duel.GetChainInfo(ev,CHAININFO_TARGET_CARDS)
    if g and g:IsContains(e:GetHandler()) then
        Duel.NegateEffect(ev,true)
    end
end
function s.actcon(e)
    return Duel.GetAttacker()==e:GetHandler()
end
function s.aclimit(e,re,tp)
    return re:IsHasType(EFFECT_TYPE_ACTIVATE)
end
"""
        lua_eng = _AstLuaHarness(engineer)
        c = lua_eng._constants
        # e1: EFFECT_TYPE_FIELD EFFECT_DISABLE with self-protection target -> continuous_utility
        r_e1 = _rule(type_=c["EFFECT_TYPE_FIELD"], event=c["EFFECT_DISABLE"], range_=c["LOCATION_MZONE"],
                     callbacks={"target": {"file": "c1.lua", "lines": [1], "definition": "s.distg"}})
        cls_e1 = rules._classify_non_scoring(lua_eng, r_e1, 1953925, c)
        self.assertIsInstance(cls_e1, dict)
        self.assertEqual(cls_e1["status"], "continuous_utility")

        # e3: EVENT_CHAIN_SOLVING continuous self-protection negate -> continuous_utility (NOT floodgate:negate_effect)
        r_e3 = _rule(type_=c["EFFECT_TYPE_FIELD"] | c["EFFECT_TYPE_CONTINUOUS"], event=c["EVENT_CHAIN_SOLVING"],
                     range_=c["LOCATION_MZONE"],
                     callbacks={"operation": {"file": "c1.lua", "lines": [1], "definition": "s.disop"}})
        cls_e3 = rules._classify_non_scoring(lua_eng, r_e3, 1953925, c)
        self.assertIsInstance(cls_e3, dict)
        self.assertEqual(cls_e3["status"], "continuous_utility")

        # e4: EFFECT_TYPE_FIELD EFFECT_CANNOT_ACTIVATE battle-only -> continuous_utility
        r_e4 = _rule(type_=c["EFFECT_TYPE_FIELD"], event=c["EFFECT_CANNOT_ACTIVATE"], range_=c["LOCATION_MZONE"],
                     callbacks={"condition": {"file": "c1.lua", "lines": [1], "definition": "s.actcon"},
                                "value": {"file": "c1.lua", "lines": [1], "definition": "s.aclimit"}})
        cls_e4 = rules._classify_non_scoring(lua_eng, r_e4, 1953925, c)
        self.assertIsInstance(cls_e4, dict)
        self.assertEqual(cls_e4["status"], "continuous_utility")

        # 2. Sky Pupil e2: battle-target-only EFFECT_DISABLE -> continuous_utility
        sky_pupil = """
function s.distg(e,c)
    return c==e:GetHandler():GetBattleTarget()
end
"""
        lua_sp = _AstLuaHarness(sky_pupil)
        r_sp = _rule(type_=c["EFFECT_TYPE_FIELD"], event=c["EFFECT_DISABLE"], range_=c["LOCATION_MZONE"],
                     callbacks={"target": {"file": "c1.lua", "lines": [1], "definition": "s.distg"}})
        cls_sp = rules._classify_non_scoring(lua_sp, r_sp, 122520, c)
        self.assertIsInstance(cls_sp, dict)
        self.assertEqual(cls_sp["status"], "continuous_utility")

        # 3. EFFECT_SET_ATTACK_FINAL and EFFECT_DISABLE_FIELD MUST NOT map to negate_effect
        atk_only = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local e1=Effect.CreateEffect(e:GetHandler())
    e1:SetCode(EFFECT_SET_ATTACK_FINAL)
    e1:SetValue(0)
end
"""
        _, _, _, ext_atk = _extract(atk_only, type_=c["EFFECT_TYPE_IGNITION"], event=0, category=0, cbs={"operation": "s.op"})
        self.assertEqual(ext_atk, {"utility_only": True, "status": "continuous_utility"})

        zone_lock = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local e1=Effect.CreateEffect(e:GetHandler())
    e1:SetCode(EFFECT_DISABLE_FIELD)
    Duel.RegisterEffect(e1,tp)
end
"""
        _, _, _, ext_zl = _extract(zone_lock, type_=c["EFFECT_TYPE_IGNITION"], event=0, category=0, cbs={"operation": "s.op"})
        self.assertEqual(ext_zl, {"utility_only": True, "status": "continuous_utility"})

        # 4. Positive counterexamples: genuine floodgates & non-self continuous negates STILL classify as hard interruptions
        genuine = """
function s.distg(e,c)
    return c:IsType(TYPE_EFFECT)
end
function s.disop(e,tp,eg,ep,ev,re,r,rp)
    if rp==1-tp and re:IsActiveType(TYPE_SPELL) then
        Duel.NegateEffect(ev)
    end
end
"""
        lua_gen = _AstLuaHarness(genuine)
        r_gen_field = _rule(type_=c["EFFECT_TYPE_FIELD"], event=c["EFFECT_DISABLE"], range_=c["LOCATION_SZONE"],
                            callbacks={"target": {"file": "c1.lua", "lines": [1], "definition": "s.distg"}})
        self.assertEqual(rules._classify_non_scoring(lua_gen, r_gen_field, 9001, c), "floodgate:negate_effect")
        r_gen_cont = _rule(type_=c["EFFECT_TYPE_FIELD"] | c["EFFECT_TYPE_CONTINUOUS"], event=c["EVENT_CHAIN_SOLVING"],
                           range_=c["LOCATION_SZONE"],
                           callbacks={"operation": {"file": "c1.lua", "lines": [1], "definition": "s.disop"}})
        self.assertEqual(rules._classify_non_scoring(lua_gen, r_gen_cont, 9002, c), "floodgate:negate_effect")

        # 5. GY banish + Deck search + ConfirmCards(1-tp) must NOT fabricate an opponent deck-banish op
        gy_banish_search = """
function s.filter(c) return c:IsSetCard(0x26) and c:IsAbleToHand() end
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local tc=Duel.GetFirstTarget()
    if tc:IsRelateToEffect(e) and Duel.Remove(tc,POS_FACEUP,REASON_EFFECT)~=0 then
        local g=Duel.SelectMatchingCard(tp,s.filter,tp,LOCATION_DECK,0,1,1,nil)
        if g:GetCount()>0 then
            Duel.SendtoHand(g,nil,REASON_EFFECT)
            Duel.ConfirmCards(1-tp,g)
        end
    end
end
"""
        _, _, _, ext_gbs = _extract(gy_banish_search, type_=c["EFFECT_TYPE_IGNITION"], event=0,
                                    category=c["CATEGORY_REMOVE"] | c["CATEGORY_TOHAND"] | c["CATEGORY_SEARCH"],
                                    cbs={"operation": "s.op"})
        self.assertEqual([op["kind"] for op in ext_gbs["operations"]], ["search"])
        self.assertFalse(any(op.get("owner") == "opponent" for op in ext_gbs["operations"]))

    def test_summonable_card_extra_summon_reqs_own_target_and_announce_decktop(self):
        from ygo_kito.construction_inventory import matches, query_supported

        # Gap 2A: `not c:IsSummonableCard()` (Chaos Space style) matches TYPE_SPSUMMON / Ritual / Extra,
        # NEVER Normal-Summonable Main Deck monsters (like Tearlaments Scheiren 0x21).
        chaos_space = """
function s.thfilter(c)
    return c:IsAttribute(ATTRIBUTE_LIGHT+ATTRIBUTE_DARK) and c:IsLevelAbove(4) and c:IsLevelBelow(8)
        and not c:IsSummonableCard() and c:IsAbleToHand()
end
function s.posfilter(c)
    return c:IsSummonableCard() and c:IsTuner()
end
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local g=Duel.SelectMatchingCard(tp,s.thfilter,tp,LOCATION_DECK,0,1,1,nil)
    Duel.SendtoHand(g,nil,REASON_EFFECT)
end
"""
        lua_cs = _AstLuaHarness(chaos_space, constants={"ATTRIBUTE_LIGHT": 0x10, "ATTRIBUTE_DARK": 0x20})
        q_neg, _ = rules._extract_filter_query(lua_cs._funcs["s.thfilter"], lua_cs._funcs, lua_cs._constants, 99266988)
        self.assertTrue(query_supported(q_neg))
        # Levianeer (TYPE_SPSUMMON | TYPE_EFFECT | TYPE_MONSTER = 0x2000021, Lv8 DARK) matches
        self.assertTrue(matches({"id": 55878038, "type": 0x2000021, "attribute": 0x20, "level": 8, "name": "Levianeer", "desc": ""}, q_neg))
        # Normal-Summonable Lv4 DARK Effect monster (0x21) MUST NOT match
        self.assertFalse(matches({"id": 572850, "type": 0x21, "attribute": 0x20, "level": 4, "name": "Scheiren", "desc": ""}, q_neg))
        # Positive IsSummonableCard() + IsTuner() matches Main Deck Tuner (0x1021), rejects Synchro Tuner (0x3021) & SPSUMMON Tuner (0x2001021)
        q_pos, _ = rules._extract_filter_query(lua_cs._funcs["s.posfilter"], lua_cs._funcs, lua_cs._constants, 99266988)
        self.assertTrue(query_supported(q_pos))
        self.assertTrue(matches({"id": 100, "type": 0x1021, "name": "MainTuner", "desc": ""}, q_pos))
        self.assertFalse(matches({"id": 101, "type": 0x3021, "name": "SynchroTuner", "desc": ""}, q_pos))
        self.assertFalse(matches({"id": 102, "type": 0x2001021, "name": "SpTuner", "desc": ""}, q_pos))

        # Gap 2B: Duel.SynchroSummon (both standalone AND co-occurring with SpecialSummon) requires Extra Synchro + Tuner
        syn_combo = """
function s.synop(e,tp,eg,ep,ev,re,r,rp)
    local c=e:GetHandler()
    if Duel.SpecialSummon(c,0,tp,tp,false,false,POS_FACEUP)==0 then return end
    local g=Duel.GetMatchingGroup(Card.IsSynchroSummonable,tp,LOCATION_EXTRA,0,nil,nil)
    if g:GetCount()>0 then
        Duel.SynchroSummon(tp,g:GetFirst(),nil)
    end
end
"""
        _, _, _, ext_syn = _extract(syn_combo, category=0x200, cbs={"operation": "s.synop"})
        req_pairs = [(r["origin"], r["query"]) for r in ext_syn["extra_reqs"]]
        self.assertIn(("extra", {"type_all": 0x2001}), req_pairs)
        self.assertIn(("field", {"type_all": 0x1001}), req_pairs)

        xyz_combo = """
function s.xyzfilter(c) return c:IsSetCard(0x172) and c:IsXyzSummonable(nil) end
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local g=Duel.GetMatchingGroup(s.xyzfilter,tp,LOCATION_EXTRA,0,nil)
    if g:GetCount()>0 then Duel.XyzSummon(tp,g:GetFirst(),nil) end
end
"""
        _, _, _, ext_xyz = _extract(xyz_combo, category=0x200, cbs={"operation": "s.op"})
        self.assertEqual(ext_xyz["operations"][0]["kind"], "xyz_summon")
        self.assertEqual(ext_xyz["operations"][0]["selector_query"], {"type_all": 0x800001, "setcode": 0x172})

        # Gap 2C-1: Own SelectTarget with non-trivial filter (e.g. Level 3) preserved when op uses runtime IsCode(code)
        same_copy = """
function s.spfilter(c,e,tp,code) return c:IsCode(code) and c:IsCanBeSpecialSummoned(e,0,tp,false,false) end
function s.filter(c,e,tp) return c:IsFaceup() and c:IsLevel(3) end
function s.tg(e,tp,eg,ep,ev,re,r,rp,chk)
    Duel.SelectTarget(tp,s.filter,tp,LOCATION_MZONE,0,1,1,nil,e,tp)
end
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local tc=Duel.GetFirstTarget()
    local sg=Duel.SelectMatchingCard(tp,s.spfilter,tp,LOCATION_HAND+LOCATION_GRAVE,0,1,1,nil,e,tp,tc:GetCode())
    Duel.SpecialSummon(sg,0,tp,tp,false,false,POS_FACEUP)
end
"""
        _, _, _, ext_sc = _extract(same_copy, category=0x200, cbs={"target": "s.tg", "operation": "s.op"})
        self.assertTrue(any(r["origin"] == "field" and r["query"] == {"level": 3} for r in ext_sc["extra_reqs"]))

        # Gap 2C-2: AnnounceCard + ConfirmDecktop(1) miss-penalty SendtoGrave must NOT emit a free blind mill op
        true_name = """
function s.filter(c) return c:IsAttribute(ATTRIBUTE_DIVINE) and c:IsAbleToHand() end
function s.tg(e,tp,eg,ep,ev,re,r,rp,chk)
    local ac=Duel.AnnounceCard(tp)
    Duel.SetTargetParam(ac)
end
function s.op(e,tp,eg,ep,ev,re,r,rp)
    Duel.ConfirmDecktop(tp,1)
    local g=Duel.GetDecktopGroup(tp,1)
    local tc=g:GetFirst()
    if tc:IsCode(Duel.GetChainInfo(0,CHAININFO_TARGET_PARAM)) then
        Duel.SendtoHand(tc,nil,REASON_EFFECT)
        local dg=Duel.GetMatchingGroup(s.filter,tp,LOCATION_DECK,0,nil)
        Duel.SendtoHand(dg:Select(tp,1,1,nil),nil,REASON_EFFECT)
    else
        Duel.SendtoGrave(tc,REASON_EFFECT+REASON_REVEAL)
    end
end
"""
        lua_tn = _AstLuaHarness(true_name, constants={"ATTRIBUTE_DIVINE": 0x40})
        rule_tn = _rule(category=0x20000 | 0x8 | 0x40, callbacks={
            "target": {"file": "c1.lua", "lines": [1], "definition": "s.tg"},
            "operation": {"file": "c1.lua", "lines": [1], "definition": "s.op"},
        })
        ext_tn = rules._extract_general_operations(
            lua_tn, rule_tn, 39913299, lua_tn._constants,
            {"event": "spell_trap_activation", "zone": "spell_trap", "event_code": 0x3ea}, [],
        )
        self.assertEqual([op["kind"] for op in ext_tn["operations"]], ["search"])
        self.assertEqual(ext_tn["operations"][0]["selector_query"], {"attribute_any": 0x40})

    def test_mass_disable_with_lingering_drawback_and_fusion_target_and_material_shuffle(self):
        # 1. Dark Ruler No More pattern: CATEGORY_DISABLE + EFFECT_DISABLE on opponent monsters +
        #    Duel.RegisterEffect(EFFECT_CHANGE_DAMAGE) drawback must extract negate_effect, NOT continuous_utility.
        drnm = """
function s.target(e,tp,eg,ep,ev,re,r,rp,chk)
    if chk==0 then return Duel.IsExistingMatchingCard(aux.NegateMonsterFilter,tp,0,LOCATION_MZONE,1,nil) end
    local g=Duel.GetMatchingGroup(aux.NegateMonsterFilter,tp,0,LOCATION_MZONE,nil)
    Duel.SetOperationInfo(0,CATEGORY_DISABLE,g,g:GetCount(),0,0)
end
function s.activate(e,tp,eg,ep,ev,re,r,rp)
    local g=Duel.GetMatchingGroup(aux.NegateMonsterFilter,tp,0,LOCATION_MZONE,nil)
    local tc=g:GetFirst()
    while tc do
        local e1=Effect.CreateEffect(e:GetHandler())
        e1:SetType(EFFECT_TYPE_SINGLE)
        e1:SetCode(EFFECT_DISABLE)
        tc:RegisterEffect(e1)
        local e2=Effect.CreateEffect(e:GetHandler())
        e2:SetType(EFFECT_TYPE_SINGLE)
        e2:SetCode(EFFECT_DISABLE_EFFECT)
        tc:RegisterEffect(e2)
        tc=g:GetNext()
    end
    local e3=Effect.CreateEffect(e:GetHandler())
    e3:SetType(EFFECT_TYPE_FIELD)
    e3:SetCode(EFFECT_CHANGE_DAMAGE)
    e3:SetTargetRange(0,1)
    e3:SetValue(0)
    Duel.RegisterEffect(e3,tp)
end
"""
        _, _, _, ext_drnm = _extract(drnm, category=0x4000, cbs={"target": "s.target", "operation": "s.activate"})
        self.assertFalse(ext_drnm.get("utility_only"))
        self.assertEqual([op["kind"] for op in ext_drnm["operations"]], ["negate_effect"])
        self.assertEqual(ext_drnm["operations"][0]["owner"], "opponent")

        # 2. Thunder Dragon Fusion pattern:
        #    - Duel.SendtoDeck(..., REASON_EFFECT+REASON_MATERIAL+REASON_FUSION) + ConfirmCards(1-tp, cg)
        #      must NOT fabricate a bogus return_deck(opponent) op.
        #    - Fusion target filter2 (TYPE_FUSION + RACE_THUNDER) must be preserved on selector_query & extra_reqs.
        tdf = """
function s.filter2(c,e,tp,m,f,chkf)
    return c:IsType(TYPE_FUSION) and c:IsRace(RACE_THUNDER)
        and c:IsCanBeSpecialSummoned(e,SUMMON_TYPE_FUSION,tp,false,false)
end
function s.activate(e,tp,eg,ep,ev,re,r,rp)
    local sg1=Duel.GetMatchingGroup(s.filter2,tp,LOCATION_EXTRA,0,nil,e,tp,mg,nil,tp)
    local tc=sg1:Select(tp,1,1,nil):GetFirst()
    local mat=Duel.SelectFusionMaterial(tp,tc,mg,nil,tp)
    Duel.ConfirmCards(1-tp,mat)
    Duel.SendtoDeck(mat,nil,SEQ_DECKSHUFFLE,REASON_EFFECT+REASON_MATERIAL+REASON_FUSION)
    Duel.SpecialSummon(tc,SUMMON_TYPE_FUSION,tp,tp,false,false,POS_FACEUP)
end
"""
        lua_tdf = _AstLuaHarness(tdf, constants={"RACE_THUNDER": 0x1000})
        rule_tdf = _rule(category=0x10 | 0x200 | 0x40000000,
                         callbacks={"operation": {"file": "c1.lua", "lines": [1], "definition": "s.activate"}})
        ext_tdf = rules._extract_general_operations(
            lua_tdf, rule_tdf, 95238394, lua_tdf._constants,
            {"event": "spell_trap_activation", "zone": "spell_trap", "event_code": 0x3ea}, [],
        )
        op_node_tdf, _ = lua_tdf.registered_callback(rule_tdf["callbacks"]["operation"])
        rules._append_derived_operations(op_node_tdf, ext_tdf, constants=lua_tdf._constants, rule=rule_tdf)
        self.assertEqual([op["kind"] for op in ext_tdf["operations"]], ["fusion_summon"])
        self.assertEqual(ext_tdf["operations"][0]["selector_query"], {"type_all": 0x41, "race_any": 0x1000})
        self.assertEqual(ext_tdf["extra_reqs"][0]["origin"], "extra")
        self.assertEqual(ext_tdf["extra_reqs"][0]["query"], {"type_all": 0x41, "race_any": 0x1000})

    def test_field_self_removal_drawbacks_are_continuous_utility_not_positive_recover(self):
        from ygo_kito import construction_inventory as inv
        # 1. Mandatory End-Phase field self-bounce (Spirit/Yosenju/Dragon Ruler/Worm Beast pattern)
        bounce_lua = """
function s.retop(e,tp,eg,ep,ev,re,r,rp)
    local c=e:GetHandler()
    if c:IsRelateToEffect(e) then
        Duel.SendtoHand(c,nil,REASON_EFFECT)
    end
end
"""
        lua_b = _AstLuaHarness(bounce_lua)
        ev_end = 0x1000 | 0x200  # EVENT_PHASE | PHASE_END
        rule_forced_end = _rule(
            type_=0x002 | 0x200,  # EFFECT_TYPE_FIELD | EFFECT_TYPE_TRIGGER_F
            event=ev_end,
            category=0x10,
            callbacks={"operation": {"file": "c1.lua", "lines": [1], "definition": "s.retop"}},
        )
        ext_end = rules._extract_general_operations(
            lua_b, rule_forced_end, 6285791, lua_b._constants,
            {"event": "phase_trigger", "zone": "field", "event_code": ev_end}, [],
        )
        self.assertTrue(ext_end.get("utility_only"))
        self.assertEqual(ext_end.get("status"), "continuous_utility")

        # 2. Mandatory Pendulum-Zone Spirit self-bounce (on Pendulum Summon)
        rule_pzone = _rule(
            type_=0x002 | 0x200,
            event=0x44e,  # EVENT_SPSUMMON_SUCCESS
            category=0x10,
            callbacks={"operation": {"file": "c1.lua", "lines": [1], "definition": "s.retop"}},
        )
        ext_pz = rules._extract_general_operations(
            lua_b, rule_pzone, 40516623, lua_b._constants,
            {"event": "special_summon", "zone": "pzone", "event_code": 0x44e}, [],
        )
        self.assertTrue(ext_pz.get("utility_only"))
        self.assertEqual(ext_pz.get("status"), "continuous_utility")

        # 3. End-Phase field-to-deck/extra self-return (Neos Contact Fusion mandatory & optional twins)
        neos_lua = """
function s.retop(e,tp,eg,ep,ev,re,r,rp)
    if not e:GetHandler():IsRelateToEffect(e) then return end
    Duel.SendtoDeck(e:GetHandler(),nil,SEQ_DECKSHUFFLE,REASON_EFFECT)
end
"""
        lua_n = _AstLuaHarness(neos_lua)
        for rtype in (0x002 | 0x200, 0x002 | 0x080):  # TRIGGER_F and TRIGGER_O
            rule_n = _rule(
                type_=rtype, event=ev_end, category=0x20,
                callbacks={"operation": {"file": "c1.lua", "lines": [1], "definition": "s.retop"}},
            )
            ext_n = rules._extract_general_operations(
                lua_n, rule_n, 11502550, lua_n._constants,
                {"event": "phase_trigger", "zone": "field", "event_code": ev_end}, [],
            )
            self.assertTrue(ext_n.get("utility_only"))
            self.assertEqual(ext_n.get("status"), "continuous_utility")

        # 4. Mandatory End-Phase field self-banish drawback
        rm_lua = """
function s.rmop(e,tp,eg,ep,ev,re,r,rp)
    if e:GetHandler():IsRelateToEffect(e) then
        Duel.Remove(e:GetHandler(),POS_FACEUP,REASON_EFFECT)
    end
end
"""
        lua_r = _AstLuaHarness(rm_lua)
        rule_r = _rule(
            type_=0x002 | 0x200, event=ev_end, category=0x04,
            callbacks={"operation": {"file": "c1.lua", "lines": [1], "definition": "s.rmop"}},
        )
        ext_r = rules._extract_general_operations(
            lua_r, rule_r, 49217579, lua_r._constants,
            {"event": "phase_trigger", "zone": "field", "event_code": ev_end}, [],
        )
        self.assertTrue(ext_r.get("utility_only"))
        self.assertEqual(ext_r.get("status"), "continuous_utility")

        # 5. aux.EnableSpiritReturn registration (SINGLE+CONTINUOUS, category=0) -> continuous_utility
        rule_spirit_reg = _rule(type_=0x001 | 0x800, event=0x44c, category=0, callbacks={})
        cls_spirit = rules._classify_non_scoring(lua_b, rule_spirit_reg, 16889337, lua_b._constants)
        self.assertEqual(cls_spirit.get("status"), "continuous_utility")

        # 6. Positive counterexamples (MUST remain scoring):
        #    (a) End-Phase self-recovery from GY / Banished (Ecclesia / Cartesia / Witchcrafter)
        rule_gy_end = _rule(
            type_=0x002 | 0x080, event=ev_end, category=0x10,
            callbacks={"operation": {"file": "c1.lua", "lines": [1], "definition": "s.retop"}},
        )
        for src_zone in ("grave", "banished"):
            ext_gy = rules._extract_general_operations(
                lua_b, rule_gy_end, 55273560, lua_b._constants,
                {"event": "phase_trigger", "zone": src_zone, "event_code": ev_end}, [],
            )
            self.assertFalse(ext_gy.get("utility_only", False))
            self.assertEqual(ext_gy["operations"][0]["kind"], "recover")
            self.assertEqual(ext_gy["operations"][0]["from_zones"], [src_zone])
            self.assertEqual(ext_gy["operations"][0]["subject"], "this_card")

        #    (b) Ignition field self-bounce (Honest pattern) stays scoring
        rule_ign = _rule(
            type_=0x040, event=0, category=0x10,
            callbacks={"operation": {"file": "c1.lua", "lines": [1], "definition": "s.retop"}},
        )
        ext_ign = rules._extract_general_operations(
            lua_b, rule_ign, 37742478, lua_b._constants,
            {"event": "ignition", "zone": "field", "event_code": 0}, [],
        )
        self.assertFalse(ext_ign.get("utility_only", False))
        self.assertEqual(ext_ign["operations"][0]["kind"], "recover")
        self.assertEqual(ext_ign["operations"][0]["from_zones"], ["field"])

        #    (c) End-Phase self-return WITH opponent disruption (Chaos Neos pattern) is NOT suppressed
        chaos_lua = """
function s.retop(e,tp,eg,ep,ev,re,r,rp)
    if Duel.SendtoDeck(e:GetHandler(),nil,SEQ_DECKSHUFFLE,REASON_EFFECT)>0 then
        local g=Duel.GetMatchingGroup(Card.IsFaceup,tp,0,LOCATION_MZONE,nil)
        Duel.ChangePosition(g,POS_FACEDOWN_DEFENSE)
    end
end
"""
        lua_c = _AstLuaHarness(chaos_lua)
        rule_c = _rule(
            type_=0x002 | 0x200, event=ev_end, category=0x20,
            callbacks={"operation": {"file": "c1.lua", "lines": [1], "definition": "s.retop"}},
        )
        ext_c = rules._extract_general_operations(
            lua_c, rule_c, 17032740, lua_c._constants,
            {"event": "phase_trigger", "zone": "field", "event_code": ev_end}, [],
        )
        self.assertFalse(ext_c.get("utility_only", False))

        # 7. construction_inventory text selector recognizes monster subtypes (Spirit, Flip, Toon, Gemini, Union)
        q_spirit = inv.selector("灵魂怪兽")
        self.assertEqual(q_spirit["type_all"], 0x201)
        self.assertTrue(inv.matches({"type": 0x221, "name": "荒魂"}, q_spirit))
        self.assertFalse(inv.matches({"type": 0x21, "name": "珠泪哀歌族·雷诺哈特"}, q_spirit))
        self.assertEqual(inv.selector("反转怪兽")["type_all"], 0x200001)
        self.assertEqual(inv.selector("卡通怪兽")["type_all"], 0x400001)
        self.assertEqual(inv.selector("二重怪兽")["type_all"], 0x801)
        self.assertEqual(inv.selector("同盟怪兽")["type_all"], 0x401)


if __name__ == "__main__":
    unittest.main()
