"""Exercise the API server and Workflow execution only on an explicit disposable target."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

type Document = dict[str, Any]


class Target(Protocol):
    """Selected consumer identity."""

    @property
    def consumer(self) -> str: ...


class Delegation(Target, Protocol):
    """Namespace and template authority under test."""

    @property
    def managed(self) -> str: ...
    @property
    def controllers(self) -> str: ...
    @property
    def gitops(self) -> str: ...
    @property
    def workload_namespaces(self) -> tuple[str, ...]: ...
    @property
    def approved_templates(self) -> tuple[str, ...]: ...


class Readiness(Protocol):
    """Bound the selected rollout and Workflow observations."""

    def workflow(self, namespace: str, name: str) -> None: ...
    def rollout(self, namespace: str, resource: str) -> None: ...


def _require_denial(error: ValueError, delegation: Delegation) -> None:
    if getattr(error, "denial", None) != ("admission", delegation.consumer + "-argo-submission"):
        raise error


FIXTURE = "provider-qualification-v1"
WORKFLOW = "provider-i02-qualification"


def submission(delegation: Delegation) -> Document:
    """Build a suspended request for the approved neutral template."""
    return {
        "apiVersion": "argoproj.io/v1alpha1",
        "kind": "Workflow",
        "metadata": {
            "name": WORKFLOW,
            "namespace": delegation.managed,
            "labels": {"workflows.argoproj.io/controller-instanceid": delegation.consumer},
            "annotations": {
                "k8s-infrastructure.io/submitted-by": f"system:serviceaccount:{delegation.managed}:release-releaser"
            },
        },
        "spec": {
            "workflowTemplateRef": {"name": FIXTURE},
            "arguments": {
                "parameters": [{"name": "release-digest", "value": "sha256:" + "1" * 64}]
            },
            "suspend": True,
        },
    }


@dataclass(frozen=True)
class Qualification[T: Target, D: Delegation]:
    """Collect live authorization evidence using injected, target-bound operations."""

    kube: Callable[..., str]
    health: Callable[[T, D], Document]
    readiness: Callable[[T], Readiness]
    version: Callable[[], str]

    def wait_workflow(self, target: T, delegation: D) -> None:
        """Stop on a terminal failure instead of spending the whole success deadline."""
        self.readiness(target).workflow(delegation.managed, WORKFLOW)

    def access(self, target: T, user: str, namespace: str, action: tuple[str, str, str]) -> bool:
        """Require an unambiguous SubjectAccessReview result."""
        group, name, verb = action
        review = {
            "apiVersion": "authorization.k8s.io/v1",
            "kind": "SubjectAccessReview",
            "spec": {
                "user": user,
                "resourceAttributes": {
                    "namespace": namespace,
                    "group": group,
                    "resource": name,
                    "verb": verb,
                },
            },
        }
        result = json.loads(self.kube(target, ["create", "-f", "-", "-o", "json"], [review]))
        if "items" in result:
            if len(result["items"]) != 1:
                raise ValueError("Authorization evaluation incomplete; no qualification pass")
            result = result["items"][0]
        status = result.get("status", {})
        if status.get("evaluationError") or not isinstance(status.get("allowed"), bool):
            raise ValueError("Authorization evaluation incomplete; no qualification pass")
        return bool(status["allowed"])

    def permission_checks(self, target: T, delegation: D) -> int:
        """Test positive and negative authority across controller and release identities."""
        ns = delegation.managed
        cases = [
            (ns, "release-releaser", ns, "argoproj.io", "workflows", "create", True),
            (ns, "release-releaser", ns, "argoproj.io", "workflowtemplates", "create", False),
            (ns, "release-releaser", ns, "", "pods", "create", False),
            (ns, "release-releaser", ns, "", "secrets", "get", False),
            (ns, "release-releaser", "kube-system", "argoproj.io", "workflows", "create", False),
            (ns, "release-approver", ns, "argoproj.io", "workflows", "patch", True),
            (ns, "release-approver", ns, "argoproj.io", "workflows", "create", False),
            (ns, "release-viewer", ns, "argoproj.io", "workflows", "get", True),
            (ns, "release-viewer", ns, "argoproj.io", "workflows", "create", False),
            (ns, "release-executor", ns, "argoproj.io", "workflowtaskresults", "create", True),
            (ns, "release-executor", ns, "", "secrets", "get", False),
            (ns, "release-executor", ns, "", "pods", "create", False),
            (
                "kube-system",
                "generic-garbage-collector",
                ns,
                "argoproj.io",
                "workflows",
                "patch",
                True,
            ),
            (
                delegation.controllers,
                "argo",
                delegation.workload_namespaces[0],
                "",
                "secrets",
                "get",
                False,
            ),
            (delegation.controllers, "argo", "kube-system", "", "secrets", "get", False),
            (
                delegation.gitops,
                "argocd-application-controller",
                delegation.workload_namespaces[0],
                "apps",
                "deployments",
                "create",
                True,
            ),
            (
                delegation.gitops,
                "argocd-application-controller",
                delegation.workload_namespaces[0],
                "rbac.authorization.k8s.io",
                "rolebindings",
                "create",
                False,
            ),
            (
                delegation.gitops,
                "argocd-application-controller",
                "perfeng-system",
                "",
                "secrets",
                "get",
                False,
            ),
        ]
        for account_ns, account, namespace, group, name, verb, expected in cases:
            if (
                self.access(
                    target,
                    f"system:serviceaccount:{account_ns}:{account}",
                    namespace,
                    (group, name, verb),
                )
                != expected
            ):
                raise ValueError("Delegated authorization positive/negative qualification failed")
        return len(cases)

    def admission_checks(self, target: T, delegation: D) -> int:
        """Pair every submission denial with a working positive control."""
        user = f"system:serviceaccount:{delegation.managed}:release-releaser"
        args = [f"--as={user}", "create", "--dry-run=server", "-f", "-", "-o", "name"]
        valid = submission(delegation)
        mutations = [
            {"entrypoint": "unapproved"},
            {"serviceAccountName": "argo"},
            {"podSpecPatch": '{"hostNetwork":true}'},
            {"volumes": [{"name": "escape", "hostPath": {"path": "/"}}]},
            {
                "templates": [
                    {"name": "escape", "container": {"image": "unapproved", "command": ["sh"]}}
                ]
            },
            {"workflowTemplateRef": {"name": "unapproved"}},
            {"workflowTemplateRef": {"name": FIXTURE, "clusterScope": True}},
            {"suspend": False},
            {"arguments": {"parameters": [{"name": "release-digest", "value": "unreviewed"}]}},
            {
                "arguments": {
                    "parameters": [
                        {
                            "name": "release-digest",
                            "valueFrom": {"configMapKeyRef": {"name": "escape", "key": "value"}},
                        }
                    ]
                }
            },
            {"archiveLogs": False},
            {
                "artifactGC": {
                    "strategy": "OnWorkflowCompletion",
                    "podSpecPatch": '{"hostNetwork":true}',
                }
            },
        ]
        for change in mutations:
            candidate = copy.deepcopy(valid)
            candidate["spec"].update(change)
            try:
                self.kube(target, args, [candidate])
            except ValueError as error:
                _require_denial(error, delegation)
                # A working positive control after each rejection prevents a broken
                # connection, missing API or unavailable cluster from counting as denial.
                self.kube(target, args, [valid])
            else:
                raise ValueError("Submission override was accepted; no qualification pass")
        return len(mutations)

    def qualify(self, target: T, delegation: D) -> Document:
        """Creates only the named neutral fixture; failures retain it for inspection."""
        if target.consumer != delegation.consumer or FIXTURE not in delegation.approved_templates:
            raise ValueError(
                "Qualify requires explicit provider-qualification-v1 in the reviewed template list"
            )
        result = self.health(target, delegation)
        permissions = self.permission_checks(target, delegation)
        return {
            **result,
            **self.qualify_owner_workflow(target, delegation),
            "authorizationCases": permissions,
        }

    def qualify_owner_workflow(self, target: T, delegation: D) -> Document:
        """Prove the managed template and separate submit and approve path."""
        if target.consumer != delegation.consumer or FIXTURE not in delegation.approved_templates:
            raise ValueError(
                "Qualify requires explicit provider-qualification-v1 in the reviewed template list"
            )
        denials = self.admission_checks(target, delegation)
        template = {
            "apiVersion": "argoproj.io/v1alpha1",
            "kind": "WorkflowTemplate",
            "metadata": {
                "name": FIXTURE,
                "namespace": delegation.managed,
                "labels": {"workflows.argoproj.io/controller-instanceid": delegation.consumer},
            },
            "spec": {
                "entrypoint": "probe",
                "serviceAccountName": "release-executor",
                "activeDeadlineSeconds": 300,
                "arguments": {"parameters": [{"name": "release-digest"}]},
                "templates": [
                    {
                        "name": "probe",
                        "container": {
                            "image": f"quay.io/argoproj/argocli:{self.version()}",
                            "command": ["argo", "version"],
                            "resources": {
                                "requests": {"cpu": "50m", "memory": "64Mi"},
                                "limits": {"cpu": "250m", "memory": "256Mi"},
                            },
                        },
                    }
                ],
            },
        }
        # create, never apply/adopt/overwrite a consumer's template or workflow.
        self.kube(target, ["create", "-f", "-"], [template])
        user = f"system:serviceaccount:{delegation.managed}:release-releaser"
        uid = self.kube(
            target,
            [f"--as={user}", "create", "-f", "-", "-o", "jsonpath={.metadata.uid}"],
            [submission(delegation)],
        ).strip()
        if not uid:
            raise ValueError("Neutral workflow creation lacks identity")
        self.kube(
            target,
            ["-n", delegation.controllers, "rollout", "restart", "deployment/workflow-controller"],
        )
        self.readiness(target).rollout(delegation.controllers, "deployment/workflow-controller")
        self._approve(target, delegation, uid)
        self.wait_workflow(target, delegation)
        self._verify(target, delegation, user, uid)
        self._recovery(target, delegation)
        return {
            "liveAuthorizationAndExecution": "observed",
            "admissionOverrideDenials": denials + 2,
            "controllerRestart": "observed",
            "fixtureWorkflow": WORKFLOW,
            "evidenceRetention": "cluster-local only; consumer durable evidence remains required",
        }

    def _approve(self, target: T, delegation: D, uid: str) -> None:
        approver = f"system:serviceaccount:{delegation.managed}:release-approver"
        command = [
            f"--as={approver}",
            "-n",
            delegation.managed,
            "patch",
            "workflow",
            WORKFLOW,
            "--type=merge",
        ]
        approval = {
            "metadata": {
                "uid": uid,
                "annotations": {"k8s-infrastructure.io/approved-by": approver},
            },
            "spec": {"suspend": False},
        }
        # The override must be the only difference from a valid approval.
        changed = approval | {"spec": {"suspend": False, "entrypoint": "escape"}}
        try:
            self.kube(target, [*command, "--dry-run=server", "-p", json.dumps(changed)])
        except ValueError as error:
            _require_denial(error, delegation)
            self.kube(target, [*command, "-p", json.dumps(approval)])
        else:
            raise ValueError("Approval changed the request; no qualification pass")

    def _verify(self, target: T, delegation: D, user: str, uid: str) -> None:
        approver = f"system:serviceaccount:{delegation.managed}:release-approver"
        accounts = self.kube(
            target,
            [
                "-n",
                delegation.managed,
                "get",
                "pods",
                "-l",
                f"workflows.argoproj.io/workflow={WORKFLOW}",
                "-o",
                "jsonpath={.items[*].spec.serviceAccountName}",
            ],
        )
        if set(accounts.split()) != {"release-executor"}:
            raise ValueError("Neutral workflow did not execute under the minimal identity")
        completed = json.loads(
            self.kube(target, ["-n", delegation.managed, "get", "workflow", WORKFLOW, "-o", "json"])
        )
        metadata = completed["metadata"]
        if (
            metadata.get("uid") != uid
            or metadata.get("deletionTimestamp")
            or completed.get("status", {}).get("phase") != "Succeeded"
        ):
            raise ValueError("Neutral workflow identity or terminal phase changed")
        annotations = completed["metadata"].get("annotations", {})
        if (
            annotations.get("k8s-infrastructure.io/submitted-by") != user
            or annotations.get("k8s-infrastructure.io/approved-by") != approver
        ):
            raise ValueError("Authenticated submission/approval identity evidence is incomplete")

    def _recovery(self, target: T, delegation: D) -> None:
        # Recovery authority must not become permission to edit release requests.
        collector = "system:serviceaccount:kube-system:generic-garbage-collector"
        try:
            self.kube(
                target,
                [
                    f"--as={collector}",
                    "-n",
                    delegation.managed,
                    "patch",
                    "workflow",
                    WORKFLOW,
                    "--dry-run=server",
                    "--type=merge",
                    "-p",
                    json.dumps({"spec": {"entrypoint": "escape"}}),
                ],
            )
        except ValueError as error:
            _require_denial(error, delegation)
            self.kube(target, ["-n", delegation.managed, "get", "workflow", WORKFLOW, "-o", "name"])
        else:
            raise ValueError("Garbage collector changed a release request; no qualification pass")
