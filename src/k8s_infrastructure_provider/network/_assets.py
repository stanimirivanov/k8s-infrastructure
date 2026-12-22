"""Pinned Cilium/Gateway assets and deterministic, non-cluster Helm rendering."""

from __future__ import annotations

import copy
import hashlib
import io
import json
import os
import re
import subprocess  # noqa: S404  Classify bounded Helm failures.
import tarfile
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypedDict, Unpack

import yaml

from .. import records  # noqa: TID252  Use the private release store.
from ..assets import (  # noqa: TID252  Use the selected archive.
    compat,
    network_assets,
    validate_network_pins,
)
from ..assets import verify_network_asset as verified  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ..isolated import compat as profiles  # noqa: TID252  Use the selected archive.
from ..runtime import checked_output, terminate  # noqa: TID252  Use the selected archive.
from . import _resources as network_resources

type Document = dict[str, Any]


class _RenderOptions(TypedDict, total=False):
    release: Document | None
    timeout: int
    gateway_node_labels: dict[str, str] | None


MINIMAL_PROFILE = profiles.MINIMAL_PROFILE
LABEL = profiles.LABEL
OWNER = "k8s-infrastructure"
MANAGER = "k8s-infrastructure-network"
SELECTION_LABEL = "k8s-infrastructure.io/network-selection"


@dataclass(frozen=True)
class _Selection:
    """Read declarations without Helm or scheduler inputs."""

    root: Path
    release_file: Callable[[], Path]

    def selection(self, data: bytes | None = None) -> Document:
        """Admit only reviewed official release URLs, bounded inventory and image digests."""
        value: Document = json.loads(
            compat.read_release_declaration(self.release_file() if data is None else data)
        )
        if set(value) != {"cilium", "gateway", "ciliumCRDs", "probes"}:
            raise ValueError("Unexpected networking release inventory")
        validate_network_pins(value["cilium"], value["gateway"], value["ciliumCRDs"])
        if set(value["probes"]) != {"server", "client"}:
            raise ValueError("Unexpected neutral networking probes")
        for name, repository in (("server", "mccutchen/go-httpbin"), ("client", "curlimages/curl")):
            if not re.fullmatch(
                rf"docker\.io/{repository}:\d+\.\d+\.\d+@sha256:[a-f0-9]{{64}}",
                value["probes"][name],
            ):
                raise ValueError(
                    "Neutral probe images require reviewed repository and immutable digest"
                )
        return value

    def values_configuration(self) -> Document:
        """Reject undeclared hooks/arguments, exposure and host-mount changes before Helm."""
        values: Document = yaml.safe_load(
            (self.release_file().parent / "cilium-values.yaml").read_text(encoding="utf-8")
        )
        if set(values) != {
            "kubeProxyReplacement",
            "k8sServicePort",
            "ipam",
            "cgroup",
            "operator",
            "resources",
            "envoy",
            "gatewayAPI",
            "hubble",
        }:
            raise ValueError("Unreviewed networking configuration fields")
        if (
            values["kubeProxyReplacement"] is not True
            or values["k8sServicePort"] != 6443
            or values["ipam"] != {"mode": "kubernetes"}
            or values["cgroup"] != {"autoMount": {"enabled": False}, "hostRoot": "/sys/fs/cgroup"}
            or values["gatewayAPI"]
            != {
                "enabled": True,
                "gatewayClass": {"create": "true"},
                "hostNetwork": {
                    "enabled": True,
                    "nodes": {"matchLabels": {"k8s-infrastructure.io/role": "worker"}},
                },
            }
            or values["hubble"]
            != {"enabled": False, "relay": {"enabled": False}, "ui": {"enabled": False}}
            or set(values["operator"]) != {"replicas", "skipCRDCreation", "resources"}
            or values["operator"]["replicas"] != 1
            or values["operator"]["skipCRDCreation"] is not True
            or set(values["envoy"]) != {"enabled", "resources"}
            or values["envoy"]["enabled"] is not True
        ):
            raise ValueError("Networking exposure, API ownership or host configuration differs")
        return values


def validate_configuration(root: Path) -> None:
    """Check the release and local Cilium values without rendering a chart."""
    selection = _Selection(
        root, lambda: root / "clusters/local-kind/isolated-network-local/releases.json"
    )
    selection.selection()
    selection.values_configuration()


