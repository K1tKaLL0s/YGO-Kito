"""Tests for fail-closed unknown/pending safety valve and new-card auto-onboarding."""
from hashlib import sha256
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from ygo_kito import construction_static_rules as csr
from ygo_kito.construction_inventory import InventoryDependencies
from ygo_kito.construction_quality import (
    DEAD_PENALTY_TWO_BAND,
    dead_penalty_value,
    side_card_scores,
    side_scoring_defaults,
    slot_ledger,
)
from ygo_kito.effect_lua import _functions, _parse

import importlib.util

_AUDIT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "audit_static_rules.py"


def _load_audit_module():
    spec = importlib.util.spec_from_file_location("audit_static_rules", _AUDIT_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _TempLuaSource:
    """Minimal EffectLuaSource backed by a temporary script folder."""

    def __init__(self, scripts_dir):
        self._constants = dict(csr._DEFAULT_CONSTANTS)
        self._scripts = {}
        self._parsed = {}
        for path in sorted(Path(scripts_dir).glob("c*.lua")):
            raw = path.read_bytes()
            self._scripts[path.name] = (raw, sha256(raw).hexdigest())
            root = _parse(raw)
            self._parsed[path.name] = (root, _functions(root))

    def registered_callback(self, cb):
        if not cb:
            return None, {}
        filename = cb["file"]
        parsed = self._parsed.get(filename)
        if parsed is None:
            return None, {}
        root, funcs = parsed
        name = cb.get("definition")
        if name and name in funcs:
            return funcs[name], funcs
        lines = tuple(cb.get("lines") or ())
        for node in csr._walk(root):
            if node.type == "function_definition" and (node.start_point.row + 1, node.end_point.row + 1) == lines:
                return node, funcs
        return None, {}

    def uses_ritual_procedure(self, rule):
        return False

    def inventory_query(self, observed, rows):
        return dict(observed)


class _DummyDeps:
    def item_requirement(self, item, category):
        return dict(category=category, query=item.get("selector_query") or {"type": 7},
                    quantity=item.get("quantity", 1), minimum=item.get("quantity", 1),
                    from_zones=item.get("from_zones", ["field"]),
                    origin=(item.get("from_zones") or ["field"])[0],
                    origins=item.get("from_zones", ["field"]),
                    owner=item.get("owner", "self"), source=item.get("source", "mock"))


class AuditSafetyAndOnboardingTests(unittest.TestCase):
    def test_safety_valve_unknown_and_pending_never_penalize_main_or_side(self):
        # Main card with unknown registration (coverage='unknown') and only 'missing' uses
        # must stay 'undetermined' with 0.0 dead penalty.
        inventory = {"main": [101, 102], "extra": [], "side": [201, 202, 203]}
        details = {
            "u:101": {"card_id": 101, "relation": {"status": "missing"}, "inventory_checks": {}},
            "u:102": {"card_id": 102, "relation": {"status": "missing"}, "inventory_checks": {}},
        }
        coverage = {
            "main:101": "unknown",       # has_unknown_reg fail-closed
            "main:102": "evaluated",     # genuinely dead Main card
            "side:201": "unknown",       # unknown registration Side card with 0 workable effects
            "side:202": "unknown",       # pending_period_db (not in rows)
            "side:203": "evaluated",     # known non-interruption dead Side card
        }
        facts = {
            "use_details": details,
            "coverage": coverage,
            "source_aliases": {"101": 101, "102": 102, "201": 201, "202": 202, "203": 203},
            "unpriced_effects": [],
            "inventory": inventory,
        }
        ledger = slot_ledger(facts, inventory)
        self.assertEqual(ledger["cards"]["main:101"]["status"], "undetermined")
        self.assertIn("coverage_unknown", ledger["cards"]["main:101"]["reasons"])
        self.assertEqual(ledger["cards"]["main:102"]["status"], "proven_no_contribution")
        self.assertEqual(ledger["main_no_contribution"], 1)
        penalty = dead_penalty_value(dict(mode=DEAD_PENALTY_TWO_BAND, start=1.0, step=0.5, threshold=5, high=40.0), ledger)
        self.assertEqual(penalty, 1.0)

        # Side scoring: 201 (coverage='unknown', 0 effects), 202 (absent from rows -> pending_period_db),
        # and 203 (evaluated with unworkable requirement -> penalized -2.0).
        rows = {
            101: {"id": 101, "type": 1, "name": "Unk"},
            102: {"id": 102, "type": 1, "name": "Dead"},
            201: {"id": 201, "type": 2, "name": "SideUnk"},
            203: {"id": 203, "type": 2, "name": "SideDead"},
        }
        specs = {
            201: ([], ()),  # empty because unknown static reg produced no extractable record
            202: ([], ()),  # not in rows -> pending_period_db
            203: ([{"record": {"operations": [{"kind": "search"}], "costs": [], "restrictions": []},
                    "requirements": [{"query": {"type": 4}, "category": None}]}], ()),
        }
        side = side_card_scores([201, 202, 203], records={}, specs=specs, inventory=inventory,
                                rows=rows, config=side_scoring_defaults(), coverage=coverage)
        by_id = {c["card_id"]: c for c in side["cards"]}
        self.assertEqual(by_id[201]["status"], "undetermined")
        self.assertEqual(by_id[201]["score"], 1.0)
        self.assertEqual(by_id[202]["status"], "undetermined")
        self.assertEqual(by_id[202].get("reason"), "pending_period_db")
        self.assertEqual(by_id[202]["score"], 1.0)
        self.assertEqual(by_id[203]["status"], "penalized")
        self.assertEqual(by_id[203]["score"], -2.0)
        self.assertEqual(side["counts"]["penalized"], 1)
        self.assertEqual(side["counts"]["undetermined"], 2)

        # Also if a Side card has 1 workable effect AND 1 unknown reg (coverage='unknown'),
        # it qualifies for base 1.0 but MUST NOT receive all_effects +30% bonus.
        specs_partial = {
            201: ([{"record": {"operations": [{"kind": "search"}], "costs": [], "restrictions": []},
                    "requirements": [{"query": {"type": 1}, "category": None}]}], ()),
        }
        partial = side_card_scores([201], records={}, specs=specs_partial, inventory=inventory,
                                   rows=rows, config=side_scoring_defaults(), coverage={"side:201": "unknown"})
        self.assertTrue(partial["cards"][0]["qualifies"])
        self.assertFalse(partial["cards"][0]["all_effects_applicable"])
        self.assertEqual(partial["cards"][0]["score"], 1.0)

    def test_new_card_auto_onboarding_pending_then_evaluated_and_open_worklist(self):
        audit_mod = _load_audit_module()
        with TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            scripts_dir = tmp_dir / "scripts"
            scripts_dir.mkdir()
            db_path = tmp_dir / "cards.cdb"
            conn = sqlite3.connect(str(db_path))
            conn.execute("CREATE TABLE datas (id INTEGER PRIMARY KEY, ot INTEGER, alias INTEGER, setcode INTEGER, type INTEGER, atk INTEGER, def INTEGER, level INTEGER, race INTEGER, attribute INTEGER, category INTEGER)")
            conn.execute("CREATE TABLE texts (id INTEGER PRIMARY KEY, name TEXT, desc TEXT)")
            conn.commit()

            # Drop brand-new card script c99999901.lua using SwapControl before period DB knows it
            script_new = """
function c99999901.op(e,tp,eg,ep,ev,re,r,rp)
    local g=Duel.GetChainInfo(0,CHAININFO_TARGET_CARDS)
    Duel.SwapControl(g:GetFirst(),g:GetNext())
end
"""
            (scripts_dir / "c99999901.lua").write_text(script_new, encoding="utf-8")

            def _make_assets(rows_dict, init_dict):
                lua = _TempLuaSource(scripts_dir)
                reg_src = SimpleNamespace(for_cards=lambda cards: {c: init_dict[c] for c in cards})
                return SimpleNamespace(
                    rows=rows_dict,
                    receipt={"resources": {"cards": "mocksha"}},
                    effect_lua_source=lua,
                    native_registration_source=reg_src,
                )

            # Stage 1: absent from period DB -> detected automatically as pending_period_db (never dropped)
            assets_before = _make_assets({}, {})
            rep1 = audit_mod.audit_with_assets(assets_before, scripts_dir, period_name="test-period",
                                               dependencies=_DummyDeps(), card_names={})
            self.assertEqual(rep1["scripts_total"], 1)
            self.assertEqual(rep1["evaluable"], 0)
            self.assertEqual(rep1["pending_period_db"], 1)
            self.assertEqual(rep1["pending_examples"], [99999901])
            self.assertEqual(rep1["open_worklist_count"], 0)

            # Stage 2: DB updated with 99999901 -> automatically evaluated as control_change function!
            conn.execute("INSERT INTO texts VALUES (99999901, 'Future Swap Spell', '')")
            conn.commit()
            names = dict(conn.execute("SELECT id, name FROM texts").fetchall())
            reg_9901 = {
                "native": [{
                    "scope": "card", "type": 0x1a, "event": 0x3ea, "category": 0x2000, "range": 0x0,
                    "labels": [], "description": 0, "count_code": 0, "count_maximum": 0, "count_persistent": False,
                    "callbacks": {"operation": {"file": "c99999901.lua", "lines": [2, 5], "definition": "c99999901.op"}},
                }],
                "diagnostics": [],
            }
            assets_after = _make_assets({99999901: {"id": 99999901, "type": 2, "name": "Future Swap Spell"}},
                                        {99999901: reg_9901})
            rep2 = audit_mod.audit_with_assets(assets_after, scripts_dir, period_name="test-period",
                                               dependencies=_DummyDeps(), card_names=names)
            self.assertEqual(rep2["scripts_total"], 1)
            self.assertEqual(rep2["evaluable"], 1)
            self.assertEqual(rep2["pending_period_db"], 0)
            self.assertEqual(rep2["statuses"].get("function"), 1)
            self.assertEqual(rep2["unknown_card_regs"], 0)
            self.assertEqual(rep2["open_worklist_count"], 0)

            # Stage 3: Drop an unmapped future mechanism c99999902.lua -> flagged as open worklist item
            (scripts_dir / "c99999902.lua").write_text(
                "function c99999902.op(e,tp,eg,ep,ev,re,r,rp) Duel.QuantumShuffle(tp) end\n",
                encoding="utf-8",
            )
            reg_9902 = {
                "native": [{
                    "scope": "card", "type": 0x1a, "event": 0x3ea, "category": 0x0, "range": 0x0,
                    "labels": [], "description": 0, "count_code": 0, "count_maximum": 0, "count_persistent": False,
                    "callbacks": {"operation": {"file": "c99999902.lua", "lines": [1, 1], "definition": "c99999902.op"}},
                }],
                "diagnostics": [],
            }
            assets_open = _make_assets(
                {99999901: {"id": 99999901, "type": 2, "name": "Future Swap Spell"},
                 99999902: {"id": 99999902, "type": 2, "name": "Future Quantum Spell"}},
                {99999901: reg_9901, 99999902: reg_9902},
            )
            rep3 = audit_mod.audit_with_assets(assets_open, scripts_dir, period_name="test-period",
                                               dependencies=_DummyDeps(),
                                               card_names={99999901: "Future Swap Spell", 99999902: "Future Quantum Spell"})
            self.assertEqual(rep3["scripts_total"], 2)
            self.assertEqual(rep3["unknown_card_regs"], 1)
            self.assertGreaterEqual(rep3["open_worklist_count"], 1)
            open_items = [w for w in rep3["worklist"] if w["status"] == "open"]
            self.assertTrue(any("Duel.QuantumShuffle" in w["mechanism"] for w in open_items))
            conn.close()


if __name__ == "__main__":
    unittest.main()
