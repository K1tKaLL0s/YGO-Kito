#!/usr/bin/env bash
# Compile libocgcore.so inside Google Colab (Ubuntu 22.04/24.04) from bundled engine-src
set -euo pipefail

BUNDLE_ROOT="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
NATIVE_DIR="${BUNDLE_ROOT}/resources/native"
SRC_DIR="${NATIVE_DIR}/engine-src"
BUILD_DIR="${NATIVE_DIR}/engine-build"

mkdir -p "${BUILD_DIR}"

LUA_SRCS=()
for f in "${SRC_DIR}/lua/"*.c; do
  case "$(basename "$f")" in
    lua.c|luac.c|linit.c|onelua.c|ltests.c) continue ;;
    *) LUA_SRCS+=("$f") ;;
  esac
done

echo "[build_ocgcore_colab] Compiling libocgcore.so from ${SRC_DIR} (${#LUA_SRCS[@]} lua files) ..."
g++ -std=c++17 -O1 -fPIC -shared \
  -DOCGCORE_EXPORT_FUNCTIONS -DLUA_USE_LINUX \
  -I"${SRC_DIR}/lua" \
  "${SRC_DIR}/core/"*.cpp \
  "${LUA_SRCS[@]}" \
  -lm -ldl \
  -o "${BUILD_DIR}/libocgcore.so.tmp"
mv -f "${BUILD_DIR}/libocgcore.so.tmp" "${BUILD_DIR}/libocgcore.so"

echo "[build_ocgcore_colab] Updating receipt.json library SHA-256 ..."
python3 - <<PY
import hashlib, json
from pathlib import Path

build_dir = Path("${BUILD_DIR}")
src_dir = Path("${SRC_DIR}")
lib_path = build_dir / "libocgcore.so"
receipt_path = build_dir / "receipt.json"

def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()

if receipt_path.exists():
    receipt = json.loads(receipt_path.read_text("utf-8"))
    receipt["resources"]["library"] = sha(lib_path)
    receipt["rebuilt_in_colab"] = True
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print("Updated receipt library sha256:", receipt["resources"]["library"])
PY

echo "[build_ocgcore_colab] Verifying libocgcore.so via ctypes ..."
python3 -c "import ctypes; lib = ctypes.CDLL('${BUILD_DIR}/libocgcore.so'); assert hasattr(lib, 'create_duel_v2'); print('libocgcore.so loaded OK!')"
