import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = REPO_ROOT / "configs" / "formal-training-2207-2210-v1.json"
PREFLIGHT_SCRIPT = REPO_ROOT / "scripts" / "colab_formal_training_preflight.py"
COURSE_SCRIPT = REPO_ROOT / "scripts" / "local_foundation_course.py"


def _load_course_module():
    spec = importlib.util.spec_from_file_location("local_foundation_course", COURSE_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FormalTrainingReadinessTests(unittest.TestCase):
    def test_formal_training_config_encodes_user_decisions(self):
        cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        self.assertEqual(cfg["schema_version"], 1)
        self.assertEqual(cfg["config_id"], "formal-training-2207-2210-v1")
        self.assertIs(cfg["formal_training_authorized_now"], False)
        self.assertEqual(cfg["cb_scoring_version"], "common_fork_own_resources_v2")

        for period, effective, cutoff, section in (
            ("2022-07", "2022-07-01", "2022-09-30", "2022.7"),
            ("2022-10", "2022-10-01", "2022-12-31", "2022.10"),
        ):
            entry = cfg["active_periods"][period]
            self.assertEqual(entry["banlist_effective"], effective)
            self.assertEqual(entry["release_cutoff"], cutoff)
            self.assertEqual(entry["banlist_section"], section)
            self.assertEqual(entry["bo1_opponents"]["source"], "ygopro_existing_bots")
            self.assertEqual(entry["bo3_opponents"]["source"], "ygopro_existing_bots")
            self.assertIs(entry["bo3_opponents"]["self_play_mix_allowed"], True)

        p2610 = cfg["deferred_periods"]["2026-10"]
        self.assertEqual(p2610["status"], "deferred_until_local_catalog_update")
        self.assertEqual(p2610["theme_selection"], "model_autonomous")
        self.assertEqual(p2610["main_03_reference_status"], "deprecated")

        self.assertEqual(cfg["compute_targets"]["primary"]["platform"], "google_colab")
        self.assertEqual(cfg["compute_targets"]["primary"]["checkpoint_storage"], "google_drive")
        self.assertEqual(cfg["compute_targets"]["overflow"]["platform"], "ssh_cloud_gpu")

    def test_preflight_cli_passes_read_only_on_cpu_host(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "preflight.json"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(PREFLIGHT_SCRIPT),
                    "--config",
                    str(CONFIG_PATH),
                    "--repo-root",
                    str(REPO_ROOT),
                    "--output",
                    str(out_file),
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            report = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertIs(report["ok"], True)
            self.assertIs(report["formal_training_authorized_now"], False)
            self.assertEqual(report["cb_scoring_version"], "common_fork_own_resources_v2")
            self.assertEqual(report["active_periods"], ["2022-07", "2022-10"])
            self.assertEqual(report["deferred_periods"], {"2026-10": "deferred_until_local_catalog_update"})

    def test_resolve_course_period_environment_prefers_non_symlink_native_artifacts(self):
        course_mod = _load_course_module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            native = root / "native"
            resources = root / "resources"
            cards = native / "engine-src/database/locales/zh-CN/cards.cdb"
            banlist = native / "engine-src/client/lflist.conf"
            rel_src = resources / "source/.cache/training-prep-20261027/environments/2022-07/releases.json"
            cards.parent.mkdir(parents=True)
            banlist.parent.mkdir(parents=True)
            rel_src.parent.mkdir(parents=True)

            cards_bytes = b"sqlite-cards-stub"
            banlist_bytes = b"!2022.7\n1000 1\n"
            rel_bytes = b'{"schema_version": 1, "period_id": "2022-07"}\n'
            cards.write_bytes(cards_bytes)
            banlist.write_bytes(banlist_bytes)
            rel_src.write_bytes(rel_bytes)

            foundation_env = {
                "release_cutoff": "2022-09-30",
                "banlist_effective": "2022-07-01",
                "banlist_section": "2022.7",
                "catalog": {
                    "path": "/nonexistent/symlink/cards.cdb",
                    "sha256": hashlib.sha256(cards_bytes).hexdigest(),
                    "source": "test",
                },
                "releases": {
                    "path": "/nonexistent/symlink/releases.json",
                    "sha256": hashlib.sha256(rel_bytes).hexdigest(),
                    "source": "test",
                },
                "banlist": {
                    "path": "/nonexistent/symlink/lflist.conf",
                    "sha256": hashlib.sha256(banlist_bytes).hexdigest(),
                    "source": "test",
                },
            }

            resolved_env, workspace = course_mod.resolve_course_period_environment(
                foundation_env, resources, native
            )
            self.assertEqual(workspace, native.resolve())
            self.assertEqual(
                Path(resolved_env["catalog"]["path"]).as_posix(),
                "engine-src/database/locales/zh-CN/cards.cdb",
            )
            self.assertEqual(
                Path(resolved_env["banlist"]["path"]).as_posix(),
                "engine-src/client/lflist.conf",
            )
            self.assertEqual(resolved_env["releases"]["path"], "course-period-releases.json")
            self.assertEqual((native / "course-period-releases.json").read_bytes(), rel_bytes)

            # Reject differing staged release manifest or bad checksum cleanly.
            bad_env = json.loads(json.dumps(foundation_env))
            bad_env["releases"]["sha256"] = "0" * 64
            with self.assertRaises(RuntimeError):
                course_mod.resolve_course_period_environment(bad_env, resources, native)


if __name__ == "__main__":
    unittest.main()
