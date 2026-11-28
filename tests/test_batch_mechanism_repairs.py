"""Positive and counterexample unit tests for batch static-rule mechanism repairs."""
from hashlib import sha256
import unittest

from ygo_kito import construction_static_rules as rules
from ygo_kito.construction_inventory import InventoryDependencies
from ygo_kito.construction_quality import interruption_class
from ygo_kito.effect_lua import LuaEffectSource, _functions, _parse


class _AstLuaHarness:
    """Minimal in-memory Lua stub exercising construction_static_rules without disk assets."""

    def __init__(self, script, constants=None):
        self._constants = dict(rules._DEFAULT_CONSTANTS)
        if constants:
            self._constants.update(constants)
        raw = script.encode("utf-8")
        digest_hex = sha256(raw).hexdigest()
        root = _parse(raw)
        self._funcs = _functions(root)
        self._scripts = {"c1.lua": (raw, digest_hex)}
        self._root = root

    def registered_callback(self, cb):
        if not cb:
            return None, {}
        name = cb.get("definition") if isinstance(cb, dict) else cb
        if name and name in self._funcs:
            return self._funcs[name], self._funcs
        lines = tuple(cb.get("lines") or ()) if isinstance(cb, dict) else ()
        if lines:
            for node in rules._walk(self._root):
                if node.type == "function_definition" and (node.start_point.row + 1, node.end_point.row + 1) == lines:
                    return node, self._funcs
        return None, {}

    def uses_ritual_procedure(self, rule):
        return False

    def inventory_query(self, observed, rows):
        return dict(observed)


def _rule(*, type_=0x10, event=0x3ea, category=0, range_=0x02, callbacks=None, scope="card", labels=()):
    return {
        "scope": scope,
        "type": type_,
        "event": event,
        "category": category,
        "range": range_,
        "labels": list(labels),
        "description": 0,
        "count_code": 0,
        "count_maximum": 0,
        "count_persistent": False,
        "callbacks": dict(callbacks or {}),
    }


def _find_lines(script, substring):
    lines = script.splitlines()
    for idx, line in enumerate(lines, 1):
        if substring in line:
            end = idx
            for j in range(idx, len(lines) + 1):
                if lines[j - 1].strip() == "end":
                    end = j
                    break
            return [idx, end]
    raise AssertionError(f"substring not found: {substring}")


def _extract(script, *, type_=0x10, event=0x3ea, category=0, range_=0x02, cbs=None, op_lines=None):
    lua = _AstLuaHarness(script)
    callbacks = {k: {"file": "c1.lua", "lines": [1, 1], "definition": v} for k, v in (cbs or {}).items()}
    if op_lines is not None:
        callbacks["operation"] = {"file": "c1.lua", "lines": list(op_lines)}
    rule = _rule(type_=type_, event=event, category=category, range_=range_, callbacks=callbacks)
    cls = rules._classify_non_scoring(lua, rule, 1, lua._constants)
    if isinstance(cls, dict):
        return lua, rule, cls, None
    if isinstance(cls, str) and cls.startswith("floodgate:"):
        rec = rules._static_record(lua, rule, 1, 0, {1: {"name": "Mock"}}, "abc", floodgate_op=cls.split(":", 1)[1])
        return lua, rule, {"status": "function", "record": rec}, {"operations": rec["operations"]}
    trigger = rules._extract_trigger(rule, lua._constants, 1, {1: {"name": "Mock"}}, {})
    cost_rows, _ = rules._analyze_cost(lua, rule, 1, lua._constants, lua._funcs)
    op_node, _ = lua.registered_callback(rule["callbacks"].get("operation"))
    tgt_node, _ = lua.registered_callback(rule["callbacks"].get("target"))
    ext = rules._extract_general_operations(lua, rule, 1, lua._constants, trigger, cost_rows)
    rules._append_derived_operations(op_node, ext, constants=lua._constants, rule=rule, tgt_node=tgt_node)
    return lua, rule, cls, ext


