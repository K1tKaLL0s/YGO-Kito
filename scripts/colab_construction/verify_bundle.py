"""Verify integrity of extracted Construction Colab bundle against BUNDLE_MANIFEST.json."""
import argparse
import hashlib
import json
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def verify_bundle(bundle_root: Path, *, ignore_rebuilt_engine: bool = False) -> dict:
    bundle_root = Path(bundle_root).resolve()
    manifest_path = bundle_root / "BUNDLE_MANIFEST.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"Missing BUNDLE_MANIFEST.json in {bundle_root}")
    manifest = json.loads(manifest_path.read_text("utf-8"))

    rebuilt_paths = {
        "resources/native/engine-build/libocgcore.so",
        "resources/native/engine-build/receipt.json",
    }
    verified = 0
    skipped_rebuilt = 0
    mismatches = []
    missing = []
    for entry in manifest["files"]:
        rel = entry["path"]
        if ignore_rebuilt_engine and rel in rebuilt_paths:
            skipped_rebuilt += 1
            verified += 1
            continue
        fp = bundle_root / rel
        if not fp.exists():
            missing.append(rel)
            continue
        actual_sha = sha256_file(fp)
        if actual_sha != entry["sha256"]:
            mismatches.append({"path": rel, "expected": entry["sha256"], "actual": actual_sha})
        else:
            verified += 1

    ok = not missing and not mismatches and verified == len(manifest["files"])
    result = {
        "bundle_root": str(bundle_root),
        "total_manifest_files": len(manifest["files"]),
        "verified_files": verified,
        "skipped_rebuilt_engine_files": skipped_rebuilt,
        "missing_files": missing,
        "mismatches": mismatches,
        "passed": ok,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not ok:
        raise SystemExit(1)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bundle-root", default=".")
    parser.add_argument("--ignore-rebuilt-engine", action="store_true")
    args = parser.parse_args()
    verify_bundle(Path(args.bundle_root), ignore_rebuilt_engine=args.ignore_rebuilt_engine)


if __name__ == "__main__":
    main()
