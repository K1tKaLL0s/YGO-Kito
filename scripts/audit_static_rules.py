"""Library-wide static-rule audit and future-card intake gate.

Enumerates every Lua card script under the local engine (not a single period
pool), evaluates the scripts that the active period card database knows, and
reports scripts absent from the period DB as ``pending_period_db`` instead of
silently dropping them.  Every ``scope == "card"`` registration classified as
``unknown`` is clustered by its actual callback AST calls and mapped to either
an explicit mechanism allowlist entry or an ``open`` gap item in ``worklist``.

Usage (WSL):
  python scripts/audit_static_rules.py --period /path/to/period --out audit.json
"""
import argparse
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path
from time import perf_counter

from ygo_kito import construction_static_rules as csr
from ygo_kito.construction_inventory import InventoryDependencies
from ygo_kito.effect_lua import _text
from ygo_kito.effect_mechanisms import MechanismCatalog
from ygo_kito.period_runtime import PeriodBuildAssets

NATIVE = Path("/home/chaos/.local/share/ygo-kito/native")
DEFAULT_PERIOD = Path("/mnt/n/YGO-Kito/.cache/optimization-order-03-reference-reuse/v87/period")
DEFAULT_REG_CACHE = Path("/mnt/n/YGO-Kito/.cache/order03-feedback-20261123/reg-cache")
DEFAULT_OUT = Path("/mnt/n/YGO-Kito/.cache/order03-feedback-20261123/library-static-audit.json")

_CARD_SCRIPT_RE = re.compile(r"c(\d+)\.lua")

# Strictly mechanism-level allowlist for genuinely runtime-dynamic or
# non-static effects that must remain fail-closed (`unknown`, zero penalty).
# Never list card IDs, names, or themes here.
ALLOWLISTED_UNKNOWN_MECHANISMS = {
    "dynamic_effect_copy_or_invoke": (
        "Calls `:GetOperation` / `:CopyEffect` to invoke or copy another card's runtime effect; "
        "target semantics are determined dynamically at resolution, so keep fail-closed (`unknown`)."
    ),
    "missing_operation_callback_activated": (
        "Activatable registration has no static `operation` Lua callback (e.g., runtime-bound or dummy trigger); "
        "must remain fail-closed (`unknown`)."
    ),
    "dynamic_destroy_target_unresolvable": (
        "`Duel.Destroy` receives a runtime-computed variable without a static group/selection/handler producer; "
        "keep fail-closed (`unknown`)."
    ),
    "dynamic_hint_or_option_branch": (
        "Callback only executes runtime UI selection/hint or dynamic target-player redirection "
        "(`Duel.SelectOption` / `Duel.Hint` / `Duel.ChangeTargetPlayer` / `Duel.PayLPCost` / `Duel.Win`); "
        "keep fail-closed (`unknown`)."
    ),
    "dynamic_card_granted_effect": (
        "Grants an activated trigger/ignition `SetOperation` onto another card at runtime; "
        "keep fail-closed (`unknown`)."
    ),
}

_PRIMARY_DUEL_APIS = (
    "Duel.Destroy",
    "Duel.SwapControl",
    "Duel.GetControl",
    "Duel.DiscardHand",
    "Duel.DiscardDeck",
    "Duel.GetDecktopGroup",
    "Duel.SendtoExtraP",
    "Duel.SendtoHand",
    "Duel.SendtoGrave",
    "Duel.SendtoDeck",
    "Duel.SpecialSummon",
    "Duel.SpecialSummonStep",
    "Duel.Remove",
    "Duel.Release",
    "Duel.Draw",
    "Duel.ChangePosition",
    "Duel.NegateActivation",
    "Duel.NegateEffect",
    "Duel.NegateSummon",
    "Duel.NegateAttack",
    "Duel.SkipPhase",
    "Duel.SetLP",
    "Duel.PayLPCost",
    "Duel.Damage",
    "Duel.Recover",
    "Duel.Equip",
    "Duel.Overlay",
    "Duel.SSet",
    "Duel.MoveToField",
    "Duel.RegisterEffect",
    "Duel.ChainAttack",
    "Duel.MoveSequence",
    "Duel.SwapSequence",
    "Duel.ConfirmCards",
    "Duel.ChangeAttackTarget",
    "Duel.CalculateDamage",
    "Duel.ChangeTargetCard",
    "Duel.ReturnToField",
    "Duel.Win",
    "Duel.ChangeTargetPlayer",
    "Duel.SelectOption",
    "Duel.Hint",
    "Duel.GetFirstTarget",
    "Duel.GetMatchingGroup",
    "Duel.GetChainInfo",
)