@dataclass(frozen=True)
class Assets(_Selection):
    """Bind the selected release and scheduler envelopes to offline Helm rendering."""

    envelopes: Callable[[Target], dict[str, dict[str, int]]]

    def download(
        self, *, release: Document | None = None, staged: records.ReleaseStore | None = None
    ) -> tuple[bytes, list[Document]]:
        """Separate network gate: every archive/manifest is checked before parsing/execution."""
        release = (
            self.selection() if release is None else self.selection(json.dumps(release).encode())
        )
        return network_assets(
            release["cilium"], release["gateway"], release["ciliumCRDs"], staged=staged
        )

    def download_bounded(self, data: bytes, *, timeout: int) -> tuple[bytes, list[Document]]:
        """Put a wall-clock bound on the worker, including blocking HTTP reads."""
        return compat.network_worker_output(
            data, root=self.root, timeout=timeout, terminate=terminate
        )

    def labels(self, target: Target, *, release: Document | None = None) -> dict[str, str]:
        """Fingerprint pinned releases and reviewed values for ownership checks."""
        release = self.selection() if release is None else release
        return _labels(target, release, self.values_configuration())

    def render(
        self,
        target: Target,
        chart: bytes,
        crds: list[Document],
        **options: Unpack[_RenderOptions],
    ) -> tuple[list[Document], list[Document]]:
        """Use upstream Helm templates; no custom operator or Helm release Secret state."""
        shared, documents, _ = self.render_accounted(target, chart, crds, **options)
        return shared, documents

    def render_accounted(
        self, target: Target, chart: bytes, crds: list[Document], **options: Unpack[_RenderOptions]
    ) -> tuple[list[Document], list[Document], Document]:
        """Return the exact minimal-demo ledger checked during rendering."""
        release = options.get("release")
        release = self.selection() if release is None else release
        gateway_node_labels = options.get("gateway_node_labels")
        verified(chart, release["cilium"])
        values = self.values_configuration()
        owner = _labels(target, release, values)
        if gateway_node_labels:
            values["gatewayAPI"]["hostNetwork"]["nodes"]["matchLabels"].update(gateway_node_labels)
        values["k8sServiceHost"] = f"{target.name}-control-plane"
        values["nodeSelector"] = {LABEL: target.consumer}
        values["operator"]["nodeSelector"] = {
            LABEL: target.consumer,
            "k8s-infrastructure.io/role": "worker",
        }
        documents = _template(chart, values, options.get("timeout", 60))
        _restrict_roles(documents)
        shared = copy.deepcopy(crds)
        for item in [*shared, *documents]:
            item["metadata"].setdefault("labels", {}).update(owner)
        images = _images(chart)
        if target.profile == MINIMAL_PROFILE:
            network_resources.configure(target, network_resources.controllers(documents))
        validate_rendered(documents, images, minimal=target.profile == MINIMAL_PROFILE)
        bounds = {}
        if target.profile == MINIMAL_PROFILE:
            bounds = network_resources.rendered_bounds_with_envelopes(
                self.envelopes(target), documents
            )
        return shared, documents, bounds

    def download_worker(self, path: Path) -> None:
        """Exchange the bounded download through the parent-owned private directory."""
        compat.write_network_worker(path, self.selection)


def ownership_labels(target: Target, digest: str) -> dict[str, str]:
    """Bind the selected capability to its consumer and release."""
    return {
        "app.kubernetes.io/managed-by": OWNER,
        "k8s-infrastructure.io/capability": "network",
        LABEL: target.consumer,
        SELECTION_LABEL: digest,
    }


def _labels(target: Target, release: Document, values: Document) -> dict[str, str]:
    reviewed = {key: value for key, value in release.items() if key != "probes"}
    reviewed["values"] = values
    if target.profile == MINIMAL_PROFILE:
        reviewed["boundedResources"] = network_resources.selection()
    digest = hashlib.sha256(json.dumps(reviewed, sort_keys=True).encode()).hexdigest()[:32]
    return ownership_labels(target, digest)


def _template(chart: bytes, values: Document, timeout: int) -> list[Document]:
    with tempfile.TemporaryDirectory(prefix="network-render-") as directory:
        path = Path(directory)
        (path / "cilium.tgz").write_bytes(chart)
        (path / "values.yaml").write_text(yaml.safe_dump(values), encoding="utf-8")
        command = [
            "helm",
            "template",
            "cilium",
            str(path / "cilium.tgz"),
            "--namespace",
            "kube-system",
            "--kube-version",
            "1.35.0",
            "--values",
            str(path / "values.yaml"),
        ]
        try:
            output = checked_output(
                command,
                path,
                env={
                    "HOME": directory,
                    "PATH": os.environ.get("PATH", ""),
                    "KUBECONFIG": os.devnull,
                },
                limit=16 * 1024 * 1024,
                timeout=timeout,
            )
        except subprocess.SubprocessError:
            raise ValueError(
                "Pinned networking Helm render failed; no cluster access performed"
            ) from None
    objects = list(yaml.load_all(output, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)))
    if not objects or any(
        not isinstance(item, dict) or item["kind"] in {"Secret", "CustomResourceDefinition"}
        for item in objects
    ):
        raise ValueError("Unexpected network render, Secret generation or competing API installer")
    return objects


