"""Package self-contained Colab bundle for standalone Construction training (Order 06/07/12)."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import zipfile

ARCHIVE_TOP = "ygo-kito-construction-colab-v1"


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
    period_dir: Path,
    axis_release_dir: Path,
    effect_blocks_db: Path,
    out_zip: Path,
) -> dict:
    out_zip = Path(out_zip)
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    manifest_entries = []

    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        # 1. Core Python source, axis_cognition runtime source, configs, standalone scripts, and tests
        add_tree(zf, worktree_root / "src", "src", manifest_entries, skip_exts=(".pyc",))
        add_tree(zf, worktree_root / "axis_cognition/src", "axis_cognition/src", manifest_entries, skip_exts=(".pyc",))
        add_tree(zf, worktree_root / "configs", "configs", manifest_entries)
        add_tree(zf, worktree_root / "tests", "tests", manifest_entries, skip_exts=(".pyc",))
        add_tree(zf, worktree_root / "scripts/colab_construction", "scripts/colab_construction", manifest_entries, skip_exts=(".pyc",))
        for single in (
            "pyproject.toml",
            "scripts/train_construction_standalone.py",
            "scripts/prepare_native_engine.py",
        ):
            fp = worktree_root / single
            if not fp.exists():
                raise FileNotFoundError(f"Required bundle file missing: {fp}")
            sha256_bytes_and_write(zf, fp, single, manifest_entries)

        # 2. 2022-07 Period inputs (cards.cdb, environment.json, lflist.conf, releases.json + native registrations)
        for fname in ("cards.cdb", "environment.json", "lflist.conf", "releases.json"):
            fp = period_dir / fname
            if not fp.exists():
                raise FileNotFoundError(f"Required period file missing: {fp}")
            sha256_bytes_and_write(zf, fp, f"resources/period_2207/{fname}", manifest_entries)
        reg_dir = period_dir / "construction-native-registrations"
        if reg_dir.is_dir():
            add_tree(zf, reg_dir, "resources/period_2207/construction-native-registrations", manifest_entries)
        if not any(e["path"] == "configs/user-deck-references/main-01-source-v1.json" for e in manifest_entries):
            raise FileNotFoundError("Required reference deck configs/user-deck-references/main-01-source-v1.json missing from bundle")

        # 3. Frozen Axis Cognition v1.3.2 release & effect-blocks database
        add_tree(zf, axis_release_dir, "resources/axis_cognition_release", manifest_entries, skip_exts=(".pyc",))
        if not effect_blocks_db.exists():
            raise FileNotFoundError(f"Required effect-blocks DB missing: {effect_blocks_db}")
        sha256_bytes_and_write(
            zf,
            effect_blocks_db,
            f"resources/databases/{effect_blocks_db.name}",
            manifest_entries,
        )

        # 4. Complete native C++/Lua engine sources & build receipt (skip .git)
        add_tree(zf, wsl_native_root / "engine-src", "resources/native/engine-src", manifest_entries, skip_dirs=(".git",))
        add_tree(zf, wsl_native_root / "engine-build", "resources/native/engine-build", manifest_entries)

        # 5. Bundle integrity manifest
        bundle_manifest = {
            "schema_version": "1.0",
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worktree-root", type=Path, required=True)
    parser.add_argument("--wsl-native-root", type=Path, default=Path("/home/chaos/.local/share/ygo-kito/native"))
    parser.add_argument("--period-dir", type=Path, default=Path("/mnt/n/YGO-Kito/.cache/axis-cognition-2207-v11p-ab-20261126/period"))
    parser.add_argument("--axis-release-dir", type=Path, default=Path("/mnt/n/YGO-Kito/.cache/axis-cognition-releases/m1-plan-c-v1.3.2"))
    parser.add_argument(
        "--effect-blocks-db",
        type=Path,
        default=Path("/mnt/n/YGO-Kito/worktrees/ygo-axis-cognition/_publish_20261030/axis_cognition/migrated_resources/databases/effect-blocks-v1.sqlite3"),
    )
    parser.add_argument("--out-zip", type=Path, required=True)
    args = parser.parse_args()
    res = build_bundle(
        worktree_root=args.worktree_root,
        wsl_native_root=args.wsl_native_root,
        period_dir=args.period_dir,
        axis_release_dir=args.axis_release_dir,
        effect_blocks_db=args.effect_blocks_db,
        out_zip=args.out_zip,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
