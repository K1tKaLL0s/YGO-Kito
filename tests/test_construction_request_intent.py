from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ygo_kito.cli import main
from ygo_kito.coordinator_model import CoordinatorTrainer
from ygo_kito.course_construction_request import course_construction_text
from ygo_kito.validation import ContractError


PLANT_REQUEST = (
    "按照最新环境构筑一套植物均卡组，我希望在尽可能不依赖一张特定卡片的情况下，"
    "单卡动或者伪一卡动的终场中包含小仙人掌封闭者以及至少两个其他阻抗"
)
ALIASES = {"小仙人掌封闭者": 31615285, "Cactus Bouncer": 31615285, "サボウ・クローザー": 31615285}


class ConstructionRequestIntentTests(unittest.TestCase):
    def interpret(self, text, **kwargs):
        return CoordinatorTrainer.interpret_construction_request(text, card_aliases=ALIASES, **kwargs)

    def test_plant_task_preserves_independent_requirements_in_three_languages(self):
        examples = (
            (PLANT_REQUEST, "小仙人掌封闭者"),
            ("Build a Plant pile for the latest OCG format. Minimize dependence on any one specific card. "
             "Either a one-card or a pseudo-one-card starter is fine. "
             "The end board must include Cactus Bouncer and at least two other interruptions.", "Cactus Bouncer"),
            ("最新のOCG環境で植物族グッドスタッフを組んでください。できるだけ特定の1枚に依存せず、"
             "1枚初動または準1枚初動で、最終盤面にはサボウ・クローザーと、それとは別に2つ以上の妨害を"
             "用意してください。", "サボウ・クローザー"),
        )
        for text, name in examples:
            with self.subTest(name=name):
                result = self.interpret(text)
                self.assertEqual(result["text"], text)
                self.assertEqual(result["environment"]["mode"], "latest")
                self.assertIsNone(result["environment"]["period_id"])
                self.assertEqual(result["themes"], [{"kind": "race", "name": "植物族"}])
                self.assertEqual(result["opening"]["relation"], "any_of")
                self.assertEqual(result["opening"]["modes"], ["one_card", "pseudo_one_card"])
                self.assertEqual(result["single_card_dependency"]["strength"], "preference")
                card, = result["endboard"]["cards"]
                self.assertEqual((card["name"], card["card_id"], card["strength"]), (name, 31615285, "required"))
                interruption, = result["endboard"]["interruptions"]
                self.assertEqual((interruption["comparison"], interruption["count"], interruption["scope"]),
                                 ("at_least", 2, "other"))
                self.assertEqual(interruption["excluding_card"], name)
                self.assertTrue(card["require_active_effect"])
                self.assertIn(interruption["source"], text)
                self.assertEqual(result["unresolved"], ["environment"])
                self.assertEqual(result["unsupported_for_construction"],
                                 ["theme", "opening", "single_card_dependency", "endboard"])
                self.assertIsNone(result["formal_request"])

    def test_counts_opening_and_card_polarity_are_independent(self):
        examples = (
            ("按2610构筑植物均。只接受单卡动，终场必须有小仙人掌封闭者和恰好一个其他阻抗。"
             "允许依赖同一张特定初动。", "2026-10", "one_card", "required", "exactly", 1, "other"),
            ("Build a Plant deck for 2207. Only pseudo-one-card starters. Require Cactus Bouncer on the end board "
             "and at least two interruptions total, including its lock.",
             "2022-07", "pseudo_one_card", "required", "at_least", 2, "total"),
            ("2026年10月の植物族デッキ。準1枚初動のみ。最終盤面にサボウ・クローザーはできれば入れたい。"
             "妨害は合計でちょうど3つ必要。", "2026-10", "pseudo_one_card", "preferred", "exactly", 3, "total"),
            ("最新环境构筑植物均。单卡动即可，终场不要放小仙人掌封闭者，阻抗总数至少三个。",
             None, "one_card", "excluded", "at_least", 3, "total"),
        )
        for text, period, mode, strength, comparison, count, scope in examples:
            with self.subTest(text=text):
                result = self.interpret(text)
                self.assertEqual(result["environment"]["period_id"], period)
                self.assertEqual(result["opening"]["modes"], [mode])
                self.assertIsNone(result["single_card_dependency"])
                card, = result["endboard"]["cards"]
                self.assertEqual(card["strength"], strength)
                condition, = result["endboard"]["interruptions"]
                self.assertEqual((condition["comparison"], condition["count"], condition["scope"]),
                                 (comparison, count, scope))

    def test_latest_binds_only_to_host_context_and_does_not_discard_alternatives(self):
        environment = {"period_id": "2026-10", "release_cutoff": "2026-11-01", "banlist_section": "2026.10"}
        result = self.interpret(PLANT_REQUEST, latest_environment=environment)
        self.assertEqual(result["environment"]["release_cutoff"], "2026-11-01")
        self.assertEqual(result["environment"]["banlist_section"], "2026.10")
        self.assertEqual(result["unresolved"], [])
        self.assertIsNone(result["formal_request"])
        alternatives = self.interpret("2207或最新环境都可以，构筑植物均。", latest_environment=environment)
        self.assertEqual(alternatives["environment"]["alternatives"], ["2022-07", "latest"])
        self.assertEqual(alternatives["environment"]["mode"], "alternatives")
        self.assertIsNone(alternatives["environment"]["period_id"])
        with self.assertRaises(ContractError):
            self.interpret(PLANT_REQUEST, latest_environment={"period_id": "2026-10"})
        with self.assertRaises(ContractError):
            self.interpret(PLANT_REQUEST, latest_environment=dict(environment, banlist_section=2610))

    def test_cli_binds_latest_environment_from_period_context(self):
        environment = {"period_id": "2026-10", "release_cutoff": "2026-11-01",
                       "banlist_section": "2026.10", "catalog_sha256": "a" * 64}
        with TemporaryDirectory() as directory:
            context_path = Path(directory) / "period-context.json"
            context_path.write_text(json.dumps(environment), encoding="utf-8")
            output = io.StringIO()
            with redirect_stdout(output):
                status = main(["construction-interpret", "--request", PLANT_REQUEST,
                               "--latest-environment", str(context_path)])
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(output.getvalue()), CoordinatorTrainer.interpret_construction_request(
            PLANT_REQUEST, latest_environment=environment,
        ))

    def test_formal_defaults_still_produce_existing_course_receipt(self):
        for period in ("2022-07", "2022-10", "2026-10"):
            text = course_construction_text(period)
            self.assertEqual(self.interpret(text)["formal_request"],
                             CoordinatorTrainer.parse_construction_request(text))

    def test_missing_or_ambiguous_card_identity_stays_unresolved(self):
        request = "Build a Plant deck for 2207. The end board must include Cactus Bouncer."
        result = CoordinatorTrainer.interpret_construction_request(
            request, card_aliases={"Cactus Bouncer": 31615285, "CACTUS BOUNCER": 17})
        self.assertIsNone(result["endboard"]["cards"][0]["card_id"])
        self.assertIn("endboard_card_identity", result["unresolved"])
