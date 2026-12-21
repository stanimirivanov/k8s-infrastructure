"""Guard Workflow submission and GitOps writes with observed admission decisions."""

from __future__ import annotations

import json
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .. import contains, reference  # noqa: TID252  Use the selected archive.
from ..delegated_argo import Delegation, compat  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ..runtime import CommandFailure  # noqa: TID252  Use the selected archive.

type Document = dict[str, Any]


resource = compat.resource
stamp = compat.stamp
verify_ownership = compat.verify_ownership
verify_security = compat.verify_security
FENCE_CONFIG = "argo-lifecycle-fence"
ACTIVATION_SECONDS = 30


def policy_name(delegation: Delegation) -> str:
    return f"{delegation.consumer}-argo-lifecycle-fence"


def gitops_policy_name(delegation: Delegation) -> str:
    return f"{delegation.consumer}-argo-restore-gitops"


def documents_for(delegation: Delegation) -> list[Document]:
    """Build closed admission policies for this delegation only."""
    documents = [
        resource("ConfigMap", FENCE_CONFIG, delegation.controllers, data={"mode": "closed"})
    ]
    for name, namespace, operations, resources, allowed in (
        (policy_name(delegation), delegation.managed, ["CREATE"], ["workflows"], ["open"]),
        (
            gitops_policy_name(delegation),
            delegation.gitops,
            ["CREATE", "UPDATE", "DELETE"],
            ["applications", "applicationsets"],
            ["closed", "open"],
        ),
    ):
        documents.extend(
            [
                resource(
                    "ValidatingAdmissionPolicy",
                    name,
                    None,
                    spec={
                        "failurePolicy": "Fail",
                        "paramKind": {"apiVersion": "v1", "kind": "ConfigMap"},
                        "matchConstraints": {
                            "namespaceSelector": {
                                "matchLabels": {"kubernetes.io/metadata.name": namespace}
                            },
                            "resourceRules": [
                                {
                                    "apiGroups": ["argoproj.io"],
                                    "apiVersions": ["v1alpha1"],
                                    "operations": operations,
                                    "resources": resources,
                                }
                            ],
                        },
                        "validations": [
                            {
                                "expression": "params != null && has(params.data) && 'mode' in params.data && params.data['mode'] in "
                                + json.dumps(allowed),
                                "message": "Minimal-demo Argo lifecycle has fenced this operation.",
                            }
                        ],
                    },
                ),
                resource(
                    "ValidatingAdmissionPolicyBinding",
                    name,
                    None,
                    spec={
                        "policyName": name,
                        "validationActions": ["Deny", "Audit"],
                        "paramRef": {
                            "name": FENCE_CONFIG,
                            "namespace": delegation.controllers,
                            "parameterNotFoundAction": "Deny",
                        },
                    },
                ),
            ]
        )
    return stamp(documents, delegation)


