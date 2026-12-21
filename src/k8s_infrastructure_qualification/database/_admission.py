"""Probe admission and issuance on a disposable database target."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import re
import secrets
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, NotRequired, Protocol, TypedDict, Unpack

type Document = dict[str, Any]


class Target(Protocol):
    @property
    def profile(self) -> str: ...
    @property
    def consumer(self) -> str: ...


RECOVERY_NAME = "minimal-demo-certificate-restart-probe"
CERT_VALIDATION_LABEL = "cert-manager.io/disable-validation"


INJECT_APISERVER_CA = "cert-manager.io/inject-apiserver-ca"


def _bundle(item: Document, name: str, uid: str, consumer: str, endpoint: Document) -> str:
    meta = item["metadata"]
    hooks = item.get("webhooks", [])
    if (
        item.get("kind") != "ValidatingWebhookConfiguration"
        or meta.get("name") != name
        or meta.get("uid") != uid
        or meta.get("deletionTimestamp")
        or meta.get("labels", {}).get("k8s-infrastructure.io/consumer") != consumer
        or meta.get("annotations", {}).get(INJECT_APISERVER_CA) != "true"
        or len(hooks) != 1
    ):
        raise ValueError("Owned CA injection target changed")
    hook = hooks[0]
    client = hook["clientConfig"]
    if (
        hook.get("name") != "ca-probe.k8s-infrastructure.io"
        or hook.get("rules")
        or hook.get("failurePolicy") != "Ignore"
        or client.get("service") != endpoint
        or client.get("url")
    ):
        raise ValueError("CA injection target gained admission authority")
    bundle: str = client.get("caBundle", "")
    return bundle


class _Webhook(TypedDict):
    configuration: str
    name: str
    service: tuple[str, str]
    service_path: str
    api_group: str
    resource: str
    operations: set[str]
    namespace_selector: NotRequired[Document | None]


@dataclass
class ControllerProbes:
    """Check dry-run admission, current issuance and plugin discovery."""

    kube: Callable[..., str]
    inventory: Callable[..., dict[tuple[str, str, str | None], Document]]
    cluster: Callable[..., Document]
    wait_condition: Callable[..., None]
    remaining_timeout: Callable[..., int]
    deadline: Callable[[int], AbstractContextManager[None]]
    reference: Callable[[Document], tuple[str, str, str | None]]
    contains: Callable[..., bool]
    manager: str

    def _webhook_ready(self, target: Target, **spec: Unpack[_Webhook]) -> None:
        configuration, name = spec["configuration"], spec["name"]
        service, service_path = spec["service"], spec["service_path"]
        api_group, resource, operations = spec["api_group"], spec["resource"], spec["operations"]
        namespace_selector = spec.get("namespace_selector")

        deadline = time.monotonic() + self.remaining_timeout(90)
        while True:
            item = json.loads(self.kube(target, ["get", configuration, "-o", "json"]))
            matching = [hook for hook in item.get("webhooks", []) if hook.get("name") == name]
            if len(matching) != 1:
                raise ValueError("Reviewed database webhook is missing or ambiguous")
            hook = matching[0]
            endpoint = hook.get("clientConfig", {}).get("service", {})
            if (
                (endpoint.get("namespace"), endpoint.get("name")) != service
                or endpoint.get("path", "/") != service_path
                or endpoint.get("port", 443) != 443
                or hook.get("failurePolicy") != "Fail"
                or hook.get("sideEffects") not in {"None", "NoneOnDryRun"}
                or hook.get("namespaceSelector", {}) != (namespace_selector or {})
                or hook.get("objectSelector")
                or hook.get("matchConditions")
                or not any(
                    (api_group in rule.get("apiGroups", []) or "*" in rule.get("apiGroups", []))
                    and ("v1" in rule.get("apiVersions", []) or "*" in rule.get("apiVersions", []))
                    and bool({resource, "*", "*/*"} & set(rule.get("resources", [])))
                    and rule.get("scope", "*") in {"Namespaced", "*"}
                    and (
                        operations <= set(rule.get("operations", []))
                        or "*" in rule.get("operations", [])
                    )
                    for rule in hook.get("rules", [])
                )
            ):
                raise ValueError("Database webhook authority or admission rules differ")
            if hook["clientConfig"].get("caBundle"):
                return
            if time.monotonic() >= deadline:
                raise TimeoutError("Database webhook trust did not become ready")
            time.sleep(1)

    def _server_probe(self, target: Target, document: Document, args: list[str]) -> Document:
        raw = json.loads(
            self.kube(target, [*args, "--dry-run=server", "-f", "-", "-o", "json"], [document])
        )
        items = raw["items"] if raw.get("kind") == "List" else [raw]
        if len(items) != 1 or self.reference(items[0]) != self.reference(document):
            raise ValueError("Database admission returned a different resource")
        return {"outcome": "server-dry-run-accepted", "resource": document["kind"]}

    def certificate_admission(self, target: Target, issuer: Document) -> Document:
        """Probe cert-manager Issuer admission with server dry-run."""
        namespace = json.loads(
            self.kube(target, ["get", "namespace", issuer["metadata"]["namespace"], "-o", "json"])
        )
        if namespace["metadata"].get("labels", {}).get(CERT_VALIDATION_LABEL) == "true":
            raise ValueError("Certificate probe namespace bypasses cert-manager validation")
        for webhook_type in ("mutating", "validating"):
            # The mutator handles issuance CertificateRequests.
            # Server dry-run exercises the separate Issuer validator.
            mutating = webhook_type == "mutating"
            self._webhook_ready(
                target,
                configuration=f"{webhook_type}webhookconfiguration/cert-manager-webhook",
                name="webhook.cert-manager.io",
                service=("cert-manager", "cert-manager-webhook"),
                service_path="/mutate" if mutating else "/validate",
                api_group="cert-manager.io",
                resource="certificaterequests" if mutating else "issuers",
                operations={"CREATE"} if mutating else {"CREATE", "UPDATE"},
                namespace_selector=None
                if mutating
                else {
                    "matchExpressions": [
                        {"key": CERT_VALIDATION_LABEL, "operator": "NotIn", "values": ["true"]}
                    ]
                },
            )
        return self._server_probe(
            target, issuer, ["apply", "--server-side", f"--field-manager={self.manager}"]
        )

    def cnpg_admission(self, target: Target, *, postgres_image: str | None = None) -> Document:
        """Probe the CNPG webhook with a neutral Cluster dry-run."""
        for webhook_type in ("mutating", "validating"):
            self._webhook_ready(
                target,
                configuration=f"{webhook_type}webhookconfiguration/cnpg-{webhook_type}-webhook-configuration",
                name=f"{webhook_type[0]}cluster.cnpg.io",
                service=("cnpg-system", "cnpg-webhook-service"),
                service_path=(
                    "/mutate-postgresql-cnpg-io-v1-cluster"
                    if webhook_type == "mutating"
                    else "/validate-postgresql-cnpg-io-v1-cluster"
                ),
                api_group="postgresql.cnpg.io",
                resource="clusters",
                operations={"CREATE"},
            )
        document = self.cluster(target, "cnpg-system")
        if postgres_image is not None:
            document["spec"]["imageName"] = postgres_image
        return self._server_probe(target, document, ["create"])

    def barman_service_evidence(
        self, target: Target, expected: Document, pod_uid: str, worker: str
    ) -> Document:
        """Require CNPG discovery to select the current ready Barman Pod."""
        service = self.inventory(target, [expected]).get(self.reference(expected), {})
        metadata, spec = service.get("metadata", {}), service.get("spec", {})
        service_uid = metadata.get("uid")
        desired = expected["spec"]
        if (
            not service_uid
            or not self.contains(
                expected["metadata"]["annotations"], metadata.get("annotations", {})
            )
            or spec.get("selector") != desired["selector"]
            or not self.contains(desired["ports"], spec.get("ports", []))
            or spec.get("type", "ClusterIP") != "ClusterIP"
            or spec.get("publishNotReadyAddresses", False)
        ):
            raise ValueError("Barman plugin Service differs from the reviewed discovery contract")
        port = desired["ports"][0]["port"]
        deadline = time.monotonic() + self.remaining_timeout(90)
        args = [
            "-n",
            metadata["namespace"],
            "get",
            "endpointslices",
            "-l",
            f"kubernetes.io/service-name={metadata['name']}",
            "-o",
            "json",
        ]
        while True:
            slices = json.loads(self.kube(target, args))["items"]
            endpoints = [
                (slice_, endpoint) for slice_ in slices for endpoint in slice_["endpoints"]
            ]
            if len(endpoints) == 1:
                slice_, endpoint = endpoints[0]
                slice_meta = slice_["metadata"]
                conditions = endpoint.get("conditions", {})
                if (
                    slice_meta.get("uid")
                    and not slice_meta.get("deletionTimestamp")
                    and any(
                        owner.get("kind") == "Service" and owner.get("uid") == service_uid
                        for owner in slice_meta.get("ownerReferences", [])
                    )
                    and self.contains([{"port": port, "protocol": "TCP"}], slice_.get("ports", []))
                    and endpoint.get("nodeName") == worker
                    and self.contains(
                        {"kind": "Pod", "namespace": metadata["namespace"], "uid": pod_uid},
                        endpoint.get("targetRef", {}),
                    )
                    and conditions.get("ready") is True
                    and conditions.get("terminating") is not True
                ):
                    return {
                        "serviceUID": service_uid,
                        "endpointSliceUID": slice_meta["uid"],
                        "podUID": pod_uid,
                        "port": port,
                    }
            if time.monotonic() >= deadline:
                raise TimeoutError("Plugin Service did not select the current Barman Pod")
            time.sleep(1)

    def _ready(self, target: Target, document: Document) -> Document:
        kind, name, namespace = self.reference(document)
        resource = f"{kind.lower()}.cert-manager.io"
        if namespace is None:
            raise ValueError("Database certificate evidence requires an explicit namespace")
        self.wait_condition(target, namespace, resource, name, "Ready", "True")
        item: Document = json.loads(
            self.kube(target, ["-n", namespace, "get", resource, name, "-o", "json"])
        )
        if self.reference(item) != (kind, name, namespace) or item["metadata"].get(
            "deletionTimestamp"
        ):
            raise ValueError("Database certificate evidence changed identity")
        meta, status = item["metadata"], item["status"]
        generation = meta.get("generation")
        ready = [
            condition
            for condition in status.get("conditions", [])
            if condition.get("type") == "Ready"
        ]
        if (
            not meta.get("uid")
            or type(generation) is not int
            or generation <= 0
            or len(ready) != 1
            or (
                ready[0].get("status") != "True" or ready[0].get("observedGeneration") != generation
            )
        ):
            raise ValueError(
                "Database certificate evidence does not show the current Ready generation"
            )
        return item

    def issuer_evidence(self, target: Target, issuer: Document) -> Document:
        """Require the reviewed issuer at its current Ready generation."""
        actual = self._ready(target, issuer)
        if not self.contains(issuer["spec"], actual["spec"]):
            raise ValueError("Database issuer configuration differs")
        return {"uid": actual["metadata"]["uid"], "generation": actual["metadata"]["generation"]}

    def certificate_evidence(self, target: Target, certificates: list[Document]) -> Document:
        """Bind each issuance to its selected issuer and validity interval."""
        evidence = {}
        for expected in certificates:
            actual = self._ready(target, expected)
            wanted, observed = expected["spec"], actual["spec"]
            fields = ("commonName", "dnsNames", "issuerRef", "secretName", "usages")
            if any(wanted.get(field) != observed.get(field) for field in fields) or observed.get(
                "isCA", False
            ) is not wanted.get("isCA", False):
                raise ValueError("Database Certificate selection differs")
            meta, status = actual["metadata"], actual["status"]
            start, end = (
                datetime.fromisoformat(status[field]) for field in ("notBefore", "notAfter")
            )
            if (
                start.tzinfo is None
                or end.tzinfo is None
                or end <= start
                or type(status.get("revision")) is not int
                or status["revision"] < 1
            ):
                raise ValueError("Database Certificate issuance revision or validity is missing")
            evidence[f"{meta['namespace']}/{meta['name']}"] = {
                "uid": meta["uid"],
                "generation": meta["generation"],
                "revision": status["revision"],
                "notBefore": start.isoformat(),
                "notAfter": end.isoformat(),
            }
        return evidence

    def recovery_certificate(self, server_certificate: Document) -> Document:
        """Build a distinct recovery Certificate for the pinned issuer."""
        result = copy.deepcopy(server_certificate)
        name = f"{RECOVERY_NAME}-{secrets.token_hex(6)}"
        result["metadata"]["name"] = name
        result["spec"].update(commonName=name, dnsNames=[name], secretName=f"{name}-tls")
        return result

    def create_recovery_certificate(self, target: Target, certificate: Document) -> None:
        """Create only the generated post-restart Certificate."""
        if not re.fullmatch(
            f"{RECOVERY_NAME}-[a-f0-9]{{12}}", certificate.get("metadata", {}).get("name", "")
        ):
            raise ValueError("Unexpected database restart Certificate identity")
        self.kube(target, ["create", "-f", "-"], [certificate])

    def probe_ca_injection(self, target: Target) -> Document:
        """Require the exact API server CA on a new inert admission object.

        Verify the public CA without changing effective admission rules.
        """
        if target.profile != "minimal-demo" or not target.consumer.startswith("qual-"):
            raise ValueError("CA injection probe requires a disposable minimal-demo target")
        with self.deadline(90):
            config = json.loads(
                self.kube(
                    target,
                    ["-n", "cert-manager", "get", "configmap", "kube-root-ca.crt", "-o", "json"],
                )
            )
            expected = config.get("data", {}).get("ca.crt", "").encode()
            if not expected:
                raise ValueError("Public API server CA is unavailable")

            name = f"{target.consumer}-ca-injection-{secrets.token_hex(6)}"
            endpoint = {"namespace": "cert-manager", "name": "cert-manager-webhook", "port": 443}
            document = {
                "apiVersion": "admissionregistration.k8s.io/v1",
                "kind": "ValidatingWebhookConfiguration",
                "metadata": {
                    "name": name,
                    "annotations": {INJECT_APISERVER_CA: "true"},
                    "labels": {"k8s-infrastructure.io/consumer": target.consumer},
                },
                "webhooks": [
                    {
                        "name": "ca-probe.k8s-infrastructure.io",
                        "rules": [],
                        "sideEffects": "None",
                        "admissionReviewVersions": ["v1"],
                        "failurePolicy": "Ignore",
                        "clientConfig": {"service": endpoint},
                    }
                ],
            }
            created = json.loads(self.kube(target, ["create", "-f", "-", "-o", "json"], [document]))
            if created.get("kind") == "List" and len(created["items"]) == 1:
                created = created["items"][0]
            uid = created["metadata"].get("uid")
            if not uid or _bundle(created, name, uid, target.consumer, endpoint):
                raise ValueError("New CA injection target did not start with an empty bundle")

            while True:
                item = json.loads(
                    self.kube(target, ["get", "validatingwebhookconfiguration", name, "-o", "json"])
                )
                bundle = _bundle(item, name, uid, target.consumer, endpoint)
                if bundle:
                    if base64.b64decode(bundle, validate=True) != expected:
                        raise ValueError("Injected bundle differs from the public API server CA")
                    return {
                        "name": name,
                        "uid": uid,
                        "bundleSha256": hashlib.sha256(expected).hexdigest(),
                    }
                time.sleep(1)


__all__ = ["CERT_VALIDATION_LABEL", "RECOVERY_NAME", "INJECT_APISERVER_CA", "ControllerProbes"]