class BatchMechanismRepairsTests(unittest.TestCase):
    def test_1_utility_and_closure_callback_resolution(self):
        # Positive: real LuaEffectSource resolves both core-library utility extensions and returned closures.
        lua = object.__new__(LuaEffectSource)
        util_src = b"""
Card.CustomHelper = function(c) return true end
function Auxiliary.EquipSpellOperation(eqlimit)
    return function(e,tp,eg,ep,ev,re,r,rp)
        local c=e:GetHandler()
        local tc=Duel.GetFirstTarget()
        if c:IsRelateToEffect(e) and tc:IsRelateToEffect(e) then
            Duel.Equip(tp,c,tc)
        end
    end
end
"""
        card_src = b"""
function c1.factory()
    return function(e,tp,eg,ep,ev,re,r,rp)
        local g=Duel.SelectMatchingCard(tp,aux.TRUE,tp,LOCATION_DECK,0,1,1,nil)
        Duel.SendtoHand(g,nil,REASON_EFFECT)
    end
end
"""
        bad_src = b"""
Duel.Draw = function() return 0 end
function c999.op(e,tp,eg,ep,ev,re,r,rp)
    return 1
end
"""
        lua._scripts = {
            "utility.lua": (util_src, sha256(util_src).hexdigest()),
            "c1.lua": (card_src, sha256(card_src).hexdigest()),
            "c999.lua": (bad_src, sha256(bad_src).hexdigest()),
        }
        # Union / Equip closure lines inside utility.lua (lines 4..10)
        u_node, u_funcs = lua.registered_callback({"file": "utility.lua", "sha256": lua._scripts["utility.lua"][1], "lines": [4, 10]})
        self.assertIsNotNone(u_node)
        self.assertIn("Auxiliary.EquipSpellOperation", u_funcs)

        # Card closure inside c1.lua (lines 3..6)
        c_node, c_funcs = lua.registered_callback({"file": "c1.lua", "sha256": lua._scripts["c1.lua"][1], "lines": [3, 6]})
        self.assertIsNotNone(c_node)
        self.assertIn("c1.factory", c_funcs)

        # Counterexample: non-core script overriding Duel.Draw still fails closed
        b_node, b_funcs = lua.registered_callback({"file": "c999.lua", "sha256": lua._scripts["c999.lua"][1], "lines": [3, 5]})
        self.assertIsNone(b_node)
        self.assertEqual(b_funcs, {})

        # UnionEquipOperation with REASON_RULE fallback + Duel.Equip must extract equip, NOT send_grave
        union_script = """
function s.eqop(e,tp,eg,ep,ev,re,r,rp)
    local c=e:GetHandler()
    local tc=Duel.GetFirstTarget()
    if not tc:IsRelateToEffect(e) then
        Duel.SendtoGrave(c,REASON_RULE)
        return
    end
    Duel.Equip(tp,c,tc,false)
end
"""
        _, _, _, ext = _extract(union_script, category=0x40000, cbs={"operation": "s.eqop"})
        self.assertIsNotNone(ext)
        self.assertEqual(ext["operations"][0]["kind"], "equip")

    def test_2_effect_type_target_and_non_activatable_continuous_rules(self):
        # Positive: EFFECT_TYPE_TARGET with EFFECT_SET_CONTROL -> control_change (soft interruption)
        _, _, cls_ctrl, ext_ctrl = _extract("", type_=0x4000, event=rules._DEFAULT_CONSTANTS["EFFECT_SET_CONTROL"], range_=0x08)
        self.assertIsNotNone(ext_ctrl)
        self.assertEqual(ext_ctrl["operations"][0]["kind"], "control_change")
        self.assertEqual(interruption_class(ext_ctrl["operations"][0]["kind"], ext_ctrl["operations"][0]["owner"]), "soft")

        # Positive: EFFECT_TYPE_TARGET with EFFECT_CANNOT_TRIGGER -> prevent_activation (hard interruption)
        _, _, cls_trig, ext_trig = _extract("", type_=0x4000, event=rules._DEFAULT_CONSTANTS["EFFECT_CANNOT_TRIGGER"], range_=0x08)
        self.assertIsNotNone(ext_trig)
        self.assertEqual(ext_trig["operations"][0]["kind"], "prevent_activation")
        self.assertEqual(interruption_class(ext_trig["operations"][0]["kind"], ext_trig["operations"][0]["owner"]), "hard")

        # Positive: EFFECT_TYPE_TARGET position lock -> restriction_rule
        _, _, cls_pos, _ = _extract("", type_=0x4000, event=rules._DEFAULT_CONSTANTS["EFFECT_CANNOT_CHANGE_POSITION"], range_=0x08)
        self.assertEqual(cls_pos["status"], "restriction_rule")

        # Positive: Continuous EFFECT_TYPE_FIELD ATK modifier with stray CATEGORY_ATKCHANGE and no operation -> continuous_utility
        _, _, cls_atk, _ = _extract("", type_=0x02, event=rules._DEFAULT_CONSTANTS["EFFECT_UPDATE_ATTACK"], category=0x200000)
        self.assertEqual(cls_atk["status"], "continuous_utility")

        # Positive: EFFECT_TYPE_ACTIVATE FREE_CHAIN with no operation (even with stray CATEGORY_COUNTER) -> activation_only
        _, _, cls_act, _ = _extract("", type_=0x1a, event=0x3ea, category=0x800000, cbs={"target": "s.tg"})
        self.assertEqual(cls_act["status"], "activation_only")

        # Counterexample: Ignition without operation callback stays unresolved (not activation_only / utility)
        _, _, cls_ign, ext_ign = _extract("", type_=0x40, event=0x0, category=0x0, cbs={"target": "s.tg"})
        self.assertIsNone(cls_ign)
        self.assertIsNone(ext_ign)

    def test_3_card_level_register_effect_attachment(self):
        # Positive: self level/code/direct-attack attachment -> continuous_utility
        self_lv = """
function s.lvop(e,tp,eg,ep,ev,re,r,rp)
    local c=e:GetHandler()
    if c:IsFaceup() and c:IsRelateToEffect(e) then
        local e1=Effect.CreateEffect(c)
        e1:SetType(EFFECT_TYPE_SINGLE)
        e1:SetCode(EFFECT_UPDATE_LEVEL)
        e1:SetValue(1)
        c:RegisterEffect(e1)
    end
end
"""
        _, _, _, ext_lv = _extract(self_lv, type_=0x4a, event=0x0, cbs={"operation": "s.lvop"})
        self.assertEqual(ext_lv, {"utility_only": True, "status": "continuous_utility"})

        # Positive: tc:RegisterEffect(EFFECT_DISABLE) on opponent target -> negate_effect
        neg = """
function s.negop(e,tp,eg,ep,ev,re,r,rp)
    local c=e:GetHandler()
    local g=Duel.GetMatchingGroup(Card.IsFaceup,tp,LOCATION_MZONE,LOCATION_MZONE,nil)
    local tc=g:GetFirst()
    while tc do
        local e1=Effect.CreateEffect(c)
        e1:SetType(EFFECT_TYPE_SINGLE)
        e1:SetCode(EFFECT_DISABLE)
        tc:RegisterEffect(e1)
        tc=g:GetNext()
    end
end
"""
        _, _, _, ext_neg = _extract(neg, type_=0x209, event=0x44e, cbs={"operation": "s.negop"})
        self.assertEqual(ext_neg["operations"][0]["kind"], "negate_effect")
        self.assertEqual(ext_neg["operations"][0]["owner"], "opponent")

        # Positive: tc:RegisterEffect(EFFECT_SET_CONTROL) -> control_change (opponent)
        steal = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local c=e:GetHandler()
    local tc=Duel.GetFirstTarget()
    if c:IsRelateToEffect(e) and tc:IsRelateToEffect(e) then
        local e1=Effect.CreateEffect(c)
        e1:SetType(EFFECT_TYPE_SINGLE)
        e1:SetCode(EFFECT_SET_CONTROL)
        e1:SetValue(tp)
        tc:RegisterEffect(e1)
    end