@dataclass(frozen=True)
class Fence:
    """Bind admission probes and guarded updates to the selected client."""

    kube: Callable[..., str]
    read_resources: Callable[[Target, list[Document]], dict[tuple[str, str, str | None], Document]]

    def read_fence(self, target: Target, delegation: Delegation) -> Document:
        """Reject missing policies, widened scope or an unknown fence mode."""
        expected = documents_for(delegation)
        found = self.read_resources(target, expected)
        for desired in expected:
            actual = found.get(reference(desired))
            if actual is None:
                raise ValueError("Argo lifecycle Workflow fence is missing")
            _check_fence(desired, actual)
        return found[reference(expected[0])]

    def is_closed(self, target: Target, delegation: Delegation) -> bool:
        return bool(self.read_fence(target, delegation)["data"]["mode"] != "open")

    def confirm_admission(self, target: Target, delegation: Delegation, closed: bool) -> None:  # noqa: FBT001  Legacy positional fence mode.
        """Exercise the real release identity without creating a Workload or Workflow."""
        ns = delegation.managed
        actor = f"system:serviceaccount:{ns}:release-releaser"
        workflow = {
            "apiVersion": "argoproj.io/v1alpha1",
            "kind": "Workflow",
            "metadata": {
                "name": f"argo-fence-probe-{secrets.token_hex(8)}",
                "namespace": ns,
                "labels": {"workflows.argoproj.io/controller-instanceid": delegation.consumer},
                "annotations": {"k8s-infrastructure.io/submitted-by": actor},
            },
            "spec": {
                "workflowTemplateRef": {"name": delegation.approved_templates[0]},
                "arguments": {
                    "parameters": [{"name": "release-digest", "value": "sha256:" + "0" * 64}]
                },
                "suspend": True,
            },
        }
        command = [
            f"--as={actor}",
            "--as-group=system:authenticated",
            "--as-group=system:serviceaccounts",
            f"--as-group=system:serviceaccounts:{ns}",
            "create",
            "--dry-run=server",
            "-f",
            "-",
        ]
        expected = ("admission", policy_name(delegation))
        self.await_admission(target, command, workflow, expected, closed)

    def confirm_gitops_frozen(self, target: Target, delegation: Delegation) -> None:
        application_spec = {
            "project": "default",
            "source": {"repoURL": "https://example.invalid/fence-probe", "path": "."},
            "destination": {"server": "https://kubernetes.default.svc"},
        }
        for kind, spec in (
            ("Application", application_spec),
            (
                "ApplicationSet",
                {
                    "generators": [{"list": {"elements": [{"name": "probe"}]}}],
                    "template": {"metadata": {"name": "probe"}, "spec": application_spec},
                },
            ),
        ):
            probe = resource(
                kind,
                f"argo-fence-probe-{secrets.token_hex(8)}",
                delegation.gitops,
                apiVersion="argoproj.io/v1alpha1",
                spec=spec,
            )
            self.await_admission(
                target,
                ["create", "--dry-run=server", "-f", "-"],
                probe,
                ("admission", gitops_policy_name(delegation)),
                denied=True,
            )

    def await_admission(
        self,
        target: Target,
        command: list[str],
        document: Document,
        expected: tuple[str, str],
        denied: bool,  # noqa: FBT001  Legacy positional admission expectation.
    ) -> None:
        deadline = time.monotonic() + ACTIVATION_SECONDS
        while True:
            try:
                self.kube(target, command, [document], request_timeout=3)
            except CommandFailure as error:
                if error.denial != expected:
                    raise
                if denied:
                    return
            else:
                if not denied:
                    return
            if time.monotonic() >= deadline:
                raise TimeoutError("Argo lifecycle fence admission did not reach requested mode")
            time.sleep(0.25)

    def set_closed(
        self,
        target: Target,
        delegation: Delegation,
        closed: bool,  # noqa: FBT001  Legacy positional fence mode.
        *,
        expected_uid: str | None = None,
        freeze_gitops: bool = False,
    ) -> None:
        """Patch only the observed fence version and verify admission."""
        before = self.read_fence(target, delegation)
        if expected_uid is not None and before["metadata"]["uid"] != expected_uid:
            raise ValueError("Argo lifecycle Workflow fence UID differs from receipt")
        if freeze_gitops and not closed:
            raise ValueError("Workflow submission must stay closed while restoring GitOps")
        mode = "restoring" if freeze_gitops else "closed" if closed else "open"
        prior = before["data"]["mode"]
        if prior != mode:
            metadata = before["metadata"]
            patch = [
                {"op": "test", "path": "/metadata/uid", "value": metadata["uid"]},
                {
                    "op": "test",
                    "path": "/metadata/resourceVersion",
                    "value": metadata["resourceVersion"],
                },
                {"op": "test", "path": "/data/mode", "value": prior},
                {"op": "replace", "path": "/data/mode", "value": mode},
            ]
            self.kube(
                target,
                [
                    "-n",
                    delegation.controllers,
                    "patch",
                    "configmap",
                    FENCE_CONFIG,
                    "--type=json",
                    "-p",
                    json.dumps(patch),
                ],
            )
        self.confirm_admission(target, delegation, closed)
        if freeze_gitops:
            self.confirm_gitops_frozen(target, delegation)
        after = self.read_fence(target, delegation)
        if after["metadata"]["uid"] != before["metadata"]["uid"] or after["data"]["mode"] != mode:
            raise ValueError("Argo lifecycle Workflow fence identity or mode changed")


def _check_fence(desired: Document, actual: Document) -> None:
    verify_ownership(desired, actual)
    if desired["kind"] == "ConfigMap":
        data = actual.get("data", {})
        if (
            set(data) != {"mode"}
            or data["mode"] not in {"open", "closed", "restoring"}
            or actual.get("immutable")
            or actual.get("binaryData")
        ):
            raise ValueError("Argo lifecycle Workflow fence mode differs")
    else:
        verify_security(desired, actual)
        if not contains(desired["spec"], actual["spec"]):
            raise ValueError("Argo lifecycle Workflow fence policy drifted")
        if desired["kind"] == "ValidatingAdmissionPolicy":
            match = actual["spec"]["matchConstraints"]
            if match.get("excludeResourceRules") or len(match["resourceRules"]) != 1:
                raise ValueError("Argo lifecycle Workflow fence has unreviewed exclusions")
