"""Automated dataset leakage, schema v1.3.2, and supervision-invariance auditor (Section 4.3-4.5)."""
import argparse
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path
from typing import Any

from .contracts import SCHEMA_VERSION, SampleRecord, canonical_digest
from .facts_and_index import CooccurrencePriorIndex
from .input_isolation import project_natural_input, verify_supervision_invariance


def _iter_jsonl_gz(path: Path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def _iter_jsonl(path: Path):
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def audit_dataset_dir(dataset_dir: Path) -> dict[str, Any]:
    dataset_dir = Path(dataset_dir)
    split_groups: dict[str, set[str]] = defaultdict(set)
    split_deck_sigs: dict[str, set[str]] = defaultdict(set)
    split_counts: dict[str, int] = defaultdict(int)
    source_mix: Counter[str] = Counter()
    invariance_checked = 0
    schema_errors = []

    def _deck_sig(r: dict[str, Any]) -> str:
        d = (r.get("query") or {}).get("deck") or {}
        return canonical_digest({"main": sorted(d.get("main") or ()), "extra": sorted(d.get("extra") or ())})

    def _pipeline_stub(raw: dict[str, Any]) -> dict[str, Any]:
        return project_natural_input(raw)

    all_rows_by_split: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for split in ("train", "dev", "calibration", "frozen_regression"):
        for p in sorted((dataset_dir / split).glob("*.jsonl.gz")):
            for row in _iter_jsonl_gz(p):
                all_rows_by_split[split].append(row)
    for p in sorted((dataset_dir / "test").glob("*.jsonl")):
        for row in _iter_jsonl(p):
            all_rows_by_split["test"].append(row)

    for split, rows in all_rows_by_split.items():
        for idx, row in enumerate(rows):
            try:
                SampleRecord.from_dict(row)
                _ = project_natural_input(row)
            except Exception as exc:
                schema_errors.append(f"{split}:{row.get('sample_id')}:{exc}")
                continue
            split_counts[split] += 1
            gid = row["source_group_id"]
            # For cross-archetype exploration groups like explore:A+B, record base groups separately as well
            if gid.startswith("explore:") and "+" in gid:
                for part in gid[len("explore:"):].split("+"):
                    split_groups[split].add(part)
            split_groups[split].add(gid)
            split_deck_sigs[split].add(_deck_sig(row))
            if split == "train":
                source_mix[row["source_type"]] += 1
            if idx < 15:
                verify_supervision_invariance(_pipeline_stub, row, seed=42 + idx)
                invariance_checked += 1

    # Check cross-split source_group_id overlap
    group_overlaps = {}
    splits = ("train", "dev", "calibration", "frozen_regression", "test")
    for i in range(len(splits)):
        for j in range(i + 1, len(splits)):
            s1, s2 = splits[i], splits[j]
            inter = sorted(split_groups[s1] & split_groups[s2])
            if inter:
                group_overlaps[f"{s1}_vs_{s2}"] = inter[:20]

    # Check zero_cooccurrence stratum has 0 pair frequency in train cooccurrence_index.json
    cooccur = CooccurrencePriorIndex.from_dict(
        json.loads((dataset_dir / "indexes/cooccurrence_index.json").read_text("utf-8"))
    )
    zero_cooccur_violations = []
    for row in all_rows_by_split["test"]:
        sup = row.get("supervision") or {}
        if sup.get("g5_stratum") == "zero_cooccurrence":
            for t in sup.get("targets") or []:
                mems = [int(m.split(":")[1]) for m in t.get("verified_route_members", ()) if m.startswith("card:")]
                if len(mems) >= 2 and cooccur.pair_count(mems[0], mems[1]) > 0:
                    zero_cooccur_violations.append(row["sample_id"])

    report = {
        "schema_version": SCHEMA_VERSION,
        "dataset_dir": str(dataset_dir),
        "split_counts": dict(split_counts),
        "train_source_mix": dict(source_mix),
        "schema_errors": schema_errors,
        "cross_split_group_overlaps": group_overlaps,
        "zero_cooccurrence_violations": zero_cooccur_violations,
        "supervision_invariance_checked": invariance_checked,
        "audit_passed": (
            not schema_errors
            and not group_overlaps
            and not zero_cooccur_violations
            and invariance_checked > 0
        ),
    }
    (dataset_dir / "data_audit_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-dir", required=True)
    args = parser.parse_args()
    rep = audit_dataset_dir(Path(args.dataset_dir))
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    if not rep["audit_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
