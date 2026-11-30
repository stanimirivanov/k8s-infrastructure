"""Operate the reviewed local-kind substrate profile."""

import argparse
import json
import os
import re
import subprocess
import time
from pathlib import Path
from threading import Event
from typing import Any

import yaml

from ...local_kind import ACTIONS, COMMAND_TIMEOUT, NAME, NODE_IMAGE

ROOT = Path(__file__).resolve().parents[3]
CONTEXT = f"kind-{NAME}"
PROGRESS_INTERVAL = 10
PROFILE = ROOT / "clusters/local-kind/perfeng-local/cluster-config.yaml"


def load_profile(path: Path = PROFILE) -> dict[str, Any]:
    """Load and validate the reviewed kind profile offline."""
    value = yaml.safe_load(path.read_text(encoding="utf-8"))
    expected = {
        "kind": "Cluster",
        "apiVersion": "kind.x-k8s.io/v1alpha4",
        "name": NAME,
        "networking": {"apiServerAddress": "127.0.0.1"},
        "nodes": [
            {
                "role": "control-plane",
                "image": NODE_IMAGE,
                "labels": {"workload": "control-plane"},
            },
            {
                "role": "worker",
                "image": NODE_IMAGE,
                "labels": {
                    "workload": "performance-generator",
                    "perfeng.io/node-type": "generator",
                },
            },
            {
                "role": "worker",
                "image": NODE_IMAGE,
                "labels": {"workload": "sut", "perfeng.io/node-type": "sut"},
            },
        ],
    }
    if value != expected:
        raise ValueError("Local kind profile differs from the reviewed compatibility identity")
    return value


class CommandFailure(ValueError):
    """Carry allowlisted command failure details as a ValueError."""

    def __init__(
        self,
        message: str,
        *,
        exit_code: int | None = None,
        timed_out: bool = False,
        denial: tuple[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.exit_code = exit_code
        self.timed_out = timed_out
        self.denial = denial


def kubectl_denial(stderr: bytes) -> tuple[str, str] | None:
    """Read the denial category and DNS label from kubectl stderr."""
    admission = re.search(
        rb"ValidatingAdmissionPolicy '([a-z0-9.-]{1,253})' with binding '[a-z0-9.-]+' denied request:",
        stderr,
    )
    if admission:
        name = admission.group(1).decode("ascii")
        reason = stderr[admission.end() :].partition(b"\n")[0].strip()
        if reason == (
            b"failed to configure binding: "
            b"no params found for policy binding with `Deny` parameterNotFoundAction"
        ):
            return "admission-parameter-pending", name
        return "admission", name
    quota = re.search(rb"exceeded quota: ([a-z0-9.-]{1,253}),", stderr)
    if quota:
        return "quota", quota.group(1).decode("ascii")
    if b"Error from server (Forbidden)" in stderr and b" cannot " in stderr:
        return "authorization", "forbidden"
    return None


def run(
    command: list[str],
    *,
    input_data: bytes | None = None,
    timeout: int = COMMAND_TIMEOUT,
    docker_context: str | None = None,
    isolated_environment: dict[str, str] | None = None,
    hold_lock: int | None = None,
    cancelled: Event | None = None,
) -> str:
    """Bound command runtime and keep captured output private."""
    if timeout <= 0:
        raise ValueError("Command timeout must be positive")
    from ...runtime.processes import terminate

    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in {"KUBECONFIG", "KUBERNETES_MASTER"} and not key.startswith("HELM_KUBE")
    }
    if docker_context is not None:
        # Isolated profiles pin kind's Docker commands to a context.
        for key in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"):
            environment.pop(key, None)
        for key in list(environment):
            if key.startswith("KIND_EXPERIMENTAL_"):
                environment.pop(key)
        environment["DOCKER_CONTEXT"] = docker_context
    if isolated_environment is not None:
        environment = isolated_environment
    # Arguments and output may contain credentials.
    label = Path(command[0]).stem
    if cancelled is not None:
        if cancelled.is_set():
            raise KeyboardInterrupt
        # The command's own watchdog retains the inherited lock and can stop
        # this process group even if the Python controller is killed.
        command = ["timeout", "--kill-after=2s", f"{timeout}s", *command]
    print(f"Starting {label} command...", flush=True)
    started = time.monotonic()
    deadline = started + timeout
    next_progress = started + PROGRESS_INTERVAL
    poll_interval = 1 if cancelled is not None else PROGRESS_INTERVAL
    # Capture bytes because kind emits UTF-8 symbols in other locales.
    with subprocess.Popen(
        command,
        stdin=subprocess.PIPE if input_data is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={**environment, "KIND_EXPERIMENTAL_PROVIDER": "docker"},
        start_new_session=True,
        pass_fds=() if hold_lock is None else (hold_lock,),
    ) as process:
        try:
            while True:
                if cancelled is not None and cancelled.is_set():
                    raise KeyboardInterrupt
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise CommandFailure(
                        f"{label} timed out after {timeout}s; inspect the local target",
                        timed_out=True,
                    )
                try:
                    stdout, stderr = process.communicate(
                        input=input_data,
                        timeout=min(poll_interval, remaining),
                    )
                    break
                except subprocess.TimeoutExpired:
                    # communicate() already retains pending credentials.
                    input_data = None
                    now = time.monotonic()
                    if cancelled is None or now >= next_progress:
                        elapsed = int(now - started)
                        print(f"Still running {label} command ({elapsed}s elapsed)...", flush=True)
                        next_progress = now + PROGRESS_INTERVAL
        except BaseException:
            terminate(process)
            raise
    if cancelled is not None and process.returncode in (124, 137, -9):
        raise CommandFailure(
            f"{label} timed out after {timeout}s; inspect the local target",
            timed_out=True,
        )
    if process.returncode:
        # Never echo a kubeconfig or captured authentication data.
        raise CommandFailure(
            f"{label} failed (exit {process.returncode}); inspect the local cluster",
            exit_code=process.returncode,
            denial=kubectl_denial(stderr) if label == "kubectl" else None,
        )
    try:
        output = stdout.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"{label} returned invalid UTF-8; output withheld") from None
    print(f"Completed {label} command.", flush=True)
    return output


