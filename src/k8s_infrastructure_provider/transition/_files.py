"""Run fixed node scripts for versioned backups and guarded writes."""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass

import yaml

from ..capacity import Repair  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ._review import Document, digest, encoded

# Pass private configuration on stdin. Limit the command to fixed
# shell text and validated positional hex arguments.
PREFIX = """set -eu
umask 077
set -C
case "$1" in *[!a-f0-9]*|'') exit 1;; esac
test "${#1}" -eq 32
p=/var/lib/kubelet/config.yaml
b=/var/lib/kubelet/config.profile-transition-$1.before.yaml
n=/var/lib/kubelet/config.profile-transition-$1.next
test ! -L /var/lib/kubelet
test ! -L "$p"
test -f "$p"
test "$(stat -c %s "$p")" -le 65536
test ! -L "$b"
test ! -L "$n"
"""
REPAIR_HASH = (
    PREFIX
    + """o=/var/lib/kubelet/config.before-allocatable.yaml
test ! -L "$o"
test -f "$o"
test "$(stat -c %s "$o")" -le 65536
sha256sum "$o"
"""
)
PREFLIGHT = (
    PREFIX
    + """test ! -e "$b"
test ! -e "$n"
test "$(sha256sum "$p" | cut -d ' ' -f 1)" = "$2"
"""
)
BACKUP = (
    PREFIX
    + """test ! -e "$n"
test "$(sha256sum "$p" | cut -d ' ' -f 1)" = "$2"
if test -e "$b"; then
    test "$3" = recover
    test -f "$b"
    test "$(stat -c %s "$b")" -le 65536
    test "$(stat -c %a "$b")" = 600
    test "$(sha256sum "$b" | cut -d ' ' -f 1)" = "$2"
else
    cat "$p" > "$b"
    chmod 600 "$b"
    test "$(sha256sum "$b" | cut -d ' ' -f 1)" = "$2"
fi
"""
)
WRITE = (
    PREFIX
    + """test -f "$b"
test "$(stat -c %s "$b")" -le 65536
test "$(stat -c %a "$b")" = 600
test "$(sha256sum "$b" | cut -d ' ' -f 1)" = "$2"
current=$(sha256sum "$p" | cut -d ' ' -f 1)
if test "$current" = "$3"; then
    test ! -e "$n"
    exit 0
fi
test "$current" = "$2"
if test -e "$n"; then
    test "$4" = recover
    test -f "$n"
else
    cat > "$n"
    chmod 600 "$n"
fi
test "$(stat -c %s "$n")" -le 65536
test "$(sha256sum "$n" | cut -d ' ' -f 1)" = "$3"
chmod 600 "$n"
test ! -L "$p"
test "$(sha256sum "$p" | cut -d ' ' -f 1)" = "$2"
mv -T -- "$n" "$p"
"""
)
VERIFY_PATHS = (
    PREFIX
    + """test -f "$b"
test "$(stat -c %s "$b")" -le 65536
test "$(stat -c %a "$b")" = 600
test "$(sha256sum "$b" | cut -d ' ' -f 1)" = "$2"
if test "$3" != write-intent; then
    test ! -e "$n"
fi
"""
)
READ_BACKUP = (
    PREFIX
    + """test -f "$b"
test "$(stat -c %s "$b")" -le 65536
test "$(stat -c %a "$b")" = 600
sha256sum "$b"
base64 --wrap=0 "$b"
"""
)


@dataclass
class NodeFiles:
    """Keep versioned, node-local backup operations on the capacity runner."""

    capacity: Repair
    PREFIX = PREFIX
    REPAIR_HASH = REPAIR_HASH
    PREFLIGHT = PREFLIGHT
    BACKUP = BACKUP
    WRITE = WRITE
    VERIFY_PATHS = VERIFY_PATHS
    READ_BACKUP = READ_BACKUP

    def execute(
        self,
        target: Target,
        node_id: str,
        script: str,
        operation: str,
        *arguments: str,
        data: bytes | None = None,
    ) -> str:
        """Run a fixed transaction against the reviewed container ID."""
        if not re.fullmatch("[a-f0-9]{64}", node_id) or not re.fullmatch("[a-f0-9]{32}", operation):
            raise ValueError("Invalid immutable node/operation identity")
        return self.capacity.lifecycle.runtime.command(
            target,
            [
                "docker",
                "--context",
                target.docker_context,
                "exec",
                *(["-i"] if data is not None else []),
                node_id,
                "sh",
                "-ceu",
                script,
                "profile-transition",
                operation,
                *arguments,
            ],
            input_data=data,
        )

    def backup_configuration(
        self, target: Target, node_id: str, operation: str, expected: str
    ) -> Document:
        """Check predecessor bytes before deriving successor policy."""
        raw = self.execute(target, node_id, READ_BACKUP, operation)
        line, separator, body = raw.partition("\n")
        if not separator or not line.split() or line.split()[0] != expected:
            raise ValueError("Versioned predecessor backup does not match reviewed hash")
        content = base64.b64decode(body, validate=True)
        if len(content) > 65536 or digest(content) != expected:
            raise ValueError("Versioned predecessor backup changed during read")
        value = yaml.safe_load(content)
        if not isinstance(value, dict):
            raise ValueError("Invalid predecessor backup configuration")
        return value

    def current_hash(self, target: Target, node_id: str) -> str:
        """Hash the original bounded configuration."""
        return self.capacity.read_configuration(target, node_id)[0]

    def write(
        self, target: Target, node: Document, operation: str, desired: Document, *, recovery: bool
    ) -> None:
        """Replace only the reviewed predecessor or a verified staged write."""
        data = encoded(desired)
        self.execute(
            target,
            node["containerId"],
            WRITE,
            operation,
            node["oldConfigSha256"],
            digest(data),
            "recover" if recovery else "apply",
            data=data,
        )

    def repair_hash(self, target: Target, node_id: str, operation: str) -> str:
        """Identify the original repair backup without disclosing its contents."""
        output = self.execute(target, node_id, REPAIR_HASH, operation).split()
        if not output or not re.fullmatch("[a-f0-9]{64}", output[0]):
            raise ValueError("Cannot bind original repair backup")
        return output[0]

    def verify(self, target: Target, journal: Document, role: str) -> None:
        """Check backup, staged paths and permitted hashes for the current intention."""
        stage = journal["stages"][role]
        evidence = journal["request"]["nodes"][role]
        if (
            self.repair_hash(target, evidence["containerId"], journal["request"]["operationId"])
            != journal["repairBackupHashes"][role]
        ):
            raise ValueError("Original repair backup changed during transition")
        if journal["phase"] in {"nodes", "finalizing", "complete"}:
            self.execute(
                target,
                evidence["containerId"],
                self.VERIFY_PATHS,
                journal["request"]["operationId"],
                evidence["oldConfigSha256"],
                stage,
            )
        observed = self.current_hash(target, evidence["containerId"])
        hashes = (
            {evidence["oldConfigSha256"]}
            if stage in {"pending", "cap-intent"}
            else {journal["desiredHashes"][role]}
            if stage in {"restart-intent", "verified"}
            else {evidence["oldConfigSha256"], journal["desiredHashes"][role]}
        )
        if observed not in hashes:
            raise ValueError("Node config differs from the recorded transition phase")
