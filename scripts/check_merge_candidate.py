"""Explicit CPU merge checks; never discover the native fault experiments.

Run from a full source checkout with its existing CPU Python environment. This
allowlist tests local contracts/composition, not native correctness or providers.
"""
import argparse
from collections import Counter
import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/"src"), str(ROOT/"axis_cognition"/"src"), str(ROOT/"axis_cognition"/"tests")]
MODULES=(
    "tests.test_intent_model","tests.test_construction_model","tests.test_construction_binding",
    "tests.test_construction_logic","tests.test_construction_cli","tests.test_build_intent",
    "tests.test_construction_request_intent", "tests.test_construction_play_constraints",
    "tests.test_build_contracts","tests.test_build_semantics","tests.test_catalog_discovery",
    "tests.test_combined_goals","tests.test_cli","tests.test_agent_contract",
    "tests.test_model_group_invariants","tests.test_training_checkpoint_contract",
    "tests.test_agent_tools","tests.test_construction_service","tests.test_integration_startup",
    "tests.test_training_handoff",
    "tests.test_agent_lifecycle","tests.test_construction_scenarios","tests.test_deck_intake",
    "tests.test_device_execution","tests.test_training_execution_limits","tests.test_coordinator_supervision",
    "tests.test_training_input","tests.test_deployment_prepare","tests.test_training_plan",
    "tests.test_historical_listing","tests.test_external_policy_bridge",
    "tests.test_period_runtime","tests.test_period_host","tests.test_semantic_solver",
    "tests.test_duel_model", "tests.test_duel_baseline", "tests.test_duel_response",
    "tests.test_duel_live_extensions", "tests.test_lora","tests.test_coordinator_model","tests.test_group_runner",
    "tests.test_merge_candidate_context","tests.test_coordinator",
    "tests.test_group_initialization","tests.test_group_initialization_host","tests.test_bot_deployment",
    "tests.test_bot_build_audit","tests.test_windbot_room","tests.test_windbot_projection",
    "tests.test_bot_overlay","tests.test_bot_qualification","tests.test_public_history_privacy",
    "tests.test_implementation_identity",
    "tests.test_training_scenarios", "tests.test_training_pilot", "tests.test_user_deck_dataset",
    "tests.test_autonomous_construction", "tests.test_match_runner", "tests.test_course_game_adapter",
    "tests.test_course_models", "tests.test_course_feedback", "tests.test_scenario_course",
    "tests.test_scenario_course_host",
    "tests.test_model_opponents", "tests.test_model_match_host", "tests.test_selfplay_series",
    "tests.test_cpu_takeover_routes", "tests.test_mycard_staging", "tests.test_takeover_readiness",
    "tests.test_scenario_storage",
    "tests.test_model_progress", "tests.test_storage_envelope", "tests.test_data_storage",
    "tests.test_course_storage_envelope",
    "tests.test_effect_construction_integration",
    "tests.test_published_construction", "tests.test_basic_cb_duel_integration", "tests.test_cross_window_adapters",
    "tests.test_duel_runtime_interfaces",
    "tests.test_coordinator_joint", "tests.test_coordinator_shared_adapters.ScopedLoraTests",
    "tests.test_coordinator_control.ScopedNetworkTests.test_fitted_ranker_drives_the_course_and_reloads_bound_execution_receipts",
    "tests.test_coordinator_control.LedgerFixture.test_context_probe_is_read_only_and_mandatory_rebuild_bypasses_scoring",
    "tests.test_coordinator_control.LedgerFixture.test_pending_job_can_be_rebound_before_lease_and_only_new_cycle_collects_it",
    "tests.test_coordinator_work",
    "tests.test_design_supervisor", "tests.test_live_supervisor_guard",
    "tests.test_basic_cb_probe_budget", "tests.test_basic_cb_endpoints",
    "tests.test_cb_chain_regressions",
    "tests.test_cb_controlled_context",
    "tests.test_cb_controlled_native_setup",
    "tests.test_construction_progress", "tests.test_basic_cb_scope",
    "tests.test_construction_edit_trace",
    "tests.test_course_admission_loop",
    "tests.test_course_admission_policy",
    "tests.test_course_mechanism_inputs",
    "tests.test_cpu_course_launch",
    "tests.test_course_cuda_migration",
    "tests.test_current_goal_comparison_contracts",
    "tests.test_duel_effect_limits",
    "tests.test_duel_planning",
    "tests.test_forecast_twenty_fifty",
    "tests.test_mechanism_records_recall",
    "tests.test_effect_block_dictionary",
    "tests.test_card_library_repairs",
    "tests.test_observed_bot_source_review",
    "tests.test_rule_references",
    "tests.test_training_admission",
    "tests.test_multifactor_structure",
    "tests.test_multifactor_synthetic",
    "tests.test_multifactor_real_effects",
    "tests.test_multifactor_candidates", "tests.test_order12_fixed_allocation",
    "tests.test_multifactor_workflow_v3.WorkflowTests.test_member_probabilities_drive_threshold_and_order_across_records",
    "tests.test_multifactor_units",
    "tests.test_multifactor_adapters",
    "tests.test_multifactor_adapter_transactions",
    "tests.test_restore_compatibility",
    "tests.test_optimization_20261031",
    "tests.test_construction_layers",
    "tests.test_construction_relations",
    "tests.test_construction_layer_flow",
    "tests.test_construction_functional_quality",
    "tests.test_construction_functional_flow",
    "tests.test_construction_theme",
    "tests.test_construction_entrypoints",
    "tests.test_construction_inventory",
    "tests.test_construction_native",
    "tests.test_construction_unification",
    "tests.test_construction_selection",
    "tests.test_construction_workflow",
    "tests.test_construction_text_completion",
    "tests.test_construction_static_entries",
    "tests.test_construction_runtime_processing",
    "tests.test_construction_condition_selection",
    "tests.test_construction_calculation_resume",
    "tests.test_construction_recognition",
    "tests.test_construction_summon_scoring",
    "tests.test_construction_feedback_boundary",
    "tests.test_construction_interruption_bonus",
    "test_exact_axis_assignment", "test_replay_source_groups", "test_blind_evaluation",
    "test_v14_cognition_capabilities.V14CognitionCapabilitiesTests.test_order08_exact_iou_tie_breaking_counterexample_and_random_matrices",
)
DP_HEAD="a7085e23a74fb04bff571c1c679e0097dd1ae430"
DP_HASHES={"src/ygo_kito/native.py":"0a2f40c99e3e14bb1eb0446c89c8b80175cd6f1893c8207ee8496deb6725139e",
           "src/ygo_kito/native_response_guard.py":"685846435d4f951324f36a04ff49ea67c4d70c2d4b2c974963e12a4a9e8df64b"}
