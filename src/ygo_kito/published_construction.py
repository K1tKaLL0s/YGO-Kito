"""Host-owned construction and cognition release used by coordinator and duel."""

from collections import Counter
from pathlib import Path
from functools import cached_property
from hashlib import file_digest
import re

from .build_contracts import BuildTask, DeckParts, digest
from .construction_progress import FUNCTIONAL_GATE_VERSION
from .validation import ContractError, fields, read_json


DEFAULT_RELEASE = Path(__file__).resolve().parents[2] / "configs/gemini-2207-release.json"


class PublishedConstruction:
    def __init__(self, manifest, standalone, recognition, deck):
        self.manifest = manifest
        self.standalone = standalone
        self.recognition = recognition
        self.deck = deck
        self.assets = standalone.assets
        from .axis_cognition import DuelCBShadowAdapter
        self.duel_adapter = DuelCBShadowAdapter.from_runtime(recognition.runtime)

    @classmethod
    def load(cls, manifest_path, artifact_root, native_root, device):
        from .construction_recognition import AxisCognitionRecognitionProvider
        from .construction_standalone_training import StandaloneConstructionTrainer
        from .duel_model import parameter_digest
        from .period_runtime import PeriodBuildAssets

        config = fields(read_json(Path(manifest_path)), {
            "weights", "axis_release", "effect_blocks", "period_workspace", "period", "release_id",
            "deck", "reference_id", "build_models", "deck_sha256", "task_sha256",
            "axis_metadata_sha256", "effect_blocks_sha256"})
        root = Path(artifact_root)
        for path, key in ((root / config["axis_release"] / "release_metadata.json", "axis_metadata_sha256"),
                          (root / config["effect_blocks"], "effect_blocks_sha256")):
            with path.open("rb") as stream:
                if file_digest(stream, "sha256").hexdigest() != config[key]:
                    raise ContractError(f"published resource differs: {key}")
        workspace = root / config["period_workspace"]
        environment = read_json(workspace / "environment.json")
        environment = environment.get("environment", environment)
        assets = PeriodBuildAssets(native_root, config["period"], environment, workspace)
        recognition = AxisCognitionRecognitionProvider.from_release_dir(
            root / config["axis_release"], cards_cdb=workspace / environment["catalog"]["path"],
            effect_blocks_db=root / config["effect_blocks"], lflist_path=workspace / environment["banlist"]["path"],
            device=device, banlist_section=environment["banlist_section"])
        if recognition.release_id != config["release_id"]:
            raise ContractError("configured cognition release differs from its manifest")
        standalone = StandaloneConstructionTrainer.load_portable_weights(
            root / config["weights"], assets, device=device, recognition_provider=recognition)
        deck = DeckParts.from_dict(read_json(root / config["deck"]))
        hashes = {role: parameter_digest(model) for role, model in standalone.trainer.models.items()}
        if (standalone.task.sha256 != config["task_sha256"] or hashes != config["build_models"]
                or digest(deck.to_dict()) != config["deck_sha256"]):
            raise ContractError("published construction task, deck or weight identity differs")
        return cls(config, standalone, recognition, deck)

    @cached_property
    def construction_components(self):
        return self.standalone._build_cycle_components(self.standalone.task, self.assets)

    def reassess(self):
        return self.standalone.reassess_published_deck(
            self.deck, reference_id=self.manifest["reference_id"], candidate_version=1)

    def check_handoff(self, source):
        fields(source, {"schema", "task", "deck", "construction_gate", "build_models",
                        "scoring_profile", "recognition_mode", "recognition_release"})
        task = BuildTask.from_dict(source["task"])
        deck = DeckParts.from_dict(source["deck"])
        gate = source["construction_gate"]
        if (source["schema"] != "construction-handoff-v1" or task.sha256 != self.standalone.task.sha256
                or source["build_models"] != self.manifest["build_models"]
                or source["scoring_profile"] != self.standalone.scoring_profile
                or source["recognition_mode"] != self.standalone.recognition_mode
                or source["recognition_release"] != self.recognition.release_id
                or not isinstance(gate, dict) or gate.get("version") != FUNCTIONAL_GATE_VERSION
                or gate.get("task_sha256") != task.sha256 or gate.get("deck_sha256") != digest(deck.to_dict())
                or type(gate.get("candidate_version")) is not int or gate["candidate_version"] < 1):
            raise ContractError("released candidate, Gate or downstream model binding differs")
        if gate.get("status") == "passed":
            quality = gate.get("quality_binding") or {}
            lines = gate.get("metrics") or []
            if (gate.get("evaluation_complete") is not True or gate.get("reasons") != []
                    or not quality.get("complete") or not lines or any(line.get("status") != "passed" for line in lines)
                    or not any(line.get("reference_id") == self.manifest["reference_id"]
                               and line.get("candidate_evaluation_id") == quality.get("evaluation_id") for line in lines)):
                raise ContractError("complete independent reference evaluation required for passed release Gate")
        self.assets.validate(task, deck)
        return task, deck

    def analyze_cards(self, counts, goal=None):
        return self.duel_adapter.analyze_shadow(
            {"accessible_cards": dict(counts)}, goal=goal,
            banlist_limits=self.recognition._banlist_limits(self.assets))

    @staticmethod
    def public_opponent_cards(observation):
        # Only the seat projection is accepted. Opponent facedown IDs never enter the query.
        return Counter(card.card_id for card in observation.cards
                         if card.visibility == "public" and card.card_id and card.owner == 1 - observation.observer)

    def analyze_observation(self, observation):
        counts = self.public_opponent_cards(observation)
        return {"release_id": self.recognition.release_id, "observer": observation.observer,
                "visible_opponent_cards": dict(counts),
                "analysis": self.analyze_cards(counts) if counts else None}

    def analyze_request(self, text, interpretation):
        formal = interpretation.get("formal_request")
        original = self.standalone.construction_request
        if (formal and original and
                {k: v for k, v in formal.items() if k != "text"} == {k: v for k, v in original.items() if k != "text"}):
            return {"basis": "published_candidate_for_request",
                    "analysis": self.analyze_cards(Counter(self.deck.main + self.deck.extra))}
        named = {}
        for code, row in self.assets.rows.items():
            name = row.get("name")
            if not name or name not in text:
                continue
            if name.isascii() and not re.search(r"(?<![0-9A-Za-z])" + re.escape(name) + r"(?![0-9A-Za-z])", text):
                continue
            named[code] = 1
        return {"basis": "named_cards_in_request", "card_ids": sorted(named),
                "analysis": self.analyze_cards(named) if named else None}

    def duel_plans(self, source, inference):
        from .duel_planning import plans_from_construction
        from .training_admission import verified_conditional_basic_cb

        task, deck = self.check_handoff(source)
        gate = source["construction_gate"]
        plans = ()
        if (gate.get("status") == "passed" and isinstance(inference, dict)
                and inference.get("construction_gate") == gate and inference.get("candidate_version") == gate["candidate_version"]
                and isinstance(inference.get("routes"), list) and 0 < len(inference["routes"]) <= 8
                and all(verified_conditional_basic_cb(task, deck, dict(inference, routes=[route]), assets=self.assets)
                        for route in inference["routes"])):
            plans = plans_from_construction(task, {"basic_cb": inference, "best": {"deck": deck.to_dict()},
                                            "task_goal_sha256": digest(task.goal)}, deck=deck)
        return task, deck, plans

    def duel_review(self, source, inference=None):
        from .proof_visibility import without_private_selection_key

        task, deck, plans = self.duel_plans(source, inference)
        gate = source["construction_gate"]
        cognition = self.analyze_cards(Counter(deck.main + deck.extra))
        return {"status": "ready" if plans else "waiting_evidence", "task_sha256": task.sha256,
                "deck_sha256": digest(deck.to_dict()), "environment_sha256": digest(task.environment),
                "candidate_version": gate["candidate_version"], "handoff_sha256": digest(source),
                "release_id": self.recognition.release_id, "build_models": source["build_models"],
                "cognition": cognition, "segments": len(plans), "plan_ids": [p.plan_id for p in plans],
                "inference_sha256": digest(without_private_selection_key(inference)) if inference is not None else None}