end
"""
        _, _, _, ext_steal = _extract(steal, type_=0x229, event=0x3e9, category=0x2000, cbs={"operation": "s.op"})
        self.assertEqual(ext_steal["operations"][0]["kind"], "control_change")
        self.assertEqual(ext_steal["operations"][0]["owner"], "opponent")

        # Positive: opponent negative ATK drop via tc:RegisterEffect -> change_atk (soft interruption)
        atk_drop = """
function s.tg(e,tp,eg,ep,ev,re,r,rp,chk)
    if chk==0 then return true end
    Duel.SelectTarget(tp,Card.IsFaceup,tp,0,LOCATION_MZONE,1,1,nil)
end
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local tc=Duel.GetFirstTarget()
    if tc:IsRelateToEffect(e) and tc:IsFaceup() then
        local e1=Effect.CreateEffect(e:GetHandler())
        e1:SetType(EFFECT_TYPE_SINGLE)
        e1:SetCode(EFFECT_UPDATE_DEFENSE)
        e1:SetValue(-500)
        tc:RegisterEffect(e1)
    end
end
"""
        _, _, _, ext_atk = _extract(atk_drop, type_=0x1a, event=0x3ea, category=0x400000,
                                    cbs={"target": "s.tg", "operation": "s.op"})
        self.assertEqual(ext_atk["operations"][0]["kind"], "change_atk")
        self.assertEqual(ext_atk["operations"][0]["owner"], "opponent")

        # Counterexample: tc:RegisterEffect attaching an unrecognized activated SetOperation stays unknown (fail-closed)
        opaque_grant = """
function s.granted(e,tp,eg,ep,ev,re,r,rp)
    Duel.CustomOpaqueAction(tp)
end
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local tc=Duel.GetFirstTarget()
    if tc then
        local e1=Effect.CreateEffect(tc)
        e1:SetType(EFFECT_TYPE_IGNITION)
        e1:SetOperation(s.granted)
        tc:RegisterEffect(e1)
    end
end
"""
        _, _, _, ext_bad = _extract(opaque_grant, type_=0x1a, event=0x3ea, cbs={"operation": "s.op"})
        self.assertIsNone(ext_bad)

    def test_4_lingering_duel_register_effect_mechanisms(self):
        # Positive: Fenrir-style opponent Draw Phase skip -> prevent_phase (hard interruption)
        opp_skip = """
function s.skipop(e,tp,eg,ep,ev,re,r,rp)
    local e1=Effect.CreateEffect(e:GetHandler())
    e1:SetType(EFFECT_TYPE_FIELD)
    e1:SetProperty(EFFECT_FLAG_PLAYER_TARGET)
    e1:SetTargetRange(0,1)
    e1:SetCode(EFFECT_SKIP_DP)
    Duel.RegisterEffect(e1,tp)
end
"""
        _, _, _, ext_opp = _extract(opp_skip, type_=0x209, event=0x473, cbs={"operation": "s.skipop"})
        self.assertEqual(ext_opp["operations"][0]["kind"], "prevent_phase")
        self.assertEqual(ext_opp["operations"][0]["owner"], "opponent")
        self.assertEqual(interruption_class("prevent_phase", "opponent"), "hard")

        # Counterexample: self phase skip is a drawback utility, NEVER interruption
        self_skip = """
function s.skipop(e,tp,eg,ep,ev,re,r,rp)
    local e1=Effect.CreateEffect(e:GetHandler())
    e1:SetType(EFFECT_TYPE_FIELD)
    e1:SetProperty(EFFECT_FLAG_PLAYER_TARGET)
    e1:SetTargetRange(1,0)
    e1:SetCode(EFFECT_SKIP_DP)
    Duel.RegisterEffect(e1,tp)
