"""Produce the disposable suspended Job and read-only refresh witness."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Protocol

from ._evidence import _native_log, approved_scope, receipt
from ._projection import _is_uid, verify_capture
from ._scope import (
    CASES,
    CREATOR,
    DENIED,
    JOB,
    NATIVE_CAPTURE,
    READER,
    WINDOW_SECONDS,
    AuditScope,
    Document,
)
from ._source import Client, LogSnapshot, NativeSource, Target, audit_metrics


class _Kube[T, C](Protocol):
    def __call__(
        self,
        target: T | C,
        args: list[str],
        documents: list[Document] | None = None,
        *,
        request_timeout: int = 30,
        input_data: bytes | None = None,
    ) -> str: ...


@dataclass(frozen=True)
class Witness[T: Target, C: Client]:
    """Run the native qualification with the selected provider adapters."""

    source: NativeSource[T, C]
    kube: _Kube[T, C]
    resource: Callable[..., Document]
    binding: Callable[[str, str, str, str, str], Document]
    create_identified: Callable[[T, Document], Document]
    uid_delete: Callable[[T, Document], None]
    token_client: Callable[[C, str, str, Path], C]
    command_failure: type[Exception]
    label: str
    probe_image: str

    def _binding(
        self, namespace: str, account_namespace: str, role: str, rules: list[Document]
    ) -> list[Document]:
        return [
            self.resource("Role", role, namespace, rules=rules),
            self.binding(role, namespace, role, role, account_namespace),
        ]

    def _install_fixtures(self, target: T, scope: AuditScope, created: list[Document]) -> None:
        spaces = tuple(dict.fromkeys((scope.namespace, scope.creator_namespace)))
        if any(self.source.get(target, name, "namespace", name) for name in spaces):
            raise ValueError("Neutral audit qualification requires vacant approved namespaces")
        for name in spaces:
            try:
                item = self.create_identified(target, self.resource("Namespace", name, None))
            except ValueError:
                raise ValueError(
                    "Neutral audit namespace was not created with its approved identity"
                ) from None
            if not _is_uid(item["metadata"].get("uid")):
                raise ValueError(
                    "Neutral audit namespace was not created with its approved identity"
                )
            created.append(item)
        self.kube(
            target,
            ["create", "-f", "-"],
            [
                self.resource(
                    "ServiceAccount",
                    CREATOR,
                    scope.creator_namespace,
                    automountServiceAccountToken=False,
                ),
                self.resource(
                    "ServiceAccount", READER, scope.namespace, automountServiceAccountToken=False
                ),
                *self._binding(
                    scope.namespace,
                    scope.creator_namespace,
                    CREATOR,
                    [
                        {"apiGroups": ["batch"], "resources": ["jobs"], "verbs": ["create"]},
                    ],
                ),
                *self._binding(
                    scope.namespace,
                    scope.namespace,
                    READER,
                    [
                        {
                            "apiGroups": ["batch"],
                            "resources": ["jobs"],
                            "resourceNames": [JOB],
                            "verbs": ["get"],
                        },
                        {"apiGroups": [""], "resources": ["configmaps", "pods"], "verbs": ["list"]},
                    ],
                ),
            ],
        )

    def _raw_create(self, client: C, uri: str, body: Document) -> str:
        return self.kube(
            client,
            ["create", "--raw", uri, "-f", "-"],
            request_timeout=5,
            input_data=json.dumps(body).encode(),
        )

    def _create_job(self, target: T, creator: C, scope: AuditScope) -> str:
        job = self.resource(
            "Job",
            JOB,
            scope.namespace,
            apiVersion="batch/v1",
            spec={
                "backoffLimit": 0,
                "activeDeadlineSeconds": 60,
                # The audit witness allocates a real UID without starting a workload.
                "suspend": True,
                "template": {
                    "spec": {
                        "restartPolicy": "Never",
                        "automountServiceAccountToken": False,
                        "securityContext": {
                            "runAsNonRoot": True,
                            "runAsUser": 10001,
                            "seccompProfile": {"type": "RuntimeDefault"},
                        },
                        "nodeSelector": {
                            self.label: target.consumer,
                            "k8s-infrastructure.io/role": "worker",
                        },
                        "containers": [
                            {
                                "name": "probe",
                                "image": self.probe_image,
                                "command": ["python", "-I", "-c", "pass"],
                                "securityContext": {
                                    "allowPrivilegeEscalation": False,
                                    "capabilities": {"drop": ["ALL"]},
                                },
                            }
                        ],
                    }
                },
            },
        )
        response = json.loads(self._raw_create(creator, scope.jobs, job))
        live = self.source.get(target, scope.namespace, "job", JOB)
        uid = live.get("metadata", {}).get("uid")
        if not _is_uid(uid) or response["metadata"].get("uid") != uid:
            raise ValueError(
                "Synthetic Job response and independent live read had different identity"
            )
        return uid

    def _denied_controls(self, reader: C) -> None:
        control = self.resource("ConfigMap", "neutral-write-control", "default")
        for uri in (DENIED, DENIED + "?dryRun=All"):
            try:
                self._raw_create(reader, uri, control)
            except self.command_failure as error:
                if getattr(error, "denial", None) != ("authorization", "forbidden"):
                    raise
            else:
                raise ValueError(
                    "Unexpected write permission for the read-only neutral audit identity"
                )

    def _refresh(self, reader: C, scope: AuditScope, case: str, uid: str) -> None:
        with self.source.runtime.deadline(WINDOW_SECONDS):
            for index, (_, uri) in enumerate(scope.window(case, uid)):
                result = json.loads(self.kube(reader, ["get", "--raw", uri], request_timeout=5))
                if index == 1 and result.get("metadata", {}).get("uid") != uid:
                    raise ValueError("Native neutral status read returned a different Job UID")

    def _capture_evidence(
        self, target: T, node: str, start: LogSnapshot, scope: AuditScope, uid: str
    ) -> tuple[Document, bytes, LogSnapshot]:
        # ResponseComplete may follow the receipt of the final byte by kubectl.
        deadline = time.monotonic() + 5
        while True:
            end = self.source.log_snapshot(target, node)
            end.unchanged_from(start)
            data = self.source.read_range(target, node, start.size, end.size - start.size)
            self.source.log_snapshot(target, node).unchanged_from(end)
            try:
                return verify_capture(data, scope, uid), data, end
            except ValueError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.1)

    def _witness(
        self, target: T, scope: AuditScope, digest: str, node: str, apiserver_uid: str
    ) -> Document:
        primary = self.source.client(target)
        # The launcher's transient runtime also removes the token clients after a hard stop.
        with TemporaryDirectory(prefix=".audit-clients.") as path:
            creator = self.token_client(
                primary, scope.creator_namespace, CREATOR, Path(path) / CREATOR
            )
            reader = self.token_client(primary, scope.namespace, READER, Path(path) / READER)
            before, process_identity = audit_metrics(
                self.kube(target, ["get", "--raw", "/metrics"])
            )
            start = self.source.log_snapshot(target, node)
            if start.size and self.source.read_range(target, node, start.size - 1, 1) != b"\n":
                raise ValueError("Native audit log does not start on a complete record boundary")
            uid = self._create_job(target, creator, scope)
            self._denied_controls(reader)
            for case in CASES:
                self._refresh(reader, scope, case, uid)
            summary, data, end = self._capture_evidence(target, node, start, scope, uid)
            after, final_process = audit_metrics(self.kube(target, ["get", "--raw", "/metrics"]))
            self.source.log_snapshot(target, node).unchanged_from(end)
            if (
                self.source.check_apiserver(target, node, digest) != apiserver_uid
                or final_process != process_identity
                or after <= before
            ):
                raise ValueError("Native audit completeness could not be established")
        self.source.save(target.directory / NATIVE_CAPTURE, data)

        native = _native_log(node, apiserver_uid, start.identity, start.size, data)
        return receipt(scope, digest, native, summary)

    def qualify(self, target: T, approved_policy: Path) -> Document:
        """Witness native Job admission and two read-only refreshes under the target lock."""
        scope, digest = approved_scope(approved_policy)
        node = self.source.control_plane(target)
        apiserver_uid = self.source.check_apiserver(target, node, digest)
        created: list[Document] = []
        try:
            self._install_fixtures(target, scope, created)
            evidence = self._witness(target, scope, digest, node, apiserver_uid)
        finally:
            if (
                created
                and self.source.runtime.incarnation(target)
                != self.source.client(target).kube_system_uid
            ):
                raise ValueError("Audit fixture cleanup requires the original cluster UID")
            for namespace in reversed(created):
                self.uid_delete(target, namespace)
                self.kube(
                    target,
                    [
                        "wait",
                        "--for=delete",
                        f"namespace/{namespace['metadata']['name']}",
                        "--timeout=120s",
                    ],
                )
        return evidence
