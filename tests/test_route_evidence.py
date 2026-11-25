"""Summon-route evidence and material credit for the ledger."""
import unittest
from types import SimpleNamespace

from ygo_kito.construction_layer_flow import summon_route_evidence
from ygo_kito.construction_quality import credit_route_materials


class RouteEvidenceTests(unittest.TestCase):
    def _catalog(self, rows):
        return SimpleNamespace(assets=SimpleNamespace(rows=rows))

    def test_fusion_stock_route_names_its_materials(self):
        deps = SimpleNamespace(native_summon_stock={}, native_fusion_stock={
            (("a",), ("b",)): {"row": {"status": "inventory_present", "options": [
                {"target": 900, "materials": [{"card_id": 100}, {"card_id": 200}]}]}}})
        view = SimpleNamespace(main=["a"], extra=["b"])
        routes = summon_route_evidence(SimpleNamespace(main=["a"], extra=["b"]),
                                       {"resident": view}, deps, self._catalog({}))
        self.assertTrue(any(r["card_id"] == 900 and r["materials"] == [100, 200] for r in routes))

    def test_tribute_route_requires_normal_summonable(self):
        deps = SimpleNamespace(native_summon_stock={}, native_fusion_stock={})
        deck = SimpleNamespace(main=[100, 200, 300], extra=[])
        rows = {100: {"type": 0x21, "level": 5},   # normal summonable
                200: {"type": 0xA1, "level": 6},   # Ritual
                300: {"type": 0x21, "level": 4}}
        routes = summon_route_evidence(deck, {"resident": SimpleNamespace(main=deck.main, extra=[])},
                                       deps, self._catalog(rows))
        tribute = [r for r in routes if r["kind"] == "tribute_summon"]
        self.assertEqual([r["card_id"] for r in tribute], [100])
        self.assertEqual(tribute[0]["materials"], [])

    def test_credit_route_materials_updates_dead_card(self):
        ledger = {"cards": {"main:100": {"card_id": 100, "status": "proven_no_contribution",
                                          "reasons": ["no_observed_use"]},
                            "main:200": {"card_id": 200, "status": "proven_no_contribution",
                                          "reasons": ["no_observed_use"]}},
                  "zones": {"main": {"proven_no_contribution": 2, "contributed": 0}}}
        routes = [{"status": "present", "materials": [100]}]
        credit_route_materials(ledger, routes)
        self.assertEqual(ledger["cards"]["main:100"]["status"], "contributed")
        self.assertEqual(ledger["cards"]["main:200"]["status"], "proven_no_contribution")
        self.assertEqual(ledger["zones"]["main"]["proven_no_contribution"], 1)
        self.assertEqual(ledger["zones"]["main"]["contributed"], 1)

    def test_absent_or_unknown_routes_do_not_credit(self):
        ledger = {"cards": {"main:100": {"card_id": 100, "status": "proven_no_contribution"}},
                  "zones": {"main": {"proven_no_contribution": 1}}}
        credit_route_materials(ledger, [{"status": "missing", "materials": [100]}])
        self.assertEqual(ledger["cards"]["main:100"]["status"], "proven_no_contribution")

    def test_credit_route_materials_accounts_for_multiple_copies(self):
        ledger = {
            "cards": {
                "main:100": {
                    "card_id": 100,
                    "copies": 3,
                    "status": "proven_no_contribution",
                    "reasons": ["all_uses_missing"],
                },
                "main:200": {
                    "card_id": 200,
                    "copies": 1,
                    "status": "undetermined",
                    "reasons": ["no_observed_use"],
                },
            },
            "zones": {
                "main": {
                    "copies": 4,
                    "proven_no_contribution": 3,
                    "contributed": 0,
                    "undetermined": 1,
                }
            },
            "main_no_contribution": 3,
            "main_undetermined": 1,
            "main_contribution_interval": [3, 4],
        }
        credit_route_materials(ledger, [{"status": "present", "materials": [100]}])
        self.assertEqual(ledger["cards"]["main:100"]["status"], "contributed")
        self.assertEqual(ledger["zones"]["main"]["proven_no_contribution"], 0)
        self.assertEqual(ledger["zones"]["main"]["contributed"], 3)
        self.assertEqual(ledger["main_no_contribution"], 0)
        self.assertEqual(ledger["main_contribution_interval"], [0, 1])


if __name__ == "__main__":
    unittest.main()
