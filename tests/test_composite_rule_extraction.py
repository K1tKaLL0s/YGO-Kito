"""Composite rule extraction: ordered operations, delayed windows, quantity links."""
import unittest

from ygo_kito import construction_static_rules as rules
from ygo_kito.effect_lua import _functions, _parse


HEAD = """
local s,id,o=GetID()
function s.initial_effect(c)
	local e1=Effect.CreateEffect(c)
	e1:SetCategory(CATEGORY_POSITION+CATEGORY_DRAW)
	e1:SetType(EFFECT_TYPE_ACTIVATE)
	e1:SetCode(EVENT_FREE_CHAIN)
	e1:SetTarget(s.target)
	e1:SetOperation(s.activate)
	c:RegisterEffect(e1)
end
function s.target(e,tp,eg,ep,ev,re,r,rp,chk)
	if chk==0 then return Duel.IsExistingMatchingCard(Card.IsCanTurnSet,tp,LOCATION_MZONE,LOCATION_MZONE,1,nil) end
	local g=Duel.GetMatchingGroup(Card.IsCanTurnSet,tp,LOCATION_MZONE,LOCATION_MZONE,nil)
	Duel.SetOperationInfo(0,CATEGORY_POSITION,g,g:GetCount(),0,0)
end
"""


def _composite(script):
    root = _parse(script.encode("utf-8"))
    functions = _functions(root)
    constants = dict(rules._DEFAULT_CONSTANTS)
    return functions, rules._composite_operation_sequence(
        None, functions["s.activate"], functions, constants, 1, "tp", None)


