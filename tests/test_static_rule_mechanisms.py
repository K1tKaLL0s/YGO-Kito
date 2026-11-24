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


if __name__ == "__main__":
    unittest.main()
