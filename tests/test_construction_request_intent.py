from contextlib import redirect_stdout
import io
import json
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ygo_kito.cli import main
from ygo_kito.construction_request_intent import interpret_construction_request
from ygo_kito.course_construction_request import course_construction_text, parse_construction_request
from ygo_kito.validation import ContractError


PLANT_REQUEST = (
    "按照最新环境构筑一套植物均卡组，我希望在尽可能不依赖一张特定卡片的情况下，"
    "单卡动或者伪一卡动的终场中包含小仙人掌封闭者以及至少两个其他阻抗"
)
ALIASES = {"小仙人掌封闭者": 31615285, "Cactus Bouncer": 31615285, "サボウ・クローザー": 31615285}


class ConstructionRequestIntentTests(unittest.TestCase):
    def interpret(self, text, **kwargs):
        return interpret_construction_request(text, card_aliases=ALIASES, **kwargs)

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
                self.assertEqual(result["unsupported_for_construction"], [])
                self.assertIsNone(result["formal_request"])
                bound = self.interpret(text, latest_environment={"period_id": "2022-07", "release_cutoff": "2022-09-30"})
                formal = bound["formal_request"]
                self.assertEqual((formal["period_id"], formal["theme"], formal["objective"]),
                                 ("2022-07", "plant", "satisfy_request"))
                self.assertEqual(formal["play_constraints"]["endboard"], bound["endboard"])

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
        self.assertEqual(result["formal_request"]["theme"], "plant")
        self.assertEqual(result["formal_request"]["play_constraints"]["endboard"], result["endboard"])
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
        self.assertEqual(json.loads(output.getvalue()), interpret_construction_request(
            PLANT_REQUEST, latest_environment=environment,
        ))

    def test_formal_defaults_still_produce_existing_course_receipt(self):
        for period in ("2022-07", "2022-10", "2026-10"):
            text = course_construction_text(period)
            self.assertEqual(self.interpret(text)["formal_request"],
                             parse_construction_request(text))

    def test_missing_or_ambiguous_card_identity_stays_unresolved(self):
        request = "Build a Plant deck for 2207. The end board must include Cactus Bouncer."
        result = interpret_construction_request(
            request, card_aliases={"Cactus Bouncer": 31615285, "CACTUS BOUNCER": 17})
        self.assertIsNone(result["endboard"]["cards"][0]["card_id"])
        self.assertIn("endboard_card_identity", result["unresolved"])

    def test_negation_alternatives_and_unresolved_named_axis_never_compile_as_positive(self):
        for wording in (
            "Build a Plant deck based on Sky Striker for 2207. One-card starter.",
            "Build a Sunavalon Plant deck for 2207. One-card starter.",
            "Build a Blue-Eyes Dragon deck for 2207. One-card starter.",
            "2207環境でティアラメンツ以外のデッキを構築。1枚初動。",
            "Build a Plant deck for 2207. The end board must not have at least two interruptions.",
            "Build a Dragon deck for 2207. The end board needs exactly one interruption or exactly three interruptions.",
            "用2207组植物卡组，终场不要恰好两个阻抗。",
        ):
            with self.subTest(wording=wording):
                parsed = self.interpret(wording)
                self.assertIsNone(parsed["formal_request"])
                self.assertTrue(parsed["unresolved"] or parsed["unsupported_for_construction"])
                with self.assertRaises(ContractError):
                    parse_construction_request(wording)
        good = self.interpret("Build a deck based on Plant for 2207. One-card starter.")
        self.assertEqual(good["formal_request"]["theme"], "plant")
        for requested, theme in (("a Plant deck", "plant"), ("a deck", None)):
            named = interpret_construction_request(f"Build {requested} for 2207. The end board must include Dragon A.",
                                                   card_aliases={"Dragon A": 7})
            self.assertEqual(named["formal_request"]["theme"], theme)
            self.assertEqual(named["formal_request"]["play_constraints"]["endboard"]["cards"][0]["card_id"], 7)

    def test_cli_card_names_collapse_alternate_prints_but_keep_ambiguous_rules_unresolved(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "cards.cdb"
            with sqlite3.connect(path) as db:
                db.executescript("CREATE TABLE datas(id INTEGER, alias INTEGER, type INTEGER);"
                                 "CREATE TABLE texts(id INTEGER, name TEXT, desc TEXT);")
                db.executemany("INSERT INTO datas VALUES(?,?,1)", [(1,0), (2,1), (3,0), (4,3)])
                db.executemany("INSERT INTO texts VALUES(?,?,?)", [(1,"Plant A","same"),(2,"Plant A","same"),
                                                                    (3,"Dragon B","first"),(4,"Dragon B","other")])
            for name, expected in (("Plant A", 1), ("Dragon B", None)):
                with self.subTest(name=name):
                    output = io.StringIO()
                    with redirect_stdout(output):
                        result = main(["construction-interpret", "--request",
                                       f"Build a deck for 2207. The end board must include {name}.",
                                       "--cards-db", str(path)])
                    self.assertEqual(result, 0)
                    self.assertEqual(json.loads(output.getvalue())["endboard"]["cards"][0]["card_id"], expected)


class CourseConstructionRequestTests(unittest.TestCase):
    def test_course_request_parses_paraphrases_with_no_period_to_theme_lookup(self):
        examples = (
            ("给我组一套能参赛的珠泪哀歌，按２０２２．７的禁限卡表来。", "2022-07", "tearlaments"),
            ("用22年10月的OCG环境构筑珠泪，我想拿去打比赛。", "2022-10", "tearlaments"),
            ("用 26 年 10 月 OCG 的卡池，卡组有竞争力就好，主题随你。", "2026-10", None),
            ("请在2610环境下构筑一套卡组，我想拿去比赛。", "2026-10", None),
            ("请用2207卡池做一套有竞争力的卡组，主题不限。", "2022-07", None),
        )
        for text, period, theme in examples:
            with self.subTest(text=text):
                self.assertEqual(parse_construction_request(text, expected_period=period),
                    {"text": text, "period_id": period, "theme": theme, "objective": "competitive"})

    def test_course_request_reports_incompatible_or_unsupported_intent(self):
        examples = (
            ("2207或2210随便，组一套可以参赛的珠泪。", "one supported period"),
            ("请给我一个能打比赛的珠泪构筑。", "one supported period"),
            ("用2207禁限卡表组珠泪，只打娱乐，不追求竞技强度。", "affirmative competitive goal"),
            ("用2207组珠泪或神碑，要有竞争力。", "unsupported or conflicting theme"),
            ("用2610的环境，主题：黄金国，能参赛。", "unsupported or conflicting theme"),
            ("请构筑2610环境下的银河眼卡组，要有竞技实力。", "unsupported named theme"),
            ("请构筑2610环境下的银河眼竞技卡组。", "unsupported named theme"),
            ("不要构筑2207环境下的珠泪卡组，我希望它具备竞技实力。", "declines building a deck"),
            ("用2207环境组竞技珠泪，然后进入CB推理。", "another unsupported operation"),
            ("用2207组一套能参赛的珠泪，至少12张珠泪卡。", "card-count requirements"),
        )
        for text, reason in examples:
            with self.subTest(text=text), self.assertRaisesRegex(ContractError, reason):
                parse_construction_request(text)
        with self.assertRaisesRegex(ContractError, "differs from the loaded period"):
            parse_construction_request(course_construction_text("2022-10"), expected_period="2022-07")

    def test_course_request_parses_english_and_japanese_fixed_and_autonomous_requests(self):
        examples = (
            ("Build a competitive Tearlaments deck for the July 2022 OCG format.", "2022-07", "tearlaments"),
            ("Please make a tournament-ready Tearlaments deck using the Oct. 2022 banlist.", "2022-10", "tearlaments"),
            ("Build me a deck for the October 2026 format. It should be competitive.", "2026-10", None),
            ("2022年7月OCG環境でティアラメンツの大会向けデッキを構築してください。", "2022-07", "tearlaments"),
            ("2210のレギュレーションで競技向けのティアラメンツデッキを組んでください。", "2022-10", "tearlaments"),
            ("2026年10月のOCG環境で、大会で使えるデッキを組んでください。テーマはお任せします。", "2026-10", None),
            ("2610で競技性のあるデッキを組んでください。", "2026-10", None),
        )
        for text, period, theme in examples:
            with self.subTest(text=text):
                self.assertEqual(parse_construction_request(text, expected_period=period),
                    {"text": text, "period_id": period, "theme": theme, "objective": "competitive"})

    def test_course_request_keeps_english_and_japanese_request_boundaries(self):
        examples = (
            ("Build a competitive Sky Striker deck for October 2026.", "unsupported named theme"),
            ("Don't build a competitive Tearlaments deck for July 2022.", "declines building"),
            ("Build a non-competitive Tearlaments deck for July 2022.", "affirmative competitive goal"),
            ("Build a competitive deck for October 2026, then run CB.", "another unsupported operation"),
            ("2026年10月環境で銀河眼の競技向けデッキを組んでください。", "unsupported named theme"),
            ("2022年7月環境の競技向けティアラメンツデッキは組まないでください。", "declines building"),
            ("2022年7月環境のデッキを作成してください。競技向けは不要です。", "affirmative competitive goal"),
            ("2022年7月環境の競技デッキをティアラメンツ抜きで作成してください。", "unsupported or conflicting theme"),
        )
        for text, reason in examples:
            with self.subTest(text=text), self.assertRaisesRegex(ContractError, reason):
                parse_construction_request(text)
