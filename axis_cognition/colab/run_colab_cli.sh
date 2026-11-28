#!/usr/bin/env bash
# End-to-end Google Colab CLI driver for YGO-Kito Axis & Generic Cognition Module (v1.3.2).
# Run inside WSL (Chaos-Ubuntu-26.04). Never writes caches or outputs to C:\.
set -euo pipefail

export PATH="$HOME/.local/bin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKTREE_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

SESSION="${COLAB_SESSION:-ygo-axis-v132}"
GPU="${COLAB_GPU:-L4}"
HIGH_MEM="0"
COLAB_AUTH="${COLAB_AUTH:-oauth2}"
ARCH="all"
CONFIRM_FORMAL="0"
AUTO_STOP="0"
BUNDLE_ZIP="${COLAB_BUNDLE_ZIP:-/mnt/n/YGO-Kito/.cache/axis-cognition-colab-bundle-20261124/ygo-kito-axis-cognition-colab-v1.3.2.zip}"
LOCAL_OUT_ROOT="${COLAB_OUT_ROOT:-/mnt/n/YGO-Kito/.cache/axis-cognition-colab-outputs}"
REMOTE_ZIP="/content/ygo-kito-axis-cognition-colab-v1.3.2.zip"
REMOTE_ROOT="/content/ygo-kito-axis-cognition-colab-v1.3.2"

usage() {
  cat <<'EOF'
Usage:
  bash axis_cognition/colab/run_colab_cli.sh <command> [options]

Commands:
  check       Verify `colab` CLI, auth status, CCU usage, and local bundle zip (no VM allocated)
  repackage   Rebuild the self-contained Colab bundle zip on N:\YGO-Kito\.cache
  start       Create Colab VM, upload 39.5MB zip, verify SHA-256, build libocgcore.so, run unit tests
  smoke       Run bounded `--mode smoke` check on Colab GPU and download report to N:\YGO-Kito\.cache
  formal      Run formal S1 -> S2 cloud training + G1-G6 eval & download checkpoints
              (REQUIRES explicit `--confirm-formal-training`)
  download    Archive and download `/content/formal_runs` (or `--target smoke`) from active session
  status      Show active session status and remote GPU (`nvidia-smi`)
  stop        Stop and release the Colab VM (`colab stop -s <session>`)

Options:
  -s, --session <name>       Colab session name (default: ygo-axis-v132)
  --gpu <T4|L4|A100|H100|CPU> GPU type for `start` (default: L4; pass CPU for CPU-only)
  --high-mem                 Request high-RAM shape (Colab Pro/Pro+)
  --auth <oauth2|adc>        Colab CLI auth strategy (default: oauth2)
  --bundle <path>            Local bundle zip path
  --out-root <path>          Local output directory (default: /mnt/n/YGO-Kito/.cache/axis-cognition-colab-outputs)
  --arch <all|plan_b_fixed_2hop|plan_c_residual_inductive>
                             Architecture(s) for `formal` (default: all)
  --target <formal|smoke>    Remote output folder for `download` (default: formal)
  --confirm-formal-training  Explicit guard required to launch `formal` training
  --auto-stop                Automatically run `colab stop` after `smoke` or `formal` completes
  -h, --help                 Show this help message

Typical workflow (in WSL Chaos-Ubuntu-26.04):
  1) First-time login (interactive browser OAuth):
       colab --auth oauth2 sessions
  2) Check balance & local bundle:
       bash axis_cognition/colab/run_colab_cli.sh check
  3) Provision GPU VM, upload bundle, compile libocgcore.so & test:
       bash axis_cognition/colab/run_colab_cli.sh start --gpu L4
  4) Optional cloud GPU smoke verification:
       bash axis_cognition/colab/run_colab_cli.sh smoke
  5) Formal S1->S2 cloud training (explicit opt-in) + auto download + release GPU:
       bash axis_cognition/colab/run_colab_cli.sh formal --confirm-formal-training --auto-stop
  6) Always ensure VM is released when done:
       bash axis_cognition/colab/run_colab_cli.sh stop
EOF
}

if [[ $# -lt 1 ]]; then
  usage
  exit 1
fi

CMD="$1"
shift

DOWNLOAD_TARGET="formal"
while [[ $# -gt 0 ]]; do
  case "$1" in
    -s|--session) SESSION="$2"; shift 2 ;;
    --gpu) GPU="$2"; shift 2 ;;
    --high-mem) HIGH_MEM="1"; shift ;;
    --auth) COLAB_AUTH="$2"; shift 2 ;;
    --bundle) BUNDLE_ZIP="$2"; shift 2 ;;
    --out-root) LOCAL_OUT_ROOT="$2"; shift 2 ;;
    --arch) ARCH="$2"; shift 2 ;;
    --target) DOWNLOAD_TARGET="$2"; shift 2 ;;
    --confirm-formal-training) CONFIRM_FORMAL="1"; shift ;;
    --auto-stop) AUTO_STOP="1"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 2 ;;
  esac
done

if [[ "${CMD}" == "-h" || "${CMD}" == "--help" || "${CMD}" == "help" ]]; then
  usage
  exit 0
fi