# Reviewed 2026-10-30: exact conditional-CB hand validation/setup from da1dd3a.
# ABI declarations, callbacks and response guard retain the pinned DP behavior.
REVIEWED_CONDITIONAL_CB_SHA256="5dadff3c9cff016274ce9c9729ad6b66a51b9baa92e615940242a6f12f845943"
LIMIT_READ='limits = banlist_limits(self.sources / "client/lflist.conf")'
LIMIT_HOOK=('    def _deck_limits(self):\n'
            '        """Host period adapters may select a separately checked historical section."""\n'
            '        return banlist_limits(self.sources / "client/lflist.conf")\n\n')


def checkout_context(root):
    root=Path(root).resolve()
    try:
        top=subprocess.check_output(["git","rev-parse","--show-toplevel"],cwd=root,text=True,stderr=subprocess.DEVNULL).strip()
        if Path(top).resolve()==root:
            head=subprocess.check_output(["git","rev-parse","HEAD"],cwd=root,text=True).strip()
            return {"checkout_kind":"git","tested_head":head,"source_archive_commit":None}
    except (OSError,subprocess.SubprocessError):
        pass
    from scripts.deployment_prepare import verify_source_tree
    manifest=verify_source_tree(root)
    return {"checkout_kind":"source_archive","tested_head":None,"source_archive_commit":manifest["source_commit"]}


def approved_period_hook(original):
    source=original.decode("utf-8")
    target='    def validate_deck(self, deck):\n'
    if source.count(LIMIT_READ)!=2 or source.count(target)!=1:
        raise SystemExit("DP native baseline differs from the reviewed hook patch")
    return source.replace(LIMIT_READ,'limits = self._deck_limits()').replace(target,LIMIT_HOOK+target).encode("utf-8")


def matches_pinned_native_hook(current):
    """The only accepted extension must reverse exactly to the pinned DP bytes."""
    if hashlib.sha256(current).hexdigest()==DP_HASHES["src/ygo_kito/native.py"]:
        return False  # Original bytes are separately identified, not an extension.
    source=current.decode("utf-8")
    call='limits = self._deck_limits()'
    if source.count(call)!=2 or source.count(LIMIT_HOOK)!=1:
        return False
    original=source.replace(LIMIT_HOOK,"").replace(call,LIMIT_READ).encode("utf-8")
    return hashlib.sha256(original).hexdigest()==DP_HASHES["src/ygo_kito/native.py"]


