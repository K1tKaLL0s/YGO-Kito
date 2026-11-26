#!/usr/bin/env bash
set -euo pipefail

BUNDLE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
echo "[colab_setup] Bundle root: ${BUNDLE_ROOT}"

export PYTHONPATH="${BUNDLE_ROOT}/src:${BUNDLE_ROOT}/axis_cognition/src:${BUNDLE_ROOT}:${PYTHONPATH:-}"

python3 "${BUNDLE_ROOT}/scripts/colab_construction/verify_bundle.py" --bundle-root "${BUNDLE_ROOT}" --ignore-rebuilt-engine
pip install -q "tree-sitter>=0.23" "tree-sitter-lua>=0.0.2" networkx scipy
bash "${BUNDLE_ROOT}/scripts/colab_construction/build_ocgcore_colab.sh" "${BUNDLE_ROOT}"

echo "[colab_setup] Environment setup & bundle verification complete!"