def script_inventory(scripts_dir):
    """Enumerate all `c<id>.lua` card scripts currently on disk."""
    ids = {}
    for path in Path(scripts_dir).glob("c*.lua"):
        match = _CARD_SCRIPT_RE.fullmatch(path.name)
        if match:
            ids[int(match.group(1))] = path
    return ids


def _load_card_names(period_dir):
    cdb = Path(period_dir) / "cards.cdb"
    if not cdb.exists():
        return {}
    conn = sqlite3.connect(str(cdb))
    try:
        return {int(cid): name for cid, name in conn.execute("SELECT id, name FROM texts")}
    finally:
        conn.close()


def classify_unknown_registration(lua, rule, code, reason):
    """Inspect a single `scope=='card'` unknown registration's AST calls & mechanism bucket."""
    cbs = rule.get("callbacks") or {}
    if "operation" not in cbs:
        return (
            "no_operation_cb",
            "missing_operation_callback_activated",
            "allowlisted",
            [],
        )
    op_node, op_funcs = lua.registered_callback(cbs["operation"])
    if op_node is None:
        src = cbs["operation"]
        bucket = f"op_ast_none:{src.get('file', '?')}"
        return bucket, f"open:{bucket}", "open", []

    tgt_node, tgt_funcs = lua.registered_callback(cbs["target"]) if "target" in cbs else (None, {})
    all_funcs = {**tgt_funcs, **op_funcs}
    _, op_roots, calls = csr._collect_roots_and_calls(op_node, tgt_node, all_funcs)
    cnames = {cn for cn, _, _ in calls}
    op_text = "\n".join(_text(r) for r in op_roots)
    duel_calls = sorted(cn for cn in cnames if cn.startswith("Duel."))

    matched_api = next((api for api in _PRIMARY_DUEL_APIS if api in cnames), None)
    if matched_api is None:
        if any(cn.endswith(":GetOperation") or cn.endswith(":CopyEffect") for cn in cnames):
            matched_api = "method:GetOperation/CopyEffect"
        elif any(cn.endswith(":RegisterEffect") for cn in cnames):
            matched_api = "method:RegisterEffect"
        elif duel_calls:
            matched_api = duel_calls[0]
        else:
            other = sorted(cn.split(":")[-1] for cn in cnames if ":" in cn)
            matched_api = ("method:" + other[0]) if other else "<no_action_call>"

    # Map known runtime-dynamic mechanisms to explicit mechanism allowlist;
    # anything unexpected remains `open` for follow-up batch mechanism repair.
    if any(cn.endswith(":GetOperation") or cn.endswith(":CopyEffect") for cn in cnames):
        mechanism, status = "dynamic_effect_copy_or_invoke", "allowlisted"
    elif "Duel.Destroy" in cnames:
        mechanism, status = "dynamic_destroy_target_unresolvable", "allowlisted"
    elif (any(cn.endswith(":RegisterEffect") for cn in cnames)
          and "SetOperation(" in op_text
          and any(tok in op_text for tok in (
              "EFFECT_TYPE_IGNITION", "EFFECT_TYPE_QUICK", "EFFECT_TYPE_TRIGGER", "EFFECT_TYPE_ACTIVATE", "EVENT_"))):
        mechanism, status = "dynamic_card_granted_effect", "allowlisted"
    elif matched_api in ("Duel.Hint", "Duel.SelectOption", "Duel.ChangeTargetPlayer", "Duel.Win", "Duel.PayLPCost"):
        mechanism, status = "dynamic_hint_or_option_branch", "allowlisted"
    elif (not duel_calls and not any(cn.endswith(":RegisterEffect") for cn in cnames)
          and matched_api in ("<no_action_call>", "method:IsRelateToEffect", "method:GetLabelObject")):
        mechanism, status = "dynamic_hint_or_option_branch", "allowlisted"
    else:
        mechanism, status = f"open:{matched_api}", "open"

    return matched_api, mechanism, status, duel_calls[:10]


