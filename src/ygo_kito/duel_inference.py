"""Isolate a frozen neural policy behind a private, seat-bound pipe."""

import base64
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from dataclasses import asdict
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from .contracts import DecisionRequest, Observation
from .validation import ContractError, fields, integer


MAX_MESSAGE_BYTES = 64 * 1024 * 1024


def _check_seat(view, seat):
    if not isinstance(view, Observation) or view.observer != seat:
        raise ContractError("inference accepts only its bound seat's observation")


def _write(stream, payload):
    line = json.dumps(payload, allow_nan=False, separators=(",", ":")).encode()
    if len(line) >= MAX_MESSAGE_BYTES:
        raise ContractError("seat inference message exceeds the pipe bound")
    stream.write(line + b"\n")
    stream.flush()


def _read(stream):
    line = stream.readline(MAX_MESSAGE_BYTES)
    if not line.endswith(b"\n"):
        raise ContractError("seat inference pipe closed or exceeded its message bound")
    return json.loads(line)


def _launch_command(command):
    source = str(Path(__file__).resolve().parents[1])
    if not sys.platform.startswith("linux"):
        environment = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP",
                       "CUDA_VISIBLE_DEVICES", "CUBLAS_WORKSPACE_CONFIG") if key in os.environ}
        return command, dict(environment, PYTHONPATH=source, PYTHONDONTWRITEBYTECODE="1"), "process"

    bwrap = shutil.which("bwrap")
    if bwrap is None:
        raise ContractError("isolated Linux duel inference requires bubblewrap")
    args = [bwrap, "--unshare-all", "--die-with-parent", "--new-session", "--proc", "/proc",
            "--dev", "/dev", "--tmpfs", "/tmp", "--clearenv", "--chdir", "/tmp"]
    for path in dict.fromkeys(("/usr", "/lib", "/lib64", "/etc/ld.so.cache", sys.base_prefix, sys.prefix, source)):
        if Path(path).exists():
            args.extend(("--ro-bind", path, path))
    devices = [Path("/dev/dxg"), *Path("/dev").glob("nvidia*")]
    for device in devices:
        if device.is_char_device() or device.is_dir():
            args.extend(("--dev-bind", str(device), str(device)))
    environment = {"PYTHONPATH": source, "TMPDIR": "/tmp", "XDG_CACHE_HOME": "/tmp",
                   "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}
    for key in ("CUDA_VISIBLE_DEVICES", "CUBLAS_WORKSPACE_CONFIG"):
        if key in os.environ:
            environment[key] = os.environ[key]
    ld_paths = []
    if Path("/usr/lib/wsl/lib/libcuda.so.1").exists():
        ld_paths.append("/usr/lib/wsl/lib")
    base_lib = Path(sys.base_prefix) / "lib"
    if base_lib.is_dir():
        ld_paths.append(str(base_lib))
    if ld_paths:
        environment["LD_LIBRARY_PATH"] = ":".join(dict.fromkeys(ld_paths))
    for key, value in environment.items():
        args.extend(("--setenv", key, value))
    return [*args, "--", *command], None, "bubblewrap"


def _weight_message(model):
    import torch
    from .duel_model import effective_policy_state

    weights = io.BytesIO()
    torch.save(effective_policy_state(model), weights)
    return base64.b64encode(weights.getvalue()).decode()


class SeatInference:
    def __init__(self, model, encoder, seat, device):
        integer(seat, "inference seat", 0, 1)
        self.model, self.encoder, self.seat, self.device = model, encoder, seat, str(device)
        self.process = self.io = None
        self.receipt = None

    def __enter__(self):
        command = [sys.executable, "-B", "-u", "-m", "ygo_kito.duel_inference"]
        argv, environment, boundary = _launch_command(command)
        setup = {"seat": self.seat, "device": self.device, "config": asdict(self.encoder.config),
                 "card_ids": self.encoder.card_ids, "weights": _weight_message(self.model)}
        self.process = subprocess.Popen(argv, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE, close_fds=True)
        self.io = ThreadPoolExecutor(max_workers=1, thread_name_prefix="seat-inference-pipe")
        try:
            signal = self._request("setup", setup, timeout=120.)
            if signal != {"seat": self.seat, "device": self.device}:
                raise ContractError("inference worker seat or device differs from its lease")
        except BaseException:
            self.close()
            raise
        self.receipt = {**signal, "process_boundary": boundary}
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        if self.process is None:
            return
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2.)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.io.shutdown(wait=True, cancel_futures=True)
        self.process.stdin.close()
        self.process.stdout.close()
        self.process = self.io = None

    def compatible(self, encoder, device):
        return (self.process is not None and self.process.poll() is None and self.device == str(device) and
                self.encoder.config == encoder.config and self.encoder.card_ids == encoder.card_ids)

    def rebind(self, model, seat):
        integer(seat, "inference seat", 0, 1)
        signal = self._request("rebind", {"seat": seat, "weights": _weight_message(model)}, timeout=10.)
        if signal != {"seat": seat, "device": self.device}:
            raise ContractError("renewed inference seat or device differs from its lease")
        self.seat = seat
        self.receipt = dict(self.receipt, seat=seat)

    def _request(self, kind, payload, *, timeout=3.):
        if self.process is None or self.process.poll() is not None:
            raise ContractError("seat inference process exited")

        def exchange():
            _write(self.process.stdin, {"kind": kind, "payload": payload})
            return _read(self.process.stdout)

        try:
            message = self.io.submit(exchange).result(timeout=timeout)
        except TimeoutError as error:
            self.process.kill()
            raise ContractError(f"seat inference exceeded its {kind} timeout") from error
        except (OSError, ValueError) as error:
            raise ContractError(f"invalid seat inference pipe during {kind}") from error
        if "error" in message:
            raise ContractError(f"seat inference {kind} failed: {message['error']}")
        return fields(message, {"result"})["result"]

    def score(self, request):
        import torch

        if not isinstance(request, DecisionRequest) or request.context.seed is not None:
            raise ContractError("seat inference requires a seed-free legal menu")
        _check_seat(request.observation, self.seat)
        rows = self._request("score", request.to_dict())
        return tuple(torch.tensor(row, dtype=torch.float32) for row in rows)

    def outcomes(self, observations):
        for view in observations:
            _check_seat(view, self.seat)
        return tuple(tuple(row) for row in self._request("outcomes", [asdict(view) for view in observations]))


