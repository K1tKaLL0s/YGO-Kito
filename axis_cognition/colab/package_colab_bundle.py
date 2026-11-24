"""Package self-contained Colab cloud-training archive (copies only) from WSL + N: worktree.

Designed to run inside WSL (`/home/chaos/.local/share/ygo-kito/python312/bin/python`)
so reading all 13,579 Lua scripts & C++ engine sources from ext4 is fast and byte-exact.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import zipfile

ARCHIVE_TOP = "ygo-kito-axis-cognition-colab-v1.3.2"


def sha256_bytes_and_write(zf: zipfile.ZipFile, src: Path, arc_rel: str, manifest_entries: list):
    data = src.read_bytes()
    h = hashlib.sha256(data).hexdigest()
    zf.writestr(f"{ARCHIVE_TOP}/{arc_rel}", data)
    manifest_entries.append({"path": arc_rel, "bytes": len(data), "sha256": h})


def add_tree(zf: zipfile.ZipFile, src_root: Path, dst_prefix: str, manifest_entries: list, *, skip_dirs=(), skip_exts=()):
    src_root = Path(src_root)
    for root, dirs, files in os.walk(src_root):
        dirs[:] = sorted(d for d in dirs if d not in skip_dirs and d != "__pycache__")
        for fn in sorted(files):
            if any(fn.endswith(ext) for ext in skip_exts):
                continue
            fp = Path(root) / fn
            rel = fp.relative_to(src_root).as_posix()
            arc_rel = f"{dst_prefix}/{rel}" if dst_prefix else rel
            sha256_bytes_and_write(zf, fp, arc_rel, manifest_entries)


def build_bundle(
    *,
    worktree_root: Path,
    wsl_native_root: Path,
    replay_dir: Path,
    out_zip: Path,
    replay_sample_count: int = 200,
) -> dict:
    out_zip = Path(out_zip)
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    manifest_entries = []

    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        # 1. axis_cognition code, docs, configs, p0_diagnostics, tests, colab (exclude datasets & migrated_resources here; placed cleanly below)
        mod_root = worktree_root / "axis_cognition"
        for sub in ("docs", "p0_diagnostics", "src", "configs", "tests", "colab"):
            add_tree(zf, mod_root / sub, f"axis_cognition/{sub}", manifest_entries, skip_exts=(".pyc",))

        # 2. Core repo dependencies (src/ygo_kito, configs, pyproject.toml, scripts/prepare_native_engine.py, training/axis_generic)
        add_tree(zf, worktree_root / "src", "src", manifest_entries, skip_exts=(".pyc",))
        add_tree(zf, worktree_root / "configs", "configs", manifest_entries)
        add_tree(zf, worktree_root / "training/axis_generic", "training/axis_generic", manifest_entries, skip_dirs=("runs", "historical", "semantic_audit"), skip_exts=(".pyc",))
        for single in ("pyproject.toml", "scripts/prepare_native_engine.py"):
            fp = worktree_root / single
            if fp.exists():
                sha256_bytes_and_write(zf, fp, single, manifest_entries)

        # 3. Prepared v1.3.2 datasets (train/dev/calibration/frozen_regression/test + indexes + audit report)
        add_tree(zf, mod_root / "datasets/v1.3.2", "datasets/v1.3.2", manifest_entries)

        # 4. Baseline b19 & protocols
        add_tree(zf, mod_root / "migrated_resources/b19_baseline", "migrated_resources/b19_baseline", manifest_entries)
        add_tree(zf, mod_root / "migrated_resources/protocols_and_annotations", "migrated_resources/protocols_and_annotations", manifest_entries)
        sha256_bytes_and_write(
            zf,
            mod_root / "migrated_resources/resource_migration_manifest.json",
            "migrated_resources/resource_migration_manifest.json",
            manifest_entries,
        )

        # 5. Databases (cards.cdb, effect-blocks-v1.sqlite3, lflist.conf)
        add_tree(zf, mod_root / "migrated_resources/databases", "resources/databases", manifest_entries)

        # 6. Complete Native Engine (C++ sources, Lua core, 13,579 Lua card scripts, libocgcore.so + receipt.json; skip .git)
        add_tree(zf, wsl_native_root / "engine-src", "resources/native/engine-src", manifest_entries, skip_dirs=(".git",))
        add_tree(zf, wsl_native_root / "engine-build", "resources/native/engine-build", manifest_entries)

        # 7. Stratified Replay Sample (200 .yrp/.yrp2 files + index)
        if replay_dir.exists():
            all_replays = sorted(
                replay_dir / name for name in os.listdir(replay_dir)
                if name.lower().endswith((".yrp", ".yrp2"))
            )
            n = min(replay_sample_count, len(all_replays))
            chosen = [all_replays[(2 * i + 1) * len(all_replays) // (2 * n)] for i in range(n)]
            replay_meta = []
            for rp in chosen:
                sha256_bytes_and_write(zf, rp, f"resources/replays_sample/{rp.name}", manifest_entries)
                replay_meta.append({"name": rp.name, "bytes": rp.stat().st_size})
            meta_bytes = (json.dumps({"total_source_replays": len(all_replays), "sampled_count": n, "files": replay_meta}, indent=2) + "\n").encode("utf-8")
            zf.writestr(f"{ARCHIVE_TOP}/resources/replays_sample/replays_manifest.json", meta_bytes)
            manifest_entries.append({
                "path": "resources/replays_sample/replays_manifest.json",
                "bytes": len(meta_bytes),
                "sha256": hashlib.sha256(meta_bytes).hexdigest(),
            })

        # 8. Write BUNDLE_MANIFEST.json inside zip
        bundle_manifest = {
            "schema_version": "1.3.2",
            "archive_root": ARCHIVE_TOP,
            "total_files": len(manifest_entries),
            "total_uncompressed_bytes": sum(e["bytes"] for e in manifest_entries),
            "files": manifest_entries,
        }
        zf.writestr(
            f"{ARCHIVE_TOP}/BUNDLE_MANIFEST.json",
            (json.dumps(bundle_manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        )

    return {
        "out_zip": str(out_zip),
        "zip_bytes": out_zip.stat().st_size,
        "total_files": len(manifest_entries),
        "total_uncompressed_bytes": sum(e["bytes"] for e in manifest_entries),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--worktree-root", required=True)
    parser.add_argument("--wsl-native-root", default="/home/chaos/.local/share/ygo-kito/native")
    parser.add_argument("--replay-dir", required=True)
    parser.add_argument("--out-zip", required=True)
    parser.add_argument("--replay-sample-count", type=int, default=200)
    args = parser.parse_args()
    res = build_bundle(
        worktree_root=Path(args.worktree_root),
        wsl_native_root=Path(args.wsl_native_root),
        replay_dir=Path(args.replay_dir),
        out_zip=Path(args.out_zip),
        replay_sample_count=args.replay_sample_count,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
