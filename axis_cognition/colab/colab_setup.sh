#!/usr/bin/env bash
set -euo pipefail

BUNDLE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
echo "[colab_setup] Bundle root: ${BUNDLE_ROOT}"

export PYTHONPATH="${BUNDLE_ROOT}/axis_cognition/src:${BUNDLE_ROOT}/src:${BUNDLE_ROOT}:${PYTHONPATH:-}"

# Verify all 14,382 source/dataset/DB/Lua files before compiling libocgcore.so for Colab's glibc
python3 "${BUNDLE_ROOT}/axis_cognition/colab/verify_bundle.py" --bundle-root "${BUNDLE_ROOT}" --ignore-rebuilt-engine

pip install -q -r "${BUNDLE_ROOT}/axis_cognition/colab/requirements_colab.txt"
bash "${BUNDLE_ROOT}/axis_cognition/colab/build_ocgcore_colab.sh" "${BUNDLE_ROOT}"

echo "[colab_setup] Environment setup & bundle verification complete!"