end
"""
        _, _, _, ext_self = _extract(self_skip, type_=0x1a, event=0x3ea, cbs={"operation": "s.skipop"})
        self.assertEqual(ext_self, {"utility_only": True, "status": "continuous_utility"})

        # Positive: EFFECT_EXTRA_SUMMON_COUNT lingering grant -> extra_normal_summon_supply
        ext_ns = """
function s.nsop(e,tp,eg,ep,ev,re,r,rp)
    local e1=Effect.CreateEffect(e:GetHandler())
    e1:SetType(EFFECT_TYPE_FIELD)
    e1:SetCode(EFFECT_EXTRA_SUMMON_COUNT)
    e1:SetTargetRange(LOCATION_HAND+LOCATION_MZONE,0)
    Duel.RegisterEffect(e1,tp)
end
"""
        _, _, _, res_ns = _extract(ext_ns, type_=0x4a, event=0x0, cbs={"operation": "s.nsop"})
        self.assertEqual(res_ns["operations"][0]["kind"], "extra_normal_summon_supply")
        self.assertTrue(res_ns["operations"][0]["grants_extra_normal_summon"])

        # Positive: damage reduction / trap-in-set-turn -> continuous_utility
        dmg_red = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local e1=Effect.CreateEffect(e:GetHandler())
    e1:SetType(EFFECT_TYPE_FIELD)
    e1:SetCode(EFFECT_CHANGE_DAMAGE)
    e1:SetProperty(EFFECT_FLAG_PLAYER_TARGET)
    e1:SetTargetRange(1,0)
    Duel.RegisterEffect(e1,tp)
end
"""
        _, _, _, res_dmg = _extract(dmg_red, type_=0x10a, event=0x3ea, cbs={"operation": "s.op"})
        self.assertEqual(res_dmg, {"utility_only": True, "status": "continuous_utility"})

    def test_5_dynamic_destroy_recipient_and_counterexample(self):
        # Positive: delayed EP helper destroying handler via Group.FromCards(c) + LabelObject
        helper_des = """
function s.desop(e,tp,eg,ep,ev,re,r,rp)
    local g=e:GetLabelObject()
    Duel.Destroy(g,REASON_EFFECT)
end
function s.atkop(e,tp,eg,ep,ev,re,r,rp)
    local c=e:GetHandler()
    local sg=Group.FromCards(c)
    local e2=Effect.CreateEffect(c)
    e2:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)
    e2:SetLabelObject(sg)
    e2:SetOperation(s.desop)
    Duel.RegisterEffect(e2,tp)
end
"""
        _, _, _, ext_h = _extract(helper_des, type_=0x89, event=0x46c, category=0x200000, cbs={"operation": "s.atkop"})
        self.assertIsNotNone(ext_h)
        self.assertEqual(ext_h["operations"][0]["kind"], "destroy")
        self.assertEqual(ext_h["operations"][0]["owner"], "self")

        # Positive: column group filtered for 1-tp -> opponent destroy
        col_des = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local g=e:GetHandler():GetColumnGroup():Filter(Card.IsControler,nil,1-tp)
    Duel.Destroy(g,REASON_EFFECT)
end
"""
        _, _, _, ext_col = _extract(col_des, type_=0x4a, event=0x0, category=0x1, cbs={"operation": "s.op"})
        self.assertEqual(ext_col["operations"][0]["kind"], "destroy")
        self.assertEqual(ext_col["operations"][0]["owner"], "opponent")

        # Positive: Duel.SetTargetCard(eg) + CHAININFO_TARGET_CARDS:Filter -> destroy
        tg_eg = """
function s.tg(e,tp,eg,ep,ev,re,r,rp,chk)
    if chk==0 then return true end
    Duel.SetTargetCard(eg)
end
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local tg=Duel.GetChainInfo(0,CHAININFO_TARGET_CARDS):Filter(Card.IsRelateToEffect,nil,e)
    Duel.Destroy(tg,REASON_EFFECT)
end
"""
        _, _, _, ext_eg = _extract(tg_eg, type_=0x209, event=0x44e, category=0x1, cbs={"target": "s.tg", "operation": "s.op"})
        self.assertEqual(ext_eg["operations"][0]["kind"], "destroy")

        # Positive: dynamic controller expression on GetMatchingGroup -> opponent/both destroy (not None)
        ctrl_des = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local tc=Duel.GetFirstTarget()
    local dg=Duel.GetMatchingGroup(Card.IsCode,tc:GetControler(),LOCATION_DECK+LOCATION_HAND,0,nil,tc:GetCode())
    Duel.Destroy(dg,REASON_EFFECT)
end
"""
        _, _, _, ext_ctrl = _extract(ctrl_des, type_=0x1a, event=0x44c, category=0x1, cbs={"operation": "s.op"})
        self.assertEqual(ext_ctrl["operations"][0]["kind"], "destroy")

        # Counterexample: totally opaque variable passed to Duel.Destroy stays fail-closed (None -> unknown)
        opaque_des = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local z=MysteryGlobal()
    Duel.Destroy(z,REASON_EFFECT)
end
"""
        _, _, _, ext_none = _extract(opaque_des, type_=0x1a, event=0x3ea, category=0x1, cbs={"operation": "s.op"})
        self.assertIsNone(ext_none)

    def test_6_swap_control_discard_hand_sendto_extrap_and_sendto_hand(self):
        # Positive: Duel.SwapControl -> control_change (opponent, soft interruption)
        swap = """