def _serve():
    import torch

    from .device import resolve_device
    from .duel_model import DuelActorCritic, DuelModelConfig, PlayerEncoder, has_terminal_outcomes, score_outcomes
    from .hierarchical_policy import score_requests

    def weights_from(encoded):
        return torch.load(io.BytesIO(base64.b64decode(encoded, validate=True)), map_location="cpu", weights_only=True)

    source, sink = sys.stdin.buffer, sys.stdout.buffer
    try:
        first = fields(_read(source), {"kind", "payload"})
        if first["kind"] != "setup":
            raise ContractError("seat inference worker requires a model lease")
        setup = fields(first["payload"], {"seat", "device", "config", "card_ids", "weights"})
        seat = integer(setup["seat"], "inference seat", 0, 1)
        device = resolve_device(setup["device"])
        config = DuelModelConfig(**setup["config"])
        encoder = PlayerEncoder(setup["card_ids"], config)
        torch.set_num_threads(1)
        torch.use_deterministic_algorithms(True)
        weights = weights_from(setup["weights"])
        terminal = has_terminal_outcomes(weights)
        model = DuelActorCritic(config, len(encoder.card_ids), terminal_outcomes=terminal).to(device)
        model.load_state_dict(weights, strict=True)
        model.eval()
        del first, setup, weights
        _write(sink, {"result": {"seat": seat, "device": str(device)}})
        with torch.no_grad():
            while True:
                request = fields(_read(source), {"kind", "payload"})
                if request["kind"] == "rebind":
                    lease = fields(request["payload"], {"seat", "weights"})
                    new_seat = integer(lease["seat"], "inference seat", 0, 1)
                    model.load_state_dict(weights_from(lease["weights"]), strict=True)
                    seat = new_seat
                    decision = observations = None
                    result = {"seat": seat, "device": str(device)}
                elif request["kind"] == "score":
                    decision = DecisionRequest.from_dict(request["payload"])
                    _check_seat(decision.observation, seat)
                    result = [row.tolist() for row in score_requests(model, encoder, [decision], terminal_outcomes=terminal)]
                elif request["kind"] == "outcomes":
                    observations = tuple(Observation.from_dict(view) for view in request["payload"])
                    for view in observations:
                        _check_seat(view, seat)
                    result = score_outcomes(model, encoder, observations)
                else:
                    raise ContractError("unknown seat inference operation")
                _write(sink, {"result": result})
    except (ContractError, OSError, RuntimeError, TypeError, ValueError) as error:
        _write(sink, {"error": str(error)})
        return 1


if __name__ == "__main__":
    raise SystemExit(_serve())