def audit_native_pair(root,context):
    pair={}
    for name,expected_sha in DP_HASHES.items():
        current=(Path(root)/name).read_bytes()
        sha=hashlib.sha256(current).hexdigest()
        if context["checkout_kind"]=="git":
            original=subprocess.check_output(["git","show",DP_HEAD+":"+name],cwd=root)
            if hashlib.sha256(original).hexdigest()!=expected_sha:
                raise SystemExit("DP native/guard baseline differs from its pinned SHA256")
            approved=approved_period_hook(original) if name.endswith("/native.py") else original
            matches_dp,reviewed=original==current,approved==current
        else:
            matches_dp=None  # A source archive has no local Git commit evidence.
            reviewed=matches_pinned_native_hook(current) if name.endswith("/native.py") else False
        conditional=(name=="src/ygo_kito/native.py" and sha==REVIEWED_CONDITIONAL_CB_SHA256)
        pair[name]={"sha256":sha,"dp_baseline_sha256":expected_sha,"matches_dp_commit":matches_dp,
                    "matches_pinned_dp_sha256":sha==expected_sha,"matches_reviewed_period_hook":reviewed,"matches_reviewed_conditional_cb":conditional,
                    "comparison_source":"git-show-pinned-commit" if context["checkout_kind"]=="git" else "pinned-dp-sha256-without-git"}
        if not (sha==expected_sha or reviewed or conditional):
            raise SystemExit("DP binding/guard or explicitly reviewed native extension differs; review before running")
    return pair


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=ROOT/".cache/merge-check")
    args=parser.parse_args()
    args.output=args.output.resolve()
    args.output.mkdir(parents=True,exist_ok=True)
    # Several older contract fixtures intentionally use repository-relative
    # configuration paths. Make invocation independent of the caller's cwd.
    os.chdir(ROOT)
    try:
        import torch
        import numpy
        import scipy
    except ModuleNotFoundError as error:
        raise SystemExit("Required CPU test dependency missing: "+str(error)) from error
    if torch.version.cuda is not None or torch.version.hip is not None:
        raise SystemExit("This check requires the CPU-only PyTorch build")
    dependencies={"python":platform.python_version(),"torch":torch.__version__,"numpy":numpy.__version__,"scipy":scipy.__version__}
    context=checkout_context(ROOT)
    native_pair=audit_native_pair(ROOT,context)
    source=hashlib.sha256()
    for path in sorted((ROOT/"src/ygo_kito").glob("*.py")):
        source.update(path.name.encode()+b"\0"+hashlib.sha256(path.read_bytes()).digest())
    started=datetime.datetime.now(datetime.timezone.utc).isoformat()
    suite=unittest.defaultTestLoader.loadTestsFromNames(MODULES)
    log_path=args.output/"tests.log"
    before=time.monotonic();cpu_before=time.process_time()
    with log_path.open("w",encoding="utf-8",buffering=1) as stream:
        result=unittest.TextTestRunner(stream=stream,verbosity=2).run(suite)
    elapsed=time.monotonic()-before
    resources={"test_wall_seconds":elapsed,"process_cpu_seconds":time.process_time()-cpu_before,
        "process_peak_rss_bytes":None,"gpu_memory_bytes":None,"game_samples_per_second":None,
        "scope":"test runner parent process; subprocess CPU/RSS not aggregated; no game throughput measured"}
    try:
        import resource
        peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        resources["process_peak_rss_bytes"]=peak if sys.platform=="darwin" else peak*1024
    except ImportError:
        pass
    raw=log_path.read_text(encoding="utf-8")
    by_module=Counter()
    for line in raw.splitlines():
        if line.startswith("test_") and " (" in line:
            test_id=line.partition(" (")[2].partition(")")[0]
            by_module[test_id.removeprefix("tests.").split(".")[0]]+=1
    success=result.wasSuccessful() and not result.skipped
    from scripts.deployment_prepare import selected_dirty
    source_clean=context["checkout_kind"]=="source_archive" or not selected_dirty(ROOT)
    receipt={"started_utc":started,**context,"selected_source_clean":source_clean,
        "implementation_sha256":source.hexdigest(),"tests_run":result.testsRun,"failures":len(result.failures),
        "errors":len(result.errors),"skipped":len(result.skipped),"success":success,
        "dependencies":dependencies,"skipped_tests":[{"test":str(test),"reason":reason} for test,reason in result.skipped],
        "resources":resources,
        "elapsed_seconds":elapsed,"by_module":dict(by_module),"dp_native_pair":native_pair,
        "excluded_modules":["tests.test_native_response_buffer","integration_tests"],
        "exclusion_reason":"This explicit CPU allowlist performs no native calls. Ordinary native tests are checked separately; fault reproduction and unscreened discovery remain excluded.",
        "evidence_scope":"local CPU contracts and explicitly synthetic model/composition tests",
        "native_executed":False,"external_provider_verified":False,"ci_verified":False}
    (args.output/"results.json").write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(receipt,ensure_ascii=False))
    return 0 if success else 1


if __name__=="__main__":
    raise SystemExit(main())