function s.ctop(e,tp,eg,ep,ev,re,r,rp)
    local g=Duel.GetChainInfo(0,CHAININFO_TARGET_CARDS)
    Duel.SwapControl(g:GetFirst(),g:GetNext())
end
"""
        _, _, _, ext_sw = _extract(swap, type_=0x4a, event=0x0, category=0x2000, cbs={"operation": "s.ctop"})
        self.assertEqual(ext_sw["operations"][0]["kind"], "control_change")
        self.assertEqual(ext_sw["operations"][0]["owner"], "opponent")

        # Positive: opponent Duel.DiscardHand -> discard (opponent, soft interruption)
        opp_dh = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    Duel.DiscardHand(1-tp,aux.TRUE,1,1,REASON_EFFECT+REASON_DISCARD)
end
"""
        _, _, _, ext_odh = _extract(opp_dh, type_=0x4a, event=0x0, category=0x80, cbs={"operation": "s.op"})
        self.assertEqual(ext_odh["operations"][0]["kind"], "discard")
        self.assertEqual(ext_odh["operations"][0]["owner"], "opponent")
        self.assertEqual(interruption_class("discard", "opponent"), "soft")

        # Counterexample: self Duel.DiscardHand -> send_grave (self, NOT interruption)
        self_dh = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    Duel.DiscardHand(tp,aux.TRUE,1,1,REASON_EFFECT+REASON_DISCARD)
end
"""
        _, _, _, ext_sdh = _extract(self_dh, type_=0x89, event=0x477, category=0x80, cbs={"operation": "s.op"})
        self.assertEqual(ext_sdh["operations"][0]["kind"], "send_grave")
        self.assertEqual(ext_sdh["operations"][0]["owner"], "self")
        self.assertIsNone(interruption_class("send_grave", "self"))

        # Positive: Duel.SendtoExtraP -> send_extra (deck -> extra)
        sep = """
function s.pfilter(c) return c:IsType(TYPE_PENDULUM) end
function s.teop(e,tp,eg,ep,ev,re,r,rp)
    local g=Duel.SelectMatchingCard(tp,s.pfilter,tp,LOCATION_DECK,0,1,1,nil)
    Duel.SendtoExtraP(g,nil,REASON_EFFECT)
end
"""
        _, _, _, ext_sep = _extract(sep, type_=0x89, event=0x44e, category=0x80000000, cbs={"operation": "s.teop"})
        self.assertEqual(ext_sep["operations"][0]["kind"], "send_extra")
        self.assertEqual(ext_sep["operations"][0]["from_zones"], ["deck"])
        self.assertEqual(ext_sep["operations"][0]["to_zone"], "extra")

        # Positive: Duel.SendtoHand on LabelObject battle target -> return_hand (opponent)
        bat_hand = """
function s.atop(e,tp,eg,ep,ev,re,r,rp)
    local tc=e:GetLabelObject()
    if tc:IsRelateToBattle() then
        Duel.SendtoHand(tc,nil,REASON_EFFECT)
    end
end
"""
        _, _, _, ext_bh = _extract(bat_hand, type_=0x8a, event=0x475, category=0x0, cbs={"operation": "s.atop"})
        self.assertEqual(ext_bh["operations"][0]["kind"], "return_hand")
        self.assertEqual(ext_bh["operations"][0]["owner"], "opponent")

    def test_7_skip_phase_set_lp_utility_actions_and_dynamic_allowlist_counterexamples(self):
        # Positive: Duel.SkipPhase(1-tp, ...) -> prevent_phase (opponent, hard interruption)
        skip_opp = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    Duel.SkipPhase(1-tp,PHASE_BATTLE,RESET_PHASE+PHASE_END,1)
end
"""
        _, _, _, ext_sk = _extract(skip_opp, type_=0x1a, event=0x3ea, cbs={"operation": "s.op"})
        self.assertEqual(ext_sk["operations"][0]["kind"], "prevent_phase")
        self.assertEqual(ext_sk["operations"][0]["owner"], "opponent")

        # Counterexample: Duel.SkipPhase(tp, ...) -> continuous_utility (NOT interruption)
        skip_self = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    Duel.SkipPhase(tp,PHASE_MAIN1,RESET_PHASE+PHASE_END,1)
