#!/usr/bin/env bash
# End-to-end Google Colab CLI driver for standalone Construction GPU training (Orders 06/07/12).
# Run inside WSL (Chaos-Ubuntu-26.04). Never writes caches or outputs to C:\.
set -euo pipefail

export PATH="$HOME/.local/bin:$PATH"
export http_proxy="${http_proxy:-http://127.0.0.1:7897}"
export https_proxy="${https_proxy:-http://127.0.0.1:7897}"
export HTTP_PROXY="${HTTP_PROXY:-http://127.0.0.1:7897}"
export HTTPS_PROXY="${HTTPS_PROXY:-http://127.0.0.1:7897}"
export no_proxy="${no_proxy:-localhost,127.0.0.1,::1}"
export NO_PROXY="${NO_PROXY:-localhost,127.0.0.1,::1}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKTREE_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

SESSION="${COLAB_SESSION:-ygo-construction-v3}"
GPU="${COLAB_GPU:-T4}"
HIGH_MEM="0"
COLAB_AUTH="${COLAB_AUTH:-adc}"
AUTO_STOP="0"
ROUNDS="6"
CANDIDATE_BUDGET="5"
MAX_PAIRS_PER_ROUND="24"
TIME_BUDGET_SECONDS="2400"
MAX_EMPTY="3"
SETCODE="0x181"
REQUEST_TEXT="请构筑一套2207环境下的珠泪卡组，我希望这套卡组有足够的竞技实力。"
HELD_OUT_SETCODE=""
BUNDLE_ZIP="${COLAB_BUNDLE_ZIP:-/mnt/n/YGO-Kito/.cache/construction-colab-20261126/ygo-kito-construction-colab-v3.zip}"
LOCAL_OUT_ROOT="${COLAB_OUT_ROOT:-/mnt/n/YGO-Kito/.cache/construction-colab-20261126/outputs}"
REMOTE_ZIP="/content/ygo-kito-construction-colab-v3.zip"
REMOTE_ROOT="/content/ygo-kito-construction-colab-v1"
REMOTE_OUT="/content/construction_runs/run_2207_0x181_formal_cycle_v3_gpu128"

usage() {
  cat <<'EOF'
Usage:
  bash scripts/colab_construction/run_construction_colab_cli.sh <command> [options]

Commands:
  check       Verify `colab` CLI, auth status, CCU usage, and local bundle zip
  repackage   Rebuild self-contained Construction Colab bundle zip on N:\YGO-Kito\.cache
  start       Provision Colab VM, upload bundle, verify SHA-256, compile libocgcore.so, run tests
  train       Run standalone Construction GPU training & download results to N:\YGO-Kito\.cache
  download    Archive and download /content/construction_runs from active session
  status      Show active session status and remote GPU (`nvidia-smi`)
  stop        Stop and release the Colab VM (`colab stop -s <session>`)

Options:
  -s, --session <name>       Colab session name (default: ygo-construction-v1)
  --gpu <T4|L4|A100|H100|CPU> GPU type for `start` (default: T4)
  --high-mem                 Request high-RAM shape
  --auth <oauth2|adc>        Colab CLI auth strategy (default: adc)
  --bundle <path>            Local bundle zip path
  --out-root <path>          Local output directory
  --rounds <N>               Training rounds (default: 12)
  --time-budget <sec>        Max collection/training time budget in seconds (default: 2400)
  --auto-stop                Automatically run `colab stop` after `train` completes
EOF
}

if [[ $# -lt 1 ]]; then
  usage
  exit 1
fi

CMD="$1"
shift

while [[ $# -gt 0 ]]; do
  case "$1" in
    -s|--session) SESSION="$2"; shift 2 ;;
    --gpu) GPU="$2"; shift 2 ;;
    --high-mem) HIGH_MEM="1"; shift ;;
    --auth) COLAB_AUTH="$2"; shift 2 ;;
    --bundle) BUNDLE_ZIP="$2"; shift 2 ;;
    --out-root) LOCAL_OUT_ROOT="$2"; shift 2 ;;
    --rounds) ROUNDS="$2"; shift 2 ;;
    --time-budget) TIME_BUDGET_SECONDS="$2"; shift 2 ;;
    --auto-stop) AUTO_STOP="1"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 2 ;;
  esac
done

require_colab() {
  if ! command -v colab >/dev/null 2>&1; then
    echo "[ERROR] 'colab' CLI not found on PATH ($PATH)." >&2
    exit 1
  fi
}

colab_cmd() {
  colab --auth "${COLAB_AUTH}" "$@"
}

