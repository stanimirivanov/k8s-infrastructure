"""Resume deletion by immutable ID, then remove the owner last."""

import re
import stat
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

type _Record = dict[str, Any]


@dataclass(frozen=True)
class Removal:
    """Bind the selected target's checked state readers and Docker operations.

    The loader validates profile, nonce and transition history and accepts
    absent configuration only for a deleting journal after credential removal.
    """

    name: str
    context: str
    path: Callable[[str], Path]
    load: Callable[[], _Record]
    authorize: Callable[[], _Record]
    save: Callable[[_Record], None]
    endpoint: Callable[[], str]
    clusters: Callable[[], list[str]]
    command: Callable[[list[str]], str]
    inspect: Callable[[str, str], _Record]

    def down(self, confirmation: str | None) -> None:
        """Require confirmation and prove absence before discarding private evidence."""
        if confirmation != self.name:
            raise ValueError(
                "Deletion requires exact --confirm-delete target name; cluster-local data is lost"
            )
        if not self.path("owner.json").exists():
            self._already_removed()
            return
        record = self._journal()
        pending = self._files()
        self._remove_nodes(record, cleanup_only="kubeconfig" not in pending)
        self._absent()
        if self.endpoint() != record["endpoint"] or self.load() != record:
            raise ValueError("Removal identity changed during final cleanup")
        while pending:
            if self._files() != pending:
                raise ValueError("Private files changed during final cleanup")
            suffix = next(iter(pending))
            self.path(suffix).unlink()
            del pending[suffix]

    def _remove_nodes(self, record: _Record, *, cleanup_only: bool) -> None:
        survivors = []
        for name, node_id in record["nodeIds"].items():
            if self._present(node_id):
                if cleanup_only:
                    raise ValueError("Recorded node remains during final cleanup")
                if self.inspect(node_id, name)["id"] != node_id:
                    raise ValueError("Removal journal node identity changed")
                survivors.append(node_id)
        for node_id in survivors:
            if self.load() != record:
                raise ValueError("Removal ownership changed; inspect retained state")
            self._docker("rm", "--force", "--volumes", node_id)

    def _files(self) -> dict[str, tuple[int, int, int]]:
        pending = {}
        for suffix in ("kubeconfig", "kind.yaml", "owner.json"):
            try:
                info = self.path(suffix).lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("Expected ordinary private state files")
            pending[suffix] = (info.st_dev, info.st_ino, info.st_ctime_ns)
        return pending

    def _journal(self) -> _Record:
        record = self.load()
        if record["phase"] != "deleting":
            if not self.path("kubeconfig").exists():
                raise ValueError("Missing consumer kubeconfig before deletion")
            if self.authorize() != record or self.load() != record:
                raise ValueError("Ownership changed before removal; inspect retained state")
            record["phase"] = "deleting"
            self.save(record)
        elif self.endpoint() != record["endpoint"]:
            raise ValueError("Docker endpoint changed during removal recovery")
        if not isinstance(record["incarnation"], str):
            raise ValueError("Removal journal lacks a verified cluster incarnation")
        try:
            uuid.UUID(record["incarnation"])
        except ValueError:
            raise ValueError("Invalid removal journal incarnation") from None
        nodes = record["nodeIds"]
        if set(nodes) != {f"{self.name}-control-plane", f"{self.name}-worker"}:
            raise ValueError("Removal journal lacks the complete verified node identity")
        if (
            any(
                not isinstance(node, str) or not re.fullmatch("[a-f0-9]{64}", node)
                for node in nodes.values()
            )
            or len(set(nodes.values())) != 2
        ):
            raise ValueError("Invalid immutable node identity in removal journal")
        return record

    def _docker(self, *args: str) -> str:
        return self.command(["docker", "--context", self.context, *args]).strip()

    def _query(self, selector: str) -> str:
        return self._docker(
            "ps", "--all", "--no-trunc", "--filter", selector, "--format", "{{.ID}}"
        )

    def _present(self, node_id: str) -> bool:
        observed = self._query(f"id={node_id}")
        if observed and observed != node_id:
            raise ValueError("Node identity changed during removal")
        return bool(observed)

    def _absent(self) -> None:
        if self.name in self.clusters():
            raise ValueError("A named cluster remains; never delete replacement containers")
        if self._query(f"label=io.x-k8s.kind.cluster={self.name}") or self._query(
            f"name=^/{re.escape(self.name)}-(control-plane|worker)$"
        ):
            raise ValueError("Owned node containers remain; retaining private ownership state")

    def _already_removed(self) -> None:
        if any(
            self.path(suffix).exists() for suffix in ("kubeconfig", "kind.yaml", "transition.json")
        ):
            raise ValueError("Incomplete or foreign consumer identity; refusing adoption/repair")
        self.endpoint()
        self._absent()