def normalize_state_root(root: Path) -> Path:
    """Require an existing state directory with no symlink ancestors."""
    absolute = Path(os.path.abspath(root))
    try:
        resolved = absolute.resolve(strict=True)
    except OSError as error:
        raise ValueError("State root must be an existing ordinary directory") from error
    if not resolved.is_dir():
        raise ValueError("State root must be an existing ordinary directory")
    if any(candidate.is_symlink() for candidate in (absolute, *absolute.parents)):
        raise ValueError("Redirected local state is not allowed")
    return resolved


def kubeconfig(root: Path) -> Path:
    """Return the dedicated kubeconfig path after a symlink check."""
    path = root / ".local" / "perfeng-local.kubeconfig"
    if path.parent.resolve() != path.parent or path.resolve() != path or path.is_symlink():
        raise ValueError("Redirected local state is not allowed")
    return path


def verify_local_docker() -> None:
    """Require a local socket for the selected Docker endpoint."""
    override = os.environ.get("DOCKER_HOST")
    if override and not override.startswith(("unix://", "npipe://")):
        raise ValueError("Remote/TCP Docker endpoints are not allowed by local cluster tooling")
    endpoint = json.loads(
        run(["docker", "context", "inspect", "--format", "{{json .Endpoints.docker.Host}}"])
    )
    if not isinstance(endpoint, str) or not endpoint.startswith(("unix://", "npipe://")):
        raise ValueError("Select a local Docker socket context before continuing")


def commands(action: str, root: Path = ROOT) -> list[list[str]]:
    """Build the reviewed command arrays for the selected state root."""
    config = str(kubeconfig(root))
    kubectl = ["kubectl", "--kubeconfig", config, "--context", CONTEXT]
    if action == "up":
        load_profile()
        return [
            [
                "kind",
                "create",
                "cluster",
                "--name",
                NAME,
                "--config",
                str(PROFILE),
                "--kubeconfig",
                config,
                "--wait",
                "300s",
                "--retain",
            ],
            [*kubectl, "wait", "--for=condition=Ready", "nodes", "--all", "--timeout=300s"],
        ]
    if action == "health":
        return [
            [*kubectl, "get", "nodes", "-o", "json"],
            [
                *kubectl,
                "-n",
                "kube-system",
                "rollout",
                "status",
                "deployment/coredns",
                "--timeout=60s",
            ],
        ]
    if action == "down":
        return [["kind", "delete", "cluster", "--name", NAME, "--kubeconfig", config]]
    raise ValueError("Unknown action")


def verify_context(root: Path) -> None:
    """Require the dedicated kubeconfig to match the named cluster."""
    config = kubeconfig(root)
    expected = yaml.safe_load(run(["kind", "get", "kubeconfig", "--name", NAME]))
    actual = yaml.safe_load(config.read_text(encoding="utf-8"))
    if not isinstance(expected, dict) or not expected.get("clusters") or actual != expected:
        raise ValueError("Local kubeconfig does not match the named kind cluster; refusing access")