colab_exec_checked() {
  local timeout="${1:-0}"
  mkdir -p "${LOCAL_OUT_ROOT}"
  local log_file
  log_file="$(mktemp -p "${LOCAL_OUT_ROOT}" colab_exec_XXXXXX.log)"
  local rc=0
  set +e
  colab_cmd exec -s "${SESSION}" --timeout "${timeout}" | tee "${log_file}"
  rc=${PIPESTATUS[0]}
  set -e
  if [[ ${rc} -ne 0 ]] || ! grep -q '^__COLAB_STEP_OK__$' "${log_file}"; then
    echo "[ERROR] Remote Colab execution failed (rc=${rc}, sentinel missing)." >&2
    rm -f "${log_file}"
    return 1
  fi
  rm -f "${log_file}"
}

ensure_bundle_exists() {
  if [[ ! -f "${BUNDLE_ZIP}" ]]; then
    echo "[ERROR] Bundle zip not found: ${BUNDLE_ZIP}" >&2
    exit 1
  fi
}

download_remote_dir() {
  local target_name="$1"
  local remote_dir="$2"
  local ts
  ts="$(date +%Y%m%d-%H%M%S)"
  local remote_tar="/content/${target_name}_${SESSION}_${ts}.tar.gz"
  local local_dir="${LOCAL_OUT_ROOT}/${SESSION}/${target_name}_${ts}"
  local local_tar="${local_dir}/${target_name}_${SESSION}_${ts}.tar.gz"

  mkdir -p "${local_dir}"
  echo "[colab_cli] Archiving ${remote_dir} -> ${remote_tar} on remote VM ..."
  colab_exec_checked 0 <<PY
import os, tarfile
src = "${remote_dir}"
dst = "${remote_tar}"
if not os.path.isdir(src):
    raise SystemExit(f"Remote output directory not found: {src}")
with tarfile.open(dst, "w:gz") as tf:
    tf.add(src, arcname=os.path.basename(src))
print(f"Archived {src} -> {dst} ({os.path.getsize(dst):,} bytes)")
print("__COLAB_STEP_OK__", flush=True)
PY

  echo "[colab_cli] Downloading ${remote_tar} -> ${local_tar} ..."
  colab_cmd download -s "${SESSION}" "${remote_tar}" "${local_tar}"
  tar -xzf "${local_tar}" -C "${local_dir}"
  echo "[colab_cli] Extracted outputs to: ${local_dir}"
  ls -lh "${local_dir}"
}

case "${CMD}" in
  check)
    require_colab
    echo "=== Colab CLI Version ==="
    colab version
    echo "=== Local Bundle Zip ==="
    if [[ -f "${BUNDLE_ZIP}" ]]; then
      ls -lh "${BUNDLE_ZIP}"
    else
      echo "[WARN] Missing bundle zip: ${BUNDLE_ZIP}"
    fi
    echo "=== Auth & Active Sessions (auth=${COLAB_AUTH}) ==="
    colab_cmd sessions
    echo "=== Compute Units Usage ==="
    colab_cmd usage || true
    ;;

  repackage)
    WSL_PY="/mnt/n/YGO-Kito/_local_cpu_20261027/venv-cuda-linux-291-cu128/bin/python"
    if [[ ! -x "${WSL_PY}" ]]; then
      WSL_PY="$(command -v python3.12 || command -v python3)"
    fi
    echo "[colab_cli] Repackaging bundle into ${BUNDLE_ZIP} ..."
    "${WSL_PY}" "${WORKTREE_ROOT}/scripts/colab_construction/package_construction_colab_bundle.py" \
      --worktree-root "${WORKTREE_ROOT}" \
      --out-zip "${BUNDLE_ZIP}"
    ls -lh "${BUNDLE_ZIP}"
    ;;

  start)
    require_colab
    ensure_bundle_exists
    NEW_ARGS=(new -s "${SESSION}")
    if [[ "${GPU^^}" != "CPU" ]]; then
      NEW_ARGS+=(--gpu "${GPU^^}")
    fi
    if [[ "${HIGH_MEM}" == "1" ]]; then
      NEW_ARGS+=(--high-mem)
    fi
    echo "[colab_cli] Provisioning session '${SESSION}' (gpu=${GPU}, auth=${COLAB_AUTH}) ..."
    colab_cmd "${NEW_ARGS[@]}"

    echo "[colab_cli] Checking remote hardware ..."
    colab_exec_checked 120 <<'PY'
import subprocess, sys, torch
print("Python:", sys.version.replace("\n", " "))
print("PyTorch:", torch.__version__, "| CUDA available:", torch.cuda.is_available())
if not torch.cuda.is_available():
    raise SystemExit("CUDA unavailable on Colab GPU session")
