"""Integrity receipts for locally built, pinned native smoke resources."""

from datetime import datetime
from contextvars import ContextVar
from contextlib import contextmanager
import hashlib
import json
from os.path import normcase
from pathlib import Path
import re
import time
from zoneinfo import ZoneInfo

from .engine import EngineUnavailable

LOCK_PATH = Path(__file__).resolve().parents[2] / "configs/native-sources.lock.json"
PERIOD_SCRIPT_LOCKS = LOCK_PATH.parent / "native-period-script-locks"
RESOURCE_DEADLINE = ContextVar("native_resource_verification_deadline", default=None)


class ResourceDeadlineExceeded(RuntimeError):
    """The caller's budget ended before the resource lock could be checked."""


def _check_deadline(deadline):
    if time.monotonic() >= deadline:
        raise ResourceDeadlineExceeded("native resource verification deadline reached")


@contextmanager
def resource_time_window(deadline):
    token = RESOURCE_DEADLINE.set(deadline)
    try:
        yield
    finally:
        RESOURCE_DEADLINE.reset(token)


def digest(path: Path) -> str:
    deadline = RESOURCE_DEADLINE.get()
    if deadline is None:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    _check_deadline(deadline)
    result = hashlib.sha256()
    with path.open('rb') as stream:
        while block := stream.read(1024 * 1024):
            result.update(block)
            _check_deadline(deadline)
    return result.hexdigest()


def locked_script_paths(path: Path):
    """Visit scripts in the lock's platform Path ordering, including short-budget reads."""
    files = path.rglob("*.lua")
    deadline = RESOURCE_DEADLINE.get()
    if deadline is None:
        yield from sorted(files)
        return
    entries = []
    for entry in files:
        _check_deadline(deadline)
        entries.append((tuple(normcase(part) for part in entry.parts), entry))
    for _, entry in sorted(entries):
        _check_deadline(deadline)
        yield entry


def scripts_digest(path: Path) -> str:
    h = hashlib.sha256()
    for entry in locked_script_paths(path):
        h.update(entry.relative_to(path).as_posix().encode() + b"\0")
        h.update(bytes.fromhex(digest(entry)))
    return h.hexdigest()


def resource_paths(root: Path) -> dict[str, Path]:
    src = root / "engine-src"
    return {
        "library": root / "engine-build/libocgcore.so",
        "cards": src / "database/locales/zh-CN/cards.cdb",
        "banlist": src / "client/lflist.conf",
        "core_api": src / "core/ocgapi.h",
        "core_constants": src / "core/common.h",
        "card_data_abi": src / "core/card_data.h",
        "client_config": src / "client/gframe/config.h",
        "client_protocol": src / "client/gframe/duelclient.cpp",
    }


def resource_hashes(root: Path) -> dict[str, str]:
    files = resource_paths(root)
    return {**{key: digest(path) for key, path in files.items()}, "scripts": scripts_digest(root / "engine-src/scripts")}


def load_period_script_lock(lock_id: str) -> tuple[dict, dict]:
    if not isinstance(lock_id, str) or not re.fullmatch(r"[0-9a-z][0-9a-z-]*", lock_id):
        raise EngineUnavailable("invalid period script lock identity")
    path = PERIOD_SCRIPT_LOCKS / (lock_id + ".json")
    try:
        content = path.read_bytes()
        lock = json.loads(content)
        if lock["schema_version"] != 1 or lock["source_lock_sha256"] != digest(LOCK_PATH):
            raise EngineUnavailable("period script lock does not apply to this native source lock")
        upstream = lock["upstream"]
        committed_at = datetime.fromisoformat(upstream["committed_at"])
        if committed_at.utcoffset() is None:
            raise EngineUnavailable("period script lock requires an explicit source timezone")
        source_date = committed_at.astimezone(ZoneInfo("Asia/Tokyo")).date().isoformat()
        binding = dict(id=lock_id, sha256=hashlib.sha256(content).hexdigest(), period_id=lock["period_id"],
                       commit=upstream["commit"], source_date=source_date)
        return lock, binding
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise EngineUnavailable("period script lock unavailable or invalid") from error


def require_resource_receipt(root: Path) -> Path:
    path = root / "engine-build/receipt.json"
    if not path.is_file():
        raise EngineUnavailable("native resources unavailable; run scripts/prepare_native_engine.py")
    return path


def verify_resources(root: Path) -> dict:
    try:
        receipt = json.loads(require_resource_receipt(root).read_text())
        if receipt["source_lock_sha256"] != digest(LOCK_PATH):
            raise EngineUnavailable("native source lock changed; rebuild explicitly")
        if "period_script_lock" in receipt:
            lock, binding = load_period_script_lock(receipt["period_script_lock"]["id"])
            resources = dict(lock["base_resources"], scripts=lock["scripts_sha256"])
            if receipt["period_script_lock"] != binding or receipt["resources"] != resources:
                raise EngineUnavailable("native receipt differs from the locked period script package")
        if receipt["resources"] != resource_hashes(root):
            raise EngineUnavailable("native resource integrity mismatch; rebuild explicitly")
        return receipt
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise EngineUnavailable("native resources unavailable; run scripts/prepare_native_engine.py") from error
