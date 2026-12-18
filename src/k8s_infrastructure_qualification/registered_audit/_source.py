"""Inspect the registered control plane through the caller's bounded runtime."""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ._projection import _is_uid
from ._scope import AUDIT_LOG_MAX_MIB, MAX_LOG_BYTES, MAX_SLICE_BYTES, Document


class Target(Protocol):
    """Connection attributes supplied by the registered launcher."""

    @property
    def name(self) -> str: ...
    @property
    def docker_host(self) -> str: ...
    @property
    def consumer(self) -> str: ...
    @property
    def directory(self) -> Path: ...


class Client(Protocol):
    """A connection bound to the approved cluster incarnation."""

    @property
    def kube_system_uid(self) -> str | None: ...


class Runtime[T, C](Protocol):
    """Bound commands and identify the current cluster."""

    def command(self, target: C, args: list[str], *, input_data: bytes | None = None) -> str: ...
    def incarnation(self, target: T) -> str: ...
    def deadline(self, seconds: int) -> AbstractContextManager[object]: ...


AUDIT_DIR = "/var/log/qualification-audit"
AUDIT_FILE = AUDIT_DIR + "/audit.log"
POLICY_FILE = "/etc/kubernetes/qualification-audit-policy.json"
AUDIT_FLAGS = {
    f"--audit-policy-file={POLICY_FILE}",
    f"--audit-log-path={AUDIT_FILE}",
    "--audit-log-mode=blocking-strict",
    "--audit-log-format=json",
    f"--audit-log-maxsize={AUDIT_LOG_MAX_MIB}",
    "--audit-log-maxbackup=4",
    "--audit-log-maxage=1",
}
AUDIT_ENTRY = re.compile(r"audit(?:-[0-9T.:-]+)?\.log(?:\.gz)?")
FILE_INVENTORY = """
test -d "$1" && test ! -L "$1"
for path in "$1"/*; do
    test -f "$path" && test ! -L "$path" || exit 1
    printf '%s ' "${path##*/}"
    stat -c '%d:%i %s %u %a' -- "$path"
done
"""


def audit_metrics(metrics: str) -> tuple[int, str]:
    """Require a running audit counter and no native audit failures."""
    events = re.findall(r"^apiserver_audit_event_total ([0-9]+)$", metrics, re.MULTILINE)
    process = re.findall(
        r"^process_start_time_seconds ([0-9]+(?:\.[0-9]+)?(?:e[+\-]?[0-9]+)?)$",
        metrics,
        re.MULTILINE,
    )
    # The label vector has no series until a backend reports its first error.
    error_series = [
        line for line in metrics.splitlines() if line.startswith("apiserver_audit_error_total")
    ]
    if (
        len(events) != 1
        or len(process) != 1
        or any(
            not re.fullmatch(r'apiserver_audit_error_total\{plugin="[^"\n]+"\} 0', line)
            for line in error_series
        )
    ):
        raise ValueError("API server audit metrics are unavailable or report audit loss")
    return int(events[0]), process[0]


@dataclass(frozen=True)
class LogSnapshot:
    """Bind a file byte boundary and its retained native rotations."""

    identity: str
    size: int
    rotated: tuple[str, ...]

    def unchanged_from(self, start: LogSnapshot) -> None:
        """Refuse an unverifiable interval before accepting a read."""
        if (
            self.size > MAX_LOG_BYTES
            or self.identity != start.identity
            or self.rotated != start.rotated
            or self.size < start.size
            or self.size - start.size > MAX_SLICE_BYTES
        ):
            raise ValueError("Native audit slice rotated, shrank or exceeded its byte bound")