end
"""
        _, _, _, ext_sks = _extract(skip_self, type_=0x1a, event=0x3ea, cbs={"operation": "s.op"})
        self.assertEqual(ext_sks, {"utility_only": True, "status": "continuous_utility"})

        # Positive: Duel.SetLP -> damage (1-tp) / recover_lp (tp)
        lp_opp = "function s.op(e,tp,eg,ep,ev,re,r,rp) Duel.SetLP(1-tp,math.ceil(Duel.GetLP(1-tp)/2)) end"
        _, _, _, ext_lpo = _extract(lp_opp, type_=0x4a, event=0x0, cbs={"operation": "s.op"})
        self.assertEqual(ext_lpo["operations"][0]["kind"], "damage")
        self.assertEqual(ext_lpo["operations"][0]["owner"], "opponent")

        # Positive: non-scoring utility actions (ChainAttack, MoveSequence, ConfirmCards, AddCounter) -> continuous_utility
        for fn_body in (
            "Duel.ChainAttack()",
            "Duel.MoveSequence(e:GetHandler(),2)",
            "Duel.ConfirmCards(tp,Duel.GetFieldGroup(tp,0,LOCATION_HAND))",
            "e:GetHandler():AddCounter(0x1f,3)",
        ):
            _, _, _, ext_u = _extract(f"function s.op(e,tp,eg,ep,ev,re,r,rp) {fn_body} end",
                                      type_=0x4a, event=0x0, cbs={"operation": "s.op"})
            self.assertEqual(ext_u, {"utility_only": True, "status": "continuous_utility"})

        # Counterexample: dynamic GetOperation / CopyEffect invocation stays unknown (fail-closed)
        dyn_getop = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local te=e:GetLabelObject()
    local op=te:GetOperation()
    if op then op(e,tp,eg,ep,ev,re,r,rp) end
end
"""
        _, _, _, ext_dyn = _extract(dyn_getop, type_=0x10a, event=0x3ea, cbs={"operation": "s.op"})
        self.assertIsNone(ext_dyn)

        dyn_copy = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local c=e:GetHandler()
    local tc=Duel.GetFirstTarget()
    c:CopyEffect(tc:GetOriginalCode(),RESET_EVENT+RESETS_STANDARD,1)
end
"""
        _, _, _, ext_cp = _extract(dyn_copy, type_=0x4a, event=0x0, cbs={"operation": "s.op"})
        self.assertIsNone(ext_cp)

    def test_8_round2_tokens_forbidden_lingering_and_utility_closure(self):
        # Positive: Token Special Summon with category=0 -> special_summon (subject="token", owner="self")
        tok_script = """
function s.spop(e,tp,eg,ep,ev,re,r,rp)
    if Duel.GetLocationCount(tp,LOCATION_MZONE)<=0 then return end
    local token=Duel.CreateToken(tp,51208047)
    Duel.SpecialSummon(token,0,tp,tp,false,false,POS_FACEUP)
end
"""
        _, _, _, ext_tok = _extract(tok_script, type_=0x4a, event=0x0, category=0x0, cbs={"operation": "s.spop"})
        self.assertEqual(ext_tok["operations"][0]["kind"], "special_summon")
        self.assertEqual(ext_tok["operations"][0]["subject"], "token")
        self.assertEqual(ext_tok["operations"][0]["owner"], "self")

        # Positive: c:RegisterEffect(EFFECT_FORBIDDEN) -> prevent_activation (opponent, hard interruption)
        forb = """
function s.activate(e,tp,eg,ep,ev,re,r,rp)
    local c=e:GetHandler()
    local e2=Effect.CreateEffect(c)
    e2:SetType(EFFECT_TYPE_FIELD)
    e2:SetCode(EFFECT_FORBIDDEN)
    e2:SetTargetRange(0xff,0xff)
    c:RegisterEffect(e2)