print("GPU:", torch.cuda.get_device_name(0))
subprocess.run(["nvidia-smi"], check=False)
print("__COLAB_STEP_OK__", flush=True)
PY

    echo "[colab_cli] Uploading bundle zip (${BUNDLE_ZIP}) -> ${REMOTE_ZIP} ..."
    colab_cmd upload -s "${SESSION}" "${BUNDLE_ZIP}" "${REMOTE_ZIP}"

    echo "[colab_cli] Unzipping, verifying SHA-256, compiling libocgcore.so, and running unit tests ..."
    colab_exec_checked 0 <<PY
import os, subprocess
def run_live(cmd, cwd, env):
    p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    assert p.stdout is not None
    for line in p.stdout:
        print(line, end="", flush=True)
    rc = p.wait()
    if rc != 0:
        raise SystemExit(rc)

run_live(["unzip", "-q", "-o", "${REMOTE_ZIP}", "-d", "/content"], "/content", os.environ.copy())
env = os.environ.copy()
root = "${REMOTE_ROOT}"
env["PYTHONPATH"] = f"{root}/src:{root}/axis_cognition/src:{root}"
env["PYTHONUNBUFFERED"] = "1"
run_live(["bash", f"{root}/scripts/colab_construction/colab_setup.sh"], root, env)
run_live([
    "python3", "-u", "-m", "unittest", "-v",
    "tests.test_semantic_solver",
    "tests.test_order12_fixed_allocation",
    "tests.test_order06_standalone_construction_training",
], root, env)
print("[colab_cli] Remote setup & unit tests PASSED!")
print("__COLAB_STEP_OK__", flush=True)
PY
    echo "[colab_cli] Session '${SESSION}' is ready! Remember to run 'stop' when finished."
    ;;

  train)
    require_colab
    echo "[colab_cli] Launching standalone Construction training on session '${SESSION}' ..."
    mkdir -p "${LOCAL_OUT_ROOT}"
    colab_exec_checked 0 <<PY
import os, subprocess
def run_live(cmd, cwd, env):
    p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    assert p.stdout is not None
    for line in p.stdout:
        print(line, end="", flush=True)
    rc = p.wait()
    if rc != 0:
        raise SystemExit(rc)

root = "${REMOTE_ROOT}"
env = os.environ.copy()
env["PYTHONPATH"] = f"{root}/src:{root}/axis_cognition/src:{root}"
env["PYTHONUNBUFFERED"] = "1"
env["CUBLAS_WORKSPACE_CONFIG"] = ":4096:8"
cmd = [
    "python3", "-u", f"{root}/scripts/train_construction_standalone.py",
    "--environment", f"{root}/resources/period_2207/environment.json",
    "--workspace", f"{root}/resources/period_2207",
    "--native-root", f"{root}/resources/native",
    "--period", "2022-07",
    "--setcode", "${SETCODE}",
    "--request", "${REQUEST_TEXT}",
    "--device", "cuda:0",
    "--model-profile", "gpu_128",
    "--scoring-profile", "v11p",
    "--recognition-mode", "assist",
    "--axis-cognition-release", f"{root}/resources/axis_cognition_release",
    "--axis-cognition-effect-blocks", f"{root}/resources/databases/effect-blocks-v1.sqlite3",
    "--rounds", "${ROUNDS}",
    "--candidate-budget", "${CANDIDATE_BUDGET}",
    "--max-pairs-per-round", "${MAX_PAIRS_PER_ROUND}",
    "--time-budget-seconds", "${TIME_BUDGET_SECONDS}",
    "--max-consecutive-empty-rounds", "${MAX_EMPTY}",
    "--verify-restore",
    "--eval-held-out",
    "--export-portable-weights",
    "--output", "${REMOTE_OUT}",
]
held_sc = "${HELD_OUT_SETCODE}".strip()
if held_sc:
    cmd.extend(["--held-out-setcode", held_sc])
run_live(cmd, root, env)
print("__COLAB_STEP_OK__", flush=True)
PY
    download_remote_dir "train" "/content/construction_runs"
    if [[ "${AUTO_STOP}" == "1" ]]; then
      echo "[colab_cli] --auto-stop enabled; stopping session '${SESSION}' ..."
      colab_cmd stop -s "${SESSION}"
    fi
    ;;

  download)
    require_colab
    download_remote_dir "train" "/content/construction_runs"
    ;;

  status)
    require_colab
    colab_cmd status -s "${SESSION}"
    colab_cmd exec -s "${SESSION}" --timeout 30 <<'PY'
import subprocess
subprocess.run(["nvidia-smi"], check=False)
PY
    ;;

  stop)
    require_colab
    echo "[colab_cli] Stopping session '${SESSION}' ..."
    colab_cmd stop -s "${SESSION}"
    ;;

  *)
    echo "Unknown command: ${CMD}" >&2
    usage
    exit 2
    ;;
esac