def _make_deps(assets):
    try:
        from ygo_kito.construction_relations import CatalogBindingAdapter
        return InventoryDependencies(CatalogBindingAdapter(assets).semantic_catalog)
    except Exception:  # noqa: BLE001 - fallback when assets lack full binding adapter
        return InventoryDependencies(MechanismCatalog(assets, ()))


def audit_with_assets(assets, scripts_dir, *, period_name="2022-07", limit=None,
                      dependencies=None, card_names=None):
    """Run full-library audit against an already-initialized assets instance."""
    t0 = perf_counter()
    deps = dependencies or _make_deps(assets)
    lua = assets.effect_lua_source
    names = dict(card_names or {})
    if not names:
        for cid, row in getattr(assets, "rows", {}).items():
            if isinstance(row, dict) and "name" in row:
                names[int(cid)] = row["name"]

    scripts = script_inventory(scripts_dir)
    evaluable_all = sorted(code for code in scripts if code in assets.rows)
    pending = sorted(code for code in scripts if code not in assets.rows)
    evaluable = evaluable_all[:limit] if limit is not None else evaluable_all

    initialized = assets.native_registration_source.for_cards(evaluable) if evaluable else {}
    t_init = perf_counter() - t0

    t1 = perf_counter()
    callbacks_total = 0
    card_scope_regs = 0
    field_scope_regs = 0
    statuses = Counter()
    field_statuses = Counter()
    unknown_reasons = Counter()
    unknown_calls = Counter()
    unknown_examples = defaultdict(list)
    mechanism_counts = Counter()
    mechanism_status = {}
    mechanism_examples = defaultdict(list)
    exceptions = []
    cards_with_unknown = 0
    cards_without_regs = 0

    for code in evaluable:
        decl = initialized.get(code)
        if not decl:
            cards_without_regs += 1
            continue
        try:
            _, sources = csr.static_rule_specs(assets, code, decl, deps)
        except Exception as error:  # noqa: BLE001 - audit must survive one bad script
            exceptions.append(dict(
                card_id=code, name=names.get(code, str(code)),
                error=type(error).__name__, detail=str(error)[:300],
            ))
            continue
        has_unknown = False
        for row in sources.get("registrations", ()):
            rule = row["rule"]
            callbacks_total += len(rule.get("callbacks") or {})
            status = row.get("status")
            if rule.get("scope") != "card":
                field_scope_regs += 1
                field_statuses[status] += 1
                continue
            card_scope_regs += 1
            statuses[status] += 1
            if status == "unknown":
                has_unknown = True
                reason = row.get("reason") or "unknown"
                unknown_reasons[reason] += 1
                bucket, mechanism, m_status, sample_calls = classify_unknown_registration(lua, rule, code, reason)
                unknown_calls[bucket] += 1
                mechanism_counts[mechanism] += 1
                mechanism_status[mechanism] = m_status
                if len(unknown_examples[bucket]) < 10:
                    unknown_examples[bucket].append(dict(
                        card_id=code, name=names.get(code, str(code)),
                        reason=reason, mechanism=mechanism, calls=sample_calls,
                    ))
                if len(mechanism_examples[mechanism]) < 10:
                    mechanism_examples[mechanism].append(dict(
                        card_id=code, name=names.get(code, str(code)),
                        api=bucket, calls=sample_calls,
                    ))
        cards_with_unknown += int(has_unknown)

    t_audit = perf_counter() - t1
    worklist = []
    for mechanism, count in mechanism_counts.most_common():
        m_status = mechanism_status[mechanism]
        rationale = ALLOWLISTED_UNKNOWN_MECHANISMS.get(
            mechanism,
            f"Unmapped Lua call mechanism `{mechanism}` discovered during library scan; needs shared mechanism rule or allowlist rationale.",
        )
        worklist.append(dict(
            mechanism=mechanism,
            status=m_status,
            count=count,
            rationale=rationale,
            examples=mechanism_examples[mechanism],
        ))

    open_count = sum(1 for item in worklist if item["status"] == "open")
    allowlisted_count = sum(item["count"] for item in worklist if item["status"] == "allowlisted")

    return dict(
        period=period_name,
        scripts_dir=str(scripts_dir),
        scripts_total=len(scripts),
        evaluable=len(evaluable_all),
        evaluable_scanned=len(evaluable),
        pending_period_db=len(pending),
        pending_examples=pending[:20],
        cards_without_regs=cards_without_regs,
        callbacks_total=callbacks_total,
        card_scope_regs=card_scope_regs,
        field_scope_regs=field_scope_regs,
        statuses=dict(statuses.most_common()),
        field_statuses=dict(field_statuses.most_common()),
        cards_with_unknown=cards_with_unknown,
        unknown_card_regs=statuses.get("unknown", 0),
        unknown_reasons=dict(unknown_reasons.most_common()),
        unknown_call_buckets=dict(unknown_calls.most_common(40)),
        unknown_examples=dict(unknown_examples),
        worklist=worklist,
        open_worklist_count=open_count,
        allowlisted_unknown_count=allowlisted_count,
        exception_count=len(exceptions),
        exceptions=exceptions[:25],
        timing_sec=dict(init=round(t_init, 2), audit=round(t_audit, 2)),
    )


