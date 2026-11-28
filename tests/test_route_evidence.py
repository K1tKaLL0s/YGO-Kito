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

    def test_dead_extra_terminal_not_rescued_by_own_route_while_stepping_stone_is(self):
        ledger = {
            "cards": {
                "main:101": {"card_id": 101, "copies": 1, "status": "proven_no_contribution", "reasons": ["all_uses_missing"]},
                "extra:901": {"card_id": 901, "copies": 1, "status": "proven_no_contribution", "reasons": ["all_uses_missing"]},
                "extra:902": {"card_id": 902, "copies": 1, "status": "proven_no_contribution", "reasons": ["all_uses_missing"]},
                "extra:903": {"card_id": 903, "copies": 1, "status": "proven_no_contribution", "reasons": ["all_uses_missing"]},
                "extra:910": {"card_id": 910, "copies": 1, "status": "contributed", "reasons": ["supported_use"]},
            },
            "zones": {
                "main": {"copies": 1, "proven_no_contribution": 1, "contributed": 0, "undetermined": 0},
                "extra": {"copies": 4, "proven_no_contribution": 3, "contributed": 1, "undetermined": 0},
            },
            "main_no_contribution": 1,
        }
        routes = [
            # 901 is a dead Link terminal (like solo I:P): own route must NOT grant self-immunity
            {"status": "present", "kind": "link_summon", "card_id": 901, "materials": [101]},
            # 902 is a dead Xyz stepping stone into contributing 910 (like Zeus overlay)
            {"status": "present", "kind": "xyz_summon", "card_id": 902, "materials": [101]},
            {"status": "present", "kind": "xyz_summon", "card_id": 910, "materials": [902]},
            # 903 appears in a generic Main+Extra union route -> must NOT rescue dead Extra 903
            {"status": "present", "kind": "link_summon", "card_id": 903, "materials": [101]},
            {"status": "present", "kind": "fusion_summon", "card_id": 910, "materials": [101, 903]},
        ]
        credit_route_materials(ledger, routes)
        self.assertEqual(ledger["cards"]["extra:901"]["status"], "proven_no_contribution")
        self.assertEqual(ledger["cards"]["extra:902"]["status"], "contributed")
        self.assertEqual(ledger["cards"]["extra:903"]["status"], "proven_no_contribution")
        self.assertEqual(ledger["cards"]["main:101"]["status"], "contributed")
        self.assertEqual(ledger["zones"]["extra"]["proven_no_contribution"], 2)


if __name__ == "__main__":
    unittest.main()
