"""Translate only kind v0.31.0 Linux node requests to stopped Docker creates."""

import re
from typing import Any

_TMP = "/tmp"  # noqa: S108  Container mount target, never a host temporary path.
_OVERRIDES = {
    _TMP: f"{_TMP}:size=268435456",
    "/run": "/run:size=134217728",
    "--restart=on-failure:1": "--restart=no",
}

INSPECT = (
    '{"id":{{json .Id}},"name":{{json .Name}},'
    '"cluster":{{json (index .Config.Labels "io.x-k8s.kind.cluster")}},'
    '"role":{{json (index .Config.Labels "io.x-k8s.kind.role")}},'
    '"image":{{json .Config.Image}},"memory":{{json .HostConfig.Memory}},'
    '"swap":{{json .HostConfig.MemorySwap}},"cpu":{{json .HostConfig.NanoCpus}},'
    '"pids":{{json .HostConfig.PidsLimit}},"running":{{json .State.Running}},'
    '"startedAt":{{json .State.StartedAt}},"restartCount":{{json .RestartCount}},'
    '"ports":{{if .HostConfig.PortBindings}}{{json .HostConfig.PortBindings}}{{else}}{}{{end}}}'
)


def node_arguments(args: list[str], selection: dict[str, Any]) -> tuple[str, list[str]]:
    """Accept the exact native Linux IPv4, no-proxy, two-node pinned protocol."""
    if len(args) < 4 or args[:2] != ["run", "--name"]:
        raise ValueError("Unsupported Docker creation protocol")
    name = args[2]
    if name not in selection["nodes"]:
        raise ValueError("Foreign or helper container creation refused")
    node = selection["nodes"][name]
    if (
        selection["version"] != 1
        or node["role"] not in ("control-plane", "worker")
        or name != f"{selection['target']}-{node['role']}"
    ):
        raise ValueError("Unsupported node policy")
    expected = [
        "run",
        "--name",
        name,
        "--hostname",
        name,
        "--label",
        f"io.x-k8s.kind.role={node['role']}",
        "--privileged",
        "--security-opt",
        "seccomp=unconfined",
        "--security-opt",
        "apparmor=unconfined",
        "--tmpfs",
        _TMP,
        "--tmpfs",
        "/run",
        "--volume",
        "/var",
        "--volume",
        "/lib/modules:/lib/modules:ro",
        "-e",
        "KIND_EXPERIMENTAL_CONTAINERD_SNAPSHOTTER",
        "--detach",
        "--tty",
        "--label",
        f"io.x-k8s.kind.cluster={selection['target']}",
        "--net",
        "kind",
        "--restart=on-failure:1",
        "--init=false",
        "--cgroupns=private",
    ]
    # kind v0.31.0 emits /TCP. Docker PortBindings and older replays use /tcp.
    # Normalize only the listener slot before checking the entire command.
    index = len(expected)
    if len(args) > index and args[index].endswith("/TCP"):
        args = args.copy()
        args[index] = args[index].removesuffix("/TCP") + "/tcp"
    if node["role"] == "control-plane":
        if (
            len(args) <= index
            or not re.fullmatch(r"--publish=127\.0\.0\.1:[1-9][0-9]{0,4}:6443/tcp", args[index])
            or int(args[index].split(":")[1]) > 65535
        ):
            raise ValueError("Unexpected API listener protocol")
        expected += [args[index], "-e", "KUBECONFIG=/etc/kubernetes/admin.conf"]
    elif "httpsPort" in selection:
        expected.append(f"--publish=127.0.0.1:{selection['httpsPort']}:8443/tcp")
    expected.append(selection["image"])
    if args != expected:
        raise ValueError("Pinned kind node creation protocol changed; no uncapped fallback")
    return name, _create(args, node)


def _create(args: list[str], node: dict[str, Any]) -> list[str]:
    converted = [_OVERRIDES.get(arg, arg) for arg in args[1:-1] if arg != "--detach"]
    return [
        "create",
        *converted,
        "--pull=never",
        "--cpus",
        str(node["cpus"]),
        "--memory",
        str(node["memoryBytes"]),
        "--memory-swap",
        str(node["memoryBytes"]),
        "--pids-limit",
        "2048",
        "--log-driver",
        "local",
        "--log-opt",
        "max-size=10m",
        "--log-opt",
        "max-file=3",
        args[-1],
    ]
