"""Content identity for the complete Python policy/observation implementation."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path

from .validation import ContractError


def source_tree_snapshot(package_root):
    root = Path(package_root).resolve(strict=True)
    if not root.is_dir():
        raise ContractError("Python implementation package root is unavailable")
    files = []
    directories = [root]
    try:
        while directories:
            with os.scandir(directories.pop()) as entries:
                for entry in entries:
                    if entry.is_symlink():
                        raise ContractError("Python implementation source symlinks are unsupported")
                    if entry.is_dir(follow_symlinks=False):
                        directories.append(entry.path)
                    elif Path(entry.name).suffix == ".py" and entry.is_file(follow_symlinks=False):
                        files.append(Path(entry.path))
        files.sort()
        def fingerprint(path):
            return path.relative_to(root).as_posix(), hashlib.sha256(path.read_bytes()).hexdigest()
        if len(files) < 16:
            result = dict(map(fingerprint, files))
        else:
            # Overlap fresh physical reads on DrvFS. No digest or file list survives this invocation.
            with ThreadPoolExecutor(max_workers=8) as workers:
                result = dict(workers.map(fingerprint, files))
    except OSError as error:
        raise ContractError("Python implementation source tree cannot be read") from error
    if "__init__.py" not in result:
        raise ContractError("complete Python implementation package required")
    return result


def assert_source_tree(package_root, expected):
    if source_tree_snapshot(package_root) != expected:
        raise ContractError("Python implementation content or module membership changed after driver binding")