@dataclass(frozen=True)
class NativeSource[T: Target, C: Client]:
    """Bind the API server, approved policy and native file to one node."""

    runtime: Runtime[T, C]
    client: Callable[[T], C]
    get: Callable[[T, str, str, str], Document]
    save: Callable[[Path, bytes], None]

    def _docker(self, target: T, args: list[str]) -> str:
        client = self.client(target)
        return self.runtime.command(client, ["docker", "--host", target.docker_host, *args])

    def control_plane(self, target: T) -> str:
        """Verify the running kind node identity."""
        name = target.name + "-control-plane"
        inspected = json.loads(self._docker(target, ["inspect", "--type", "container", name]))
        try:
            [node] = inspected
            labels = node["Config"]["Labels"]
            node_id = node["Id"]
            if (
                node["Name"] != "/" + name
                or labels.get("io.x-k8s.kind.cluster") != target.name
                or labels.get("io.x-k8s.kind.role") != "control-plane"
                or node["State"]["Running"] is not True
                or not isinstance(node_id, str)
                or not re.fullmatch(r"[0-9a-f]{64}", node_id)
            ):
                raise ValueError
        except (AttributeError, TypeError, KeyError, ValueError):
            raise ValueError("Registered control-plane Docker identity differs") from None
        return node_id

    def check_apiserver(self, target: T, node: str, expected_policy: str) -> str:
        """Bind live policy, flags and server UID to the selected node."""
        expected_uid = self.client(target).kube_system_uid
        if self.runtime.incarnation(target) != expected_uid:
            raise ValueError("Registered audit target identity differs")
        if self.control_plane(target) != node:
            raise ValueError("Registered control plane identity changed")
        policy_hash = self._docker(target, ["exec", node, "sha256sum", "--", POLICY_FILE]).split()
        if policy_hash != [expected_policy, POLICY_FILE]:
            raise ValueError("Live native audit policy differs from the approved bytes")
        pod = self.get(
            target, "kube-system", "pod", "kube-apiserver-" + target.name + "-control-plane"
        )
        try:
            [container] = pod["spec"]["containers"]
            flags = [
                argument
                for argument in [*container["command"], *container.get("args", [])]
                if argument.startswith("--audit-")
            ]
            apiserver_uid = pod["metadata"]["uid"]
            if (
                set(flags) != AUDIT_FLAGS
                or len(flags) != len(AUDIT_FLAGS)
                or container["name"] != "kube-apiserver"
                or pod["spec"]["nodeName"] != target.name + "-control-plane"
                or not _is_uid(apiserver_uid)
            ):
                raise ValueError
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ValueError(
                "Live API server audit settings differ from the approved policy"
            ) from None
        return apiserver_uid

    def log_snapshot(self, target: T, node: str) -> LogSnapshot:
        """Read private file metadata and retained rotations."""
        output = self._docker(
            target, ["exec", node, "sh", "-ceu", FILE_INVENTORY, "audit", AUDIT_DIR]
        )
        files = output.splitlines()
        if not 1 <= len(files) <= 5:
            raise ValueError("Native audit file inventory is unavailable or oversized")
        active = None
        rotated = []
        for row in files:
            fields = row.split()
            if len(fields) != 5:
                raise ValueError("Invalid native audit file metadata")
            name, identity, size, owner, mode = fields
            if (
                not AUDIT_ENTRY.fullmatch(name)
                or not re.fullmatch(r"[0-9]+:[0-9]+", identity)
                or not re.fullmatch(r"[0-9]+", size)
                or owner != "0"
                or mode != "600"
            ):
                raise ValueError("Native audit files lack the expected private identity or mode")
            if name == "audit.log":
                active = (identity, int(size))
            else:
                rotated.append(row)
        if active is None:
            raise ValueError("Native audit active log is absent")
        return LogSnapshot(*active, tuple(sorted(rotated)))

    def read_range(self, target: T, node: str, offset: int, count: int) -> bytes:
        """Read exactly the requested bounded byte interval."""
        if offset < 0 or offset + count > MAX_LOG_BYTES or not 0 <= count <= MAX_SLICE_BYTES:
            raise ValueError("Invalid native audit log range")
        # Encode bytes before crossing the text-only command runner. A fixed-size
        # range can otherwise split a UTF-8 character inside a native Event.
        output = self._docker(
            target,
            [
                "exec",
                node,
                "bash",
                "-o",
                "pipefail",
                "-c",
                'dd if="$1" iflag=skip_bytes,count_bytes skip="$2" count="$3" status=none '
                "| base64 --wrap=0",
                "audit-range",
                AUDIT_FILE,
                str(offset),
                str(count),
            ],
        )
        data = base64.b64decode(output, validate=True)
        if len(data) != count:
            raise ValueError("Native audit log range changed during the read")
        return data