class CompositeOperationTests(unittest.TestCase):
    def test_mass_change_keeps_delayed_self_draw_with_changed_count(self):
        script = HEAD + """
function s.activate(e,tp,eg,ep,ev,re,r,rp)
	local g=Duel.GetMatchingGroup(Card.IsCanTurnSet,tp,LOCATION_MZONE,LOCATION_MZONE,nil)
	if g:GetCount()>0 then
		Duel.ChangePosition(g,POS_FACEDOWN_DEFENSE)
	end
	local e1=Effect.CreateEffect(e:GetHandler())
	e1:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)
	e1:SetCode(EVENT_PHASE+PHASE_END)
	e1:SetCountLimit(1)
	e1:SetReset(RESET_PHASE+PHASE_END)
	e1:SetCondition(s.flipcon)
	e1:SetOperation(s.flipop)
	Duel.RegisterEffect(e1,tp)
end
function s.flipcon(e,tp,eg,ep,ev,re,r,rp)
	return Duel.IsExistingMatchingCard(Card.IsFacedown,tp,0,LOCATION_MZONE,1,nil)
end
function s.flipop(e,tp,eg,ep,ev,re,r,rp)
	local g=Duel.GetMatchingGroup(Card.IsFacedown,tp,0,LOCATION_MZONE,nil)
	local ct=Duel.ChangePosition(g,POS_FACEUP_DEFENSE)
	Duel.Draw(tp,ct,REASON_EFFECT)
end
"""
        functions, composite = _composite(script)
        self.assertIsNotNone(composite)
        ops = composite["operations"]
        self.assertEqual([op["kind"] for op in ops], ["change_position", "change_position", "draw"])
        self.assertEqual(ops[0]["owner"], "both")
        self.assertEqual(ops[0]["position"], "facedown_defense")
        self.assertEqual(ops[0]["phase"], "resolution")
        delayed_flip, draw = ops[1], ops[2]
        self.assertEqual(delayed_flip["owner"], "opponent")
        self.assertEqual(delayed_flip["position"], "faceup_defense")
        self.assertEqual(delayed_flip["phase"], "delayed")
        self.assertEqual(delayed_flip["trigger_window"], "end_phase")
        self.assertEqual(draw["owner"], "self")
        self.assertEqual(draw["beneficiary"], "self")
        self.assertEqual(draw["quantity_basis"], "changed_count")
        self.assertEqual(draw["quantity_ref"], "ct")
        self.assertEqual(draw["phase"], "delayed")
        self.assertEqual(draw["condition"]["status"], "recognized")

    def test_alternate_group_style_and_opponent_draw_use_the_other_player(self):
        script = HEAD + """
function s.activate(e,tp,eg,ep,ev,re,r,rp)
	local g=Duel.GetFieldGroup(tp,LOCATION_MZONE,LOCATION_MZONE)
	Duel.ChangePosition(g,POS_FACEDOWN_DEFENSE)
	local e1=Effect.CreateEffect(e:GetHandler())
	e1:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)
	e1:SetCode(EVENT_PHASE+PHASE_END)
	e1:SetReset(RESET_PHASE+PHASE_END)
	e1:SetOperation(s.flipop)
	Duel.RegisterEffect(e1,tp)
end
function s.flipop(e,tp,eg,ep,ev,re,r,rp)
	local g=Duel.GetMatchingGroup(Card.IsFacedown,1-tp,0,LOCATION_MZONE,nil)
	local n=Duel.ChangePosition(g,POS_FACEUP_DEFENSE)
	Duel.Draw(1-tp,n,REASON_EFFECT)
end
"""
        functions, composite = _composite(script)
        self.assertIsNotNone(composite)
        ops = composite["operations"]
        self.assertEqual(ops[0]["owner"], "both")
        delayed = ops[1:]
        self.assertEqual([op["kind"] for op in delayed], ["change_position", "draw"])
        self.assertEqual(delayed[0]["owner"], "self")
        self.assertEqual(delayed[1]["owner"], "opponent")
        self.assertEqual(delayed[1]["beneficiary"], "opponent")
        self.assertEqual(delayed[1]["quantity_basis"], "changed_count")
        self.assertNotIn("condition", delayed[1])

    def test_condition_that_can_never_hold_is_kept_as_a_never_window(self):
        script = HEAD + """
function s.activate(e,tp,eg,ep,ev,re,r,rp)
	local g=Duel.GetMatchingGroup(Card.IsCanTurnSet,tp,LOCATION_MZONE,LOCATION_MZONE,nil)
	Duel.ChangePosition(g,POS_FACEDOWN_DEFENSE)
	local e1=Effect.CreateEffect(e:GetHandler())
	e1:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)
	e1:SetCode(EVENT_PHASE+PHASE_END)
	e1:SetReset(RESET_PHASE+PHASE_END)
	e1:SetCondition(s.never)
	e1:SetOperation(s.flipop)
	Duel.RegisterEffect(e1,tp)
end
function s.never(e,tp,eg,ep,ev,re,r,rp)
	return false
end
function s.flipop(e,tp,eg,ep,ev,re,r,rp)
	local g=Duel.GetMatchingGroup(Card.IsFacedown,tp,0,LOCATION_MZONE,nil)
	local ct=Duel.ChangePosition(g,POS_FACEUP_DEFENSE)
	Duel.Draw(1-tp,ct,REASON_EFFECT)
end
"""
        functions, composite = _composite(script)
        self.assertIsNotNone(composite)
        delayed = composite["operations"][1:]
        self.assertTrue(delayed)
        for operation in delayed:
            self.assertEqual(operation["condition"]["status"], "never")

    def test_plain_single_operation_is_left_to_the_existing_detectors(self):
        script = HEAD + """
function s.activate(e,tp,eg,ep,ev,re,r,rp)
	local g=Duel.GetMatchingGroup(Card.IsCanTurnSet,tp,LOCATION_MZONE,LOCATION_MZONE,nil)
	if g:GetCount()>0 then
		Duel.ChangePosition(g,POS_FACEDOWN_DEFENSE)
	end
end
"""
        functions, composite = _composite(script)
        self.assertIsNone(composite)
        direct = rules._operation_sequence(functions["s.activate"], functions,
            dict(rules._DEFAULT_CONSTANTS), 1, "tp")
        self.assertEqual([op["kind"] for op in direct], ["change_position"])
        self.assertEqual(direct[0]["owner"], "both")

    def test_literal_draw_count_is_not_reported_as_a_line_dependency(self):
        script = HEAD + """
function s.activate(e,tp,eg,ep,ev,re,r,rp)
	local g=Duel.GetMatchingGroup(Card.IsCanTurnSet,tp,LOCATION_MZONE,LOCATION_MZONE,nil)
	Duel.ChangePosition(g,POS_FACEDOWN_DEFENSE)
	local e1=Effect.CreateEffect(e:GetHandler())
	e1:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)
	e1:SetCode(EVENT_PHASE+PHASE_END)
	e1:SetReset(RESET_PHASE+PHASE_END)
	e1:SetOperation(s.flipop)
	Duel.RegisterEffect(e1,tp)
end
function s.flipop(e,tp,eg,ep,ev,re,r,rp)
	Duel.Draw(1-tp,2,REASON_EFFECT)
end
"""
        functions, composite = _composite(script)
        self.assertIsNotNone(composite)
        draw = composite["operations"][-1]
        self.assertEqual(draw["quantity"], 2)
        self.assertNotIn("quantity_basis", draw)


if __name__ == "__main__":
    unittest.main()