def audit(period, scripts_dir, out_path, limit=None, period_name="2022-07",
          *, native_dir=NATIVE, reg_cache=DEFAULT_REG_CACHE):
    """Load period assets from disk, run full-library audit, and write JSON report."""
    period_path = Path(period)
    environment = json.loads((period_path / "environment.json").read_text(encoding="utf-8"))
    assets = PeriodBuildAssets(Path(native_dir), period_name, environment, period_path,
                               adapter_revision=5, evidence_source="user_supplied")
    cache = Path(reg_cache)
    cache.mkdir(parents=True, exist_ok=True)
    assets.native_registration_source.directory = cache
    names = _load_card_names(period_path)
    result = audit_with_assets(assets, scripts_dir, period_name=period_name,
                               limit=limit, card_names=names)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Library-wide static-rule audit and future-card intake gate")
    parser.add_argument("--period", default=str(DEFAULT_PERIOD))
    parser.add_argument("--period-name", default="2022-07")
    parser.add_argument("--native", default=str(NATIVE))
    parser.add_argument("--scripts", default=str(NATIVE / "engine-src/scripts"))
    parser.add_argument("--reg-cache", default=str(DEFAULT_REG_CACHE))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args(argv)
    result = audit(args.period, args.scripts, args.out, args.limit, args.period_name,
                   native_dir=args.native, reg_cache=args.reg_cache)
    summary_keys = (
        "scripts_total", "evaluable", "evaluable_scanned", "pending_period_db",
        "card_scope_regs", "field_scope_regs", "statuses", "cards_with_unknown",
        "unknown_card_regs", "open_worklist_count", "allowlisted_unknown_count",
        "exception_count", "timing_sec",
    )
    print(json.dumps({key: result[key] for key in summary_keys}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