end
"""
        _, _, _, ext_forb = _extract(forb, type_=0x1a, event=0x3ea, category=0x0, cbs={"operation": "s.activate"})
        self.assertEqual(ext_forb["operations"][0]["kind"], "prevent_activation")
        self.assertEqual(interruption_class("prevent_activation", ext_forb["operations"][0]["owner"]), "hard")

        # Positive: c:RegisterEffect with EFFECT_CANNOT_SUMMON and SetTargetRange(1,1) -> prevent_summon
        sum_lock = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local c=e:GetHandler()
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_FIELD)
    e1:SetCode(EFFECT_CANNOT_SUMMON)
    e1:SetTargetRange(1,1)
    c:RegisterEffect(e1)
end
"""
        _, _, _, ext_sl = _extract(sum_lock, type_=0x4a, event=0x0, category=0x0, cbs={"operation": "s.op"})
        self.assertEqual(ext_sl["operations"][0]["kind"], "prevent_summon")
        self.assertEqual(ext_sl["operations"][0]["owner"], "opponent")

        # Positive: Lingering utility variants (SetTargetRange(0,1) battle target / change damage, hand limit,
        # draw count, extra ritual mat, summon count limit (1,0), chain limit listener) -> continuous_utility
        for snippet in (
            "local e1=Effect.CreateEffect(e:GetHandler()) e1:SetType(EFFECT_TYPE_FIELD) e1:SetCode(EFFECT_CANNOT_SELECT_BATTLE_TARGET) e1:SetTargetRange(0,LOCATION_MZONE) Duel.RegisterEffect(e1,tp)",
            "local e1=Effect.CreateEffect(e:GetHandler()) e1:SetType(EFFECT_TYPE_FIELD) e1:SetCode(EFFECT_CHANGE_DAMAGE) e1:SetTargetRange(0,1) Duel.RegisterEffect(e1,tp)",
            "local e1=Effect.CreateEffect(e:GetHandler()) e1:SetType(EFFECT_TYPE_FIELD) e1:SetCode(EFFECT_HAND_LIMIT) e1:SetTargetRange(1,0) Duel.RegisterEffect(e1,tp)",
            "local e1=Effect.CreateEffect(e:GetHandler()) e1:SetType(EFFECT_TYPE_FIELD) e1:SetCode(EFFECT_DRAW_COUNT) e1:SetTargetRange(1,0) Duel.RegisterEffect(e1,tp)",
            "local e1=Effect.CreateEffect(e:GetHandler()) e1:SetType(EFFECT_TYPE_FIELD) e1:SetCode(EFFECT_EXTRA_RITUAL_MATERIAL) e1:SetTargetRange(LOCATION_GRAVE,0) Duel.RegisterEffect(e1,tp)",
            "local e1=Effect.CreateEffect(e:GetHandler()) e1:SetType(EFFECT_TYPE_FIELD) e1:SetCode(EFFECT_SET_SUMMON_COUNT_LIMIT) e1:SetTargetRange(1,0) Duel.RegisterEffect(e1,tp)",
            "local e1=Effect.CreateEffect(e:GetHandler()) e1:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS) Duel.SetChainLimitTillChainEnd(aux.FALSE) Duel.RegisterEffect(e1,tp)",
        ):
            _, _, _, ext_lu = _extract(f"function s.op(e,tp,eg,ep,ev,re,r,rp) {snippet} end",
                                       type_=0x1a, event=0x3ea, cbs={"operation": "s.op"})
            self.assertEqual(ext_lu, {"utility_only": True, "status": "continuous_utility"}, snippet)

        # Positive: Duel.SendtoHand with CHAININFO_TARGET_CARDS:Filter(..., 1-tp) and category=0 -> return_hand (opponent)
        dice_hand = """
function s.op(e,tp,eg,ep,ev,re,r,rp)
    local g=Duel.GetChainInfo(0,CHAININFO_TARGET_CARDS):Filter(s.filter,nil,1-tp,e)
    if g:GetCount()>0 then Duel.SendtoHand(g,nil,REASON_EFFECT) end
end
"""
        _, _, _, ext_dh = _extract(dice_hand, type_=0x1a, event=0x3ea, category=0x0, cbs={"operation": "s.op"})
        self.assertEqual(ext_dh["operations"][0]["kind"], "return_hand")
        self.assertEqual(ext_dh["operations"][0]["owner"], "opponent")

        # Positive: ShuffleSetCard, EnableDualState, SetFlagEffectLabel, RemoveOverlayCard, SetHint/SetLabel -> continuous_utility
        for u_body in (
            "Duel.ShuffleSetCard(Duel.GetMatchingGroup(Card.IsFacedown,tp,LOCATION_MZONE,0,nil))",
            "Duel.GetFirstTarget():EnableDualState()",
            "Duel.GetFirstTarget():SetFlagEffectLabel(1,0)",
            "Duel.GetFirstTarget():RemoveOverlayCard(tp,1,2,REASON_EFFECT)",
            "e:GetLabelObject():SetLabel(e:GetLabel())",
        ):
            _, _, _, ext_m = _extract(f"function s.op(e,tp,eg,ep,ev,re,r,rp) {u_body} end",
                                      type_=0x4a, event=0x0, cbs={"operation": "s.op"})
            self.assertEqual(ext_m, {"utility_only": True, "status": "continuous_utility"}, u_body)

        # Counterexample: unseen custom Duel API remains fail-closed (None -> unknown)
        _, _, _, ext_unk = _extract("function s.op(e,tp,eg,ep,ev,re,r,rp) Duel.CustomFutureApi(tp) end",
                                    type_=0x1a, event=0x3ea, category=0x0, cbs={"operation": "s.op"})
        self.assertIsNone(ext_unk)

        # Positive: Artifact Lancea style EFFECT_CANNOT_REMOVE (SetTargetRange(1,1)) -> prevent_banish (hard)
        lancea = """
function s.rmop(e,tp,eg,ep,ev,re,r,rp)
    local e1=Effect.CreateEffect(e:GetHandler())
    e1:SetType(EFFECT_TYPE_FIELD)
    e1:SetCode(EFFECT_CANNOT_REMOVE)
    e1:SetProperty(EFFECT_FLAG_PLAYER_TARGET)
    e1:SetTargetRange(1,1)
    Duel.RegisterEffect(e1,tp)
end
"""
        _, _, _, ext_lan = _extract(lancea, type_=0x10a, event=0x3ea, category=0x0, cbs={"operation": "s.rmop"})
        self.assertEqual(ext_lan["operations"][0]["kind"], "prevent_banish")
        self.assertEqual(interruption_class("prevent_banish", ext_lan["operations"][0]["owner"]), "hard")

        # Counterexample: self-only EFFECT_CANNOT_REMOVE (SetTargetRange(1,0)) is utility, not opponent floodgate
        self_norem = lancea.replace("SetTargetRange(1,1)", "SetTargetRange(1,0)")
        _, _, _, ext_sr = _extract(self_norem, type_=0x1a, event=0x3ea, category=0x0, cbs={"operation": "s.rmop"})
        self.assertEqual(ext_sr, {"utility_only": True, "status": "continuous_utility"})

        # Positive: Monarchs Stormforth style EFFECT_EXTRA_RELEASE_SUM -> release (opponent, soft)
        stormforth = """
function s.activate(e,tp,eg,ep,ev,re,r,rp)
    local e1=Effect.CreateEffect(e:GetHandler())
    e1:SetType(EFFECT_TYPE_FIELD)
    e1:SetCode(EFFECT_EXTRA_RELEASE_SUM)
    e1:SetTargetRange(0,LOCATION_MZONE)
    Duel.RegisterEffect(e1,tp)
end
"""
        _, _, _, ext_sf = _extract(stormforth, type_=0x1a, event=0x3ea, category=0x0, cbs={"operation": "s.activate"})
        self.assertEqual(ext_sf["operations"][0]["kind"], "release")
        self.assertEqual(interruption_class("release", ext_sf["operations"][0]["owner"]), "soft")

        # Positive: remaining lingering utility codes (decrease tribute, summon proc, summon-negate protect, reverse update)
        for code_tok in (
            "EFFECT_DECREASE_TRIBUTE", "EFFECT_SUMMON_PROC", "EFFECT_CANNOT_DISABLE_SUMMON",
            "EFFECT_MUST_USE_MZONE", "EFFECT_REVERSE_UPDATE", "EFFECT_IGNORE_BATTLE_TARGET",
        ):
            _, _, _, ext_l2 = _extract(
                f"function s.op(e,tp,eg,ep,ev,re,r,rp) local e1=Effect.CreateEffect(e:GetHandler()) e1:SetType(EFFECT_TYPE_FIELD) e1:SetCode({code_tok}) Duel.RegisterEffect(e1,tp) end",
                type_=0x1a, event=0x3ea, cbs={"operation": "s.op"},
            )
            self.assertEqual(ext_l2, {"utility_only": True, "status": "continuous_utility"}, code_tok)

    def test_battle_monster_disable_with_atk_zero_is_negate_effect_not_utility(self):
        # Positive: EFFECT_TYPE_ACTIVATE (EVENT_ATTACK_ANNOUNCE, category=0) using Duel.GetBattleMonster(1-tp)
        # + Duel.NegateRelatedChain + EFFECT_SET_ATTACK_FINAL(0) + EFFECT_CANNOT_CHANGE_POSITION + EFFECT_DISABLE*
        # must extract negate_effect (opponent), not be swallowed as continuous_utility.
        battle_disable = """
function s.target(e,tp,eg,ep,ev,re,r,rp,chk)
    local tc=Duel.GetBattleMonster(1-tp)
    if chk==0 then return tc and tc:IsRelateToBattle() and tc:IsFaceup() end
end
function s.activate(e,tp,eg,ep,ev,re,r,rp)
    local c=e:GetHandler()
    local tc=Duel.GetBattleMonster(1-tp)
    if tc and tc:IsRelateToBattle() and tc:IsFaceup() then
        Duel.NegateRelatedChain(tc,RESET_TURN_SET)
        local e1=Effect.CreateEffect(c)
        e1:SetType(EFFECT_TYPE_SINGLE)
        e1:SetCode(EFFECT_SET_ATTACK_FINAL)
        e1:SetValue(0)
        tc:RegisterEffect(e1)
        local e2=Effect.CreateEffect(c)
        e2:SetType(EFFECT_TYPE_SINGLE)
        e2:SetCode(EFFECT_CANNOT_CHANGE_POSITION)
        tc:RegisterEffect(e2)
        local e3=Effect.CreateEffect(c)
        e3:SetType(EFFECT_TYPE_SINGLE)
        e3:SetCode(EFFECT_DISABLE)
        tc:RegisterEffect(e3)
        local e4=Effect.CreateEffect(c)
        e4:SetType(EFFECT_TYPE_SINGLE)
        e4:SetCode(EFFECT_DISABLE_EFFECT)
        tc:RegisterEffect(e4)
    end
end
"""
        _, _, cls_pos, ext_pos = _extract(
            battle_disable,
            type_=0x1a,
            event=0x455,
            category=0x0,
            cbs={"target": "s.target", "operation": "s.activate"},
        )
        self.assertIsNone(cls_pos)
        self.assertIsNotNone(ext_pos)
        self.assertFalse(ext_pos.get("utility_only"))
        self.assertEqual(ext_pos["operations"][0]["kind"], "negate_effect")
        self.assertEqual(ext_pos["operations"][0]["owner"], "opponent")

        # Counterexample: self-only EFFECT_UPDATE_ATTACK(+500) + EFFECT_CANNOT_CHANGE_POSITION stays continuous_utility.
        self_buff = """
function s.activate(e,tp,eg,ep,ev,re,r,rp)
    local c=e:GetHandler()
    if c:IsRelateToEffect(e) then
        local e1=Effect.CreateEffect(c)
        e1:SetType(EFFECT_TYPE_SINGLE)
        e1:SetCode(EFFECT_UPDATE_ATTACK)
        e1:SetValue(500)
        c:RegisterEffect(e1)
        local e2=Effect.CreateEffect(c)
        e2:SetType(EFFECT_TYPE_SINGLE)
        e2:SetCode(EFFECT_CANNOT_CHANGE_POSITION)
        c:RegisterEffect(e2)
    end
end
"""
        _, _, cls_self, ext_self = _extract(
            self_buff,
            type_=0x1a,
            event=0x3ea,
            category=0x0,
            cbs={"operation": "s.activate"},
        )
        self.assertIsNone(cls_self)
        self.assertEqual(ext_self, {"utility_only": True, "status": "continuous_utility"})


if __name__ == "__main__":
    unittest.main()