def _restrict_roles(documents: list[Document]) -> None:
    # skipCRDCreation disables the operator installer but the upstream chart
    # retains its schema-write RBAC. Remove that unused competing authority.
    for item in documents:
        if item["kind"] != "ClusterRole":
            continue
        item["rules"] = _read_only_schemas(item["rules"])


def _read_only_schemas(source: list[Document]) -> list[Document]:
    rules = []
    for rule in source:
        if "customresourcedefinitions" in rule.get("resources", []):
            if rule["resources"] != ["customresourcedefinitions"] or rule["apiGroups"] != [
                "apiextensions.k8s.io"
            ]:
                raise ValueError("Unexpected mixed CRD authority requires review")
            rule["verbs"] = [verb for verb in rule["verbs"] if verb in {"get", "list", "watch"}]
            if not rule["verbs"]:
                continue
        rules.append(rule)
    return rules


def _images(chart: bytes) -> set[str]:
    with tarfile.open(fileobj=io.BytesIO(chart)) as archive:
        member = archive.getmember("cilium/values.yaml")
        if not member.isfile() or member.size > 1024 * 1024:
            raise ValueError("Unexpected pinned chart defaults")
        stream = archive.extractfile(member)
        if stream is None:
            raise ValueError("Pinned chart defaults are missing")
        defaults = yaml.safe_load(stream.read())
    agent, operator, envoy = (
        defaults["image"],
        defaults["operator"]["image"],
        defaults["envoy"]["image"],
    )
    return {
        f"{agent['repository']}:{agent['tag']}@{agent['digest']}",
        f"{operator['repository']}-generic:{operator['tag']}@{operator['genericDigest']}",
        f"{envoy['repository']}:{envoy['tag']}@{envoy['digest']}",
    }


def validate_rendered(
    documents: list[Document], images: set[str], *, minimal: bool = False
) -> None:
    """Assert functional security controls in the actual upstream render."""
    by_name = {(item["kind"], item["metadata"]["name"]): item for item in documents}
    config = by_name["ConfigMap", "cilium-config"]["data"]
    if config.get("skip-crd-creation") != "true":
        raise ValueError("Cilium must use provider-installed schemas")
    budgets = {
        "cilium": network_resources.resources(100, 1000, 256, 768),
        "cilium-envoy": network_resources.resources(50, 500, 64, 256),
        "cilium-operator": network_resources.resources(50, 500, 128, 384),
    }
    if minimal:
        budgets = network_resources.MAIN
    network_resources.controllers(documents)
    if by_name["Deployment", "cilium-operator"]["spec"]["replicas"] != 1:
        raise ValueError("Local network profile requires exactly one operator")
    for key, expected in {
        "kube-proxy-replacement": "true",
        "enable-gateway-api": "true",
        "enable-policy": "default",
    }.items():
        if config.get(key) != expected:
            raise ValueError(f"Cilium required configuration differs: {key}")
    for item in documents:
        _validate_object(item, budgets, images)
    if (
        by_name["GatewayClass", "cilium"]["spec"]["controllerName"]
        != "io.cilium/gateway-controller"
    ):
        raise ValueError("Unexpected Gateway implementation")


def _validate_object(item: Document, budgets: Document, images: set[str]) -> None:
    if item["kind"] in {"Deployment", "DaemonSet"}:
        pod = item["spec"]["template"]["spec"]
        if (
            len(pod["containers"]) != 1
            or pod["containers"][0].get("resources") != budgets[item["metadata"]["name"]]
        ):
            raise ValueError("Network controller requests/limits differ from the reviewed envelope")
        for container in [*pod["containers"], *pod.get("initContainers", [])]:
            if container["image"] not in images:
                raise ValueError("Network images must retain upstream immutable digests")
    _validate_authority(item)


def _validate_authority(item: Document) -> None:
    if item["kind"] == "Service" and (
        item["spec"].get("type", "ClusterIP") != "ClusterIP" or item["spec"].get("externalIPs")
    ):
        raise ValueError("Network control-plane Services must remain private")
    if item["kind"] == "ClusterRole":
        for rule in item["rules"]:
            if "customresourcedefinitions" in rule.get("resources", []) and set(rule["verbs"]) & {
                "create",
                "update",
                "patch",
                "delete",
                "*",
            }:
                raise ValueError("Network controllers must not compete for provider-owned CRDs")
    if (
        item["kind"] in {"RoleBinding", "ClusterRoleBinding"}
        and item["roleRef"]["name"] == "cluster-admin"
    ):
        raise ValueError("Cluster-admin binding is not a network capability")