require_colab() {
  if ! command -v colab >/dev/null 2>&1; then
    echo "[ERROR] 'colab' CLI not found on PATH ($PATH)." >&2
    echo "Install in WSL with: uv tool install --python 3.12 google-colab-cli" >&2
    exit 1
  fi
}

colab_cmd() {
  colab --auth "${COLAB_AUTH}" "$@"
}

# `colab exec` returns exit code 0 even when a remote kernel cell raises an exception,
# so require an explicit `__COLAB_STEP_OK__` sentinel line in the streamed output.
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
    echo "Run: bash axis_cognition/colab/run_colab_cli.sh repackage" >&2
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
    if ! colab_cmd sessions; then
      echo "[HINT] Not authenticated yet. Run interactively in WSL:"
      echo "       colab --auth ${COLAB_AUTH} sessions"
      exit 1
    fi
    echo "=== Compute Units Usage ==="
    colab_cmd usage || true
    ;;

  repackage)
    WSL_PY="/home/chaos/.local/share/ygo-kito/python312/bin/python"
    if [[ ! -x "${WSL_PY}" ]]; then
      WSL_PY="$(command -v python3.12 || command -v python3)"
    fi
    echo "[colab_cli] Repackaging bundle into ${BUNDLE_ZIP} ..."
    "${WSL_PY}" "${WORKTREE_ROOT}/axis_cognition/colab/package_colab_bundle.py" \
      --worktree-root "${WORKTREE_ROOT}" \
      --wsl-native-root "/home/chaos/.local/share/ygo-kito/native" \
      --replay-dir "/mnt/n/YGO-Kito/Replay/replays" \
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
    colab_cmd exec -s "${SESSION}" --timeout 60 <<'PY'
import subprocess, torch
print("PyTorch:", torch.__version__, "| CUDA available:", torch.cuda.is_available())
if torch.cuda.is_available():
    print("GPU:", torch.cuda.get_device_name(0))
subprocess.run(["nvidia-smi"], check=False)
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
env["PYTHONPATH"] = f"{root}/axis_cognition/src:{root}/src:{root}"
env["PYTHONUNBUFFERED"] = "1"
run_live(["bash", f"{root}/axis_cognition/colab/colab_setup.sh"], root, env)
run_live(["python3", "-u", "-m", "unittest", "discover", "-s", "axis_cognition/tests", "-v"], root, env)
print("[colab_cli] Remote setup & unit tests PASSED!")
print("__COLAB_STEP_OK__", flush=True)
PY
    echo "[colab_cli] Session '${SESSION}' is ready! Remember to run 'stop' when finished."
    ;;

  smoke)
    require_colab
    echo "[colab_cli] Running bounded smoke trial on session '${SESSION}' ..."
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
env["PYTHONPATH"] = f"{root}/axis_cognition/src:{root}/src:{root}"
env["PYTHONUNBUFFERED"] = "1"
run_live([
    "python3", "-u", "-m", "axis_cognition.run_smoke_trial",
    "--dataset-dir", "datasets/v1.3.2",
    "--db-dir", "resources/databases",
    "--config", "axis_cognition/configs/smoke_trial.v1.3.2.json",
    "--out-dir", "/content/smoke_out",
], root, env)
print("__COLAB_STEP_OK__", flush=True)
PY
    download_remote_dir "smoke" "/content/smoke_out"
    if [[ "${AUTO_STOP}" == "1" ]]; then
      echo "[colab_cli] --auto-stop enabled; stopping session '${SESSION}' ..."
      colab_cmd stop -s "${SESSION}"
    fi
    ;;

  formal)
    require_colab
    if [[ "${CONFIRM_FORMAL}" != "1" ]]; then
      echo "[REFUSED] Formal cloud training requires explicit --confirm-formal-training." >&2
      echo "Example: bash axis_cognition/colab/run_colab_cli.sh formal -s ${SESSION} --arch ${ARCH} --confirm-formal-training --auto-stop" >&2
      exit 1
    fi
    echo "[colab_cli] Launching FORMAL S1->S2 training on session '${SESSION}' (arch=${ARCH}) ..."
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
env["PYTHONPATH"] = f"{root}/axis_cognition/src:{root}/src:{root}"
env["PYTHONUNBUFFERED"] = "1"
run_live([
    "python3", "-u", f"{root}/axis_cognition/colab/run_formal_training_colab.py",
    "--dataset-dir", "datasets/v1.3.2",
    "--db-dir", "resources/databases",
    "--s1-config", "axis_cognition/configs/colab_s1_formal.v1.3.2.json",
    "--s2-config", "axis_cognition/configs/colab_s2_formal.v1.3.2.json",
    "--out-dir", "/content/formal_runs",
    "--arch", "${ARCH}",
    "--mode", "formal",
    "--confirm-formal-training",
], root, env)
print("__COLAB_STEP_OK__", flush=True)
PY
    download_remote_dir "formal" "/content/formal_runs"
    if [[ "${AUTO_STOP}" == "1" ]]; then
      echo "[colab_cli] --auto-stop enabled; stopping session '${SESSION}' ..."
      colab_cmd stop -s "${SESSION}"
    fi
    ;;

  download)
    require_colab
    if [[ "${DOWNLOAD_TARGET}" == "smoke" ]]; then
      download_remote_dir "smoke" "/content/smoke_out"
    else
      download_remote_dir "formal" "/content/formal_runs"
    fi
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