def check_nodes(data: dict[str, Any]) -> None:
    """Require the reviewed workload placement and healthy nodes."""
    nodes = data.get("items", [])
    if len(nodes) != 3:
        raise ValueError("Expected exactly three local kind nodes")
    labels = [node.get("metadata", {}).get("labels", {}).get("workload") for node in nodes]
    if sorted(str(label) for label in labels) != ["control-plane", "performance-generator", "sut"]:
        raise ValueError("Missing or duplicate node placement labels")
    for node in nodes:
        conditions = {
            item["type"]: item["status"] for item in node.get("status", {}).get("conditions", [])
        }
        if conditions.get("Ready") != "True" or node.get("spec", {}).get("unschedulable", False):
            raise ValueError("Node is not ready or is cordoned")
        for condition in ["MemoryPressure", "DiskPressure", "PIDPressure"]:
            if conditions.get(condition) != "False":
                raise ValueError("Node pressure is active or unknown")
        if conditions.get("NetworkUnavailable", "False") != "False":
            raise ValueError("Node network is unavailable")


def execute(action: str, root: Path = ROOT, confirmation: str | None = None) -> None:
    """Run a lifecycle action after verifying the selected target."""
    if action not in {"up", "health", "down"}:
        raise ValueError("Unknown executable local-kind action")
    root = normalize_state_root(root)
    if action == "down" and confirmation != NAME:
        raise ValueError(
            "Deletion requires --confirm-delete perfeng-local; all cluster data is lost"
        )
    print("Checking kind version...", flush=True)
    version = run(["kind", "version"]).split()
    if len(version) < 2 or version[1] != "v0.31.0":
        raise ValueError("This local layout requires kind v0.31.0")
    print("Discovering local clusters...", flush=True)
    existing = run(["kind", "get", "clusters"]).splitlines()
    config = kubeconfig(root)
    if action == "up":
        if NAME in existing or config.exists():
            raise ValueError(
                "Cluster or kubeconfig already exists; startup never deletes or adopts it"
            )
        print("Checking local Docker endpoint and engine...", flush=True)
        verify_local_docker()
        run(["docker", "info"])
        config.parent.mkdir(mode=0o700, exist_ok=True)
        # Reserve the dedicated file before kind can write to it.
        with config.open("x", encoding="utf-8"):
            pass
        config.chmod(0o600)
    else:
        if NAME not in existing:
            raise ValueError("Named local cluster does not exist")
        print("Checking local Docker endpoint and cluster credentials...", flush=True)
        verify_local_docker()
        verify_context(root)
    steps = {
        "up": [
            "Creating kind cluster (initial image download may take several minutes)",
            "Waiting for nodes to become Ready",
        ],
        "health": [
            "Checking node readiness and placement",
            "Checking CoreDNS rollout",
        ],
        "down": ["Deleting the confirmed local cluster"],
    }
    for index, command in enumerate(commands(action, root)):
        print(f"[{index + 1}/{len(steps[action])}] {steps[action][index]}...", flush=True)
        if action == "up" and index > 0:
            verify_context(root)
        output = run(command)
        if action == "health" and index == 0:
            check_nodes(json.loads(output))
    if action == "down":
        config.unlink(missing_ok=True)
        print(
            "Deleted perfeng-local and its dedicated kubeconfig. Cluster-local data is not recoverable."
        )
    else:
        print(f"Local cluster action completed: {action}")


def ensure(root: Path = ROOT) -> None:
    """Create the named cluster if absent or validate its health."""
    root = normalize_state_root(root)
    print("Discovering the named local cluster...", flush=True)
    existing = run(["kind", "get", "clusters"]).splitlines()
    config = kubeconfig(root)
    if NAME in existing:
        if not config.exists():
            raise ValueError("Named local cluster exists without its dedicated kubeconfig")
        print("Reusing the existing named local cluster after health validation.", flush=True)
        execute("health", root)
        return
    if config.exists():
        raise ValueError("Dedicated kubeconfig exists without the named local cluster")
    execute("up", root)


def main(argv: list[str] | None = None) -> int:
    """Preview or execute the requested lifecycle action."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=ACTIONS)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--confirm-delete")
    parser.add_argument("--state-root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    try:
        load_profile()
        state_root = normalize_state_root(args.state_root)
        if args.execute:
            if args.action == "ensure":
                ensure(state_root)
            else:
                execute(args.action, state_root, args.confirm_delete)
        else:
            if args.action == "ensure":
                print(json.dumps(["kind", "get", "clusters"]))
                print("Execution creates the missing named cluster or validates the existing one.")
            else:
                for command in commands(args.action, state_root):
                    print(json.dumps(command))
            print("Preview only. Add --execute to operate the selected local substrate.")
    except (OSError, ValueError, yaml.YAMLError) as error:
        print(f"Local kind lifecycle error: {error}")
        return 1
    return 0
