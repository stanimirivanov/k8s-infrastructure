"""Fence the kubelet serving-certificate rollout by node identity."""

from __future__ import annotations

import copy
import hashlib
import json
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

import yaml

from . import _certificates as metrics_certificates

CONFIG = "/var/lib/kubelet/config.yaml"
BACKUP = CONFIG + ".before-resource-metrics"


class KubeletLoader(yaml.SafeLoader):
    """Load safe YAML with unique string keys before node edits."""


def unique_mapping(loader: yaml.SafeLoader, node: yaml.Node) -> dict[str, Any]:
    """Construct a kubelet mapping with unique string keys."""
    if not isinstance(node, yaml.MappingNode):
        raise ValueError("Kubelet configuration must use mappings")
    result: dict[str, Any] = {}
    for key, value in loader.construct_pairs(node, deep=True):
        if not isinstance(key, str) or key in result:
            raise ValueError("Duplicate or non-string kubelet configuration field")
        result[key] = value
    return result


KubeletLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, unique_mapping)


def _prepare(content: str, flags: str) -> tuple[bool, bytes]:
    """Change only the three explicit kubelet serving-TLS fields.

    Refuse command-line certificate overrides because they would
    take precedence over the reviewed configuration.
    """
    if len(content) > 65536 or len(flags) > 65536:
        raise ValueError("Kubelet configuration exceeds its review bound")
    if "--tls-cert-file" in flags or "--tls-private-key-file" in flags:
        raise ValueError("Kubelet command-line TLS overrides require separate operator review")
    configuration = yaml.load(content, Loader=KubeletLoader)  # noqa: S506  SafeLoader with duplicate-key rejection.
    if (
        not isinstance(configuration, dict)
        or configuration.get("kind") != "KubeletConfiguration"
        or configuration.get("apiVersion") != "kubelet.config.k8s.io/v1beta1"
    ):
        raise ValueError("Unsupported kubelet configuration")
    configured = _configured(configuration)
    configuration["serverTLSBootstrap"] = True
    configuration.pop("tlsCertFile", None)
    configuration.pop("tlsPrivateKeyFile", None)
    return configured, yaml.safe_dump(configuration, sort_keys=False).encode()


def report(message: str, *, flush: bool = False) -> None:
    """Emit only reviewed messages and public values."""
    sys.stdout.write(message + "\n")
    if flush:
        sys.stdout.flush()


class Kind(Protocol):
    """Selected checkout's identity checks and private-input runner."""

    @property
    def NAME(self) -> str: ...
    @property
    def NODE_IMAGE(self) -> str: ...
    @property
    def CONTEXT(self) -> str: ...

    def verify_local_docker(self) -> None: ...
    def verify_context(self, root: Path) -> None: ...
    def run(self, command: list[str], *, timeout: int, input_data: bytes | None = None) -> str: ...


def _configured(value: dict[str, Any]) -> bool:
    return (
        value.get("serverTLSBootstrap") is True
        and not value.get("tlsCertFile")
        and not value.get("tlsPrivateKeyFile")
    )


def bootstrap_configuration(content: str, flags: str) -> bytes:
    """Return only the prepared kubelet bytes for historical callers."""
    return _prepare(content, flags)[1]


@dataclass(frozen=True)
class Serving:
    """Bind kubelet edits and explicit individual approval to a guarded runner."""

    kind: Kind

    def container_id(self, name: str) -> str:
        """Verify the node image and kind owner before Docker exec."""
        template = '{"image":{{json .Config.Image}},"id":{{json .Id}},"cluster":{{json (index .Config.Labels "io.x-k8s.kind.cluster")}}}'
        value = json.loads(
            self.kind.run(
                ["docker", "inspect", "--type", "container", "--format", template, name], timeout=15
            )
        )
        aliases = {self.kind.NODE_IMAGE, "kindest/node@" + self.kind.NODE_IMAGE.split("@", 1)[1]}
        if (
            value.get("image") not in aliases
            or value.get("cluster") != self.kind.NAME
            or not isinstance(value.get("id"), str)
            or re.fullmatch(r"[a-f0-9]{64}", value["id"]) is None
        ):
            raise ValueError("Kubelet container image or kind ownership differs")
        return str(value["id"])

    def enable(
        self, kube: list[str], nodes: list[dict[str, Any]], guard: Callable[[], None]
    ) -> None:
        """Validate the inputs and enable bootstrap one node at a time.

        Preserve the original node-local files. Require the caller's
        cluster and node guard for each write. CSR approval is separate.
        """
        plans = [self._prepare_node(node["metadata"]["name"]) for node in nodes]
        for name, identity, content, configured, prepared in plans:
            guard()
            if self.container_id(name) != identity:
                raise ValueError("Kubelet container was replaced during rollout")
            active = json.loads(
                self.kind.run(
                    [*kube, "get", "--raw", f"/api/v1/nodes/{name}/proxy/configz"], timeout=15
                )
            )["kubeletconfig"]
            if not configured:
                self._write(identity, content, prepared)
            if not configured or not _configured(active):
                guard()
                if self.container_id(name) != identity:
                    raise ValueError("Kubelet container was replaced before restart")
                self._restart(kube, name, identity, content.encode() if configured else prepared)
            report(
                f"Serving bootstrap configured on {name}; inspect and explicitly approve its serving CSR.",
                flush=True,
            )

    def approve(
        self,
        kube: list[str],
        request: dict[str, Any],
        node: dict[str, Any],
        now: datetime,
        guard: Callable[[], None],
    ) -> None:
        """Approve a CSR only at its reviewed resource version and UID."""
        metrics_certificates.review_request(request, node, now)
        metadata = request["metadata"]
        if not metadata.get("uid") or not metadata.get("resourceVersion"):
            raise ValueError("CSR lacks API concurrency identity")
        if any(
            c.get("type") == "Approved" for c in request.get("status", {}).get("conditions", [])
        ):
            report("Selected serving CSR is already approved; no write performed.")
            return
        update = copy.deepcopy(request)
        update.setdefault("status", {}).setdefault("conditions", []).append(
            {
                "type": "Approved",
                "status": "True",
                "reason": "ReviewedNodeServingIdentity",
                "message": "Explicit operator approval after checking node identity and address SANs",
                "lastUpdateTime": now.isoformat().replace("+00:00", "Z"),
            }
        )
        guard()
        self.kind.run(
            [
                *kube,
                "replace",
                "--raw",
                f"/apis/certificates.k8s.io/v1/certificatesigningrequests/{metadata['name']}/approval",
                "-f",
                "-",
            ],
            input_data=json.dumps(update).encode(),
            timeout=20,
        )

    def _prepare_node(self, name: str) -> tuple[str, str, str, bool, bytes]:
        identity = self.container_id(name)
        content = self.kind.run(["docker", "exec", identity, "cat", CONFIG], timeout=30)
        flags = self.kind.run(
            [
                "docker",
                "exec",
                identity,
                "sh",
                "-ec",
                "cat /var/lib/kubelet/kubeadm-flags.env /etc/default/kubelet",
            ],
            timeout=30,
        )
        configured, prepared = _prepare(content, flags)
        return name, identity, content, configured, prepared

    def _write(self, identity: str, content: str, prepared: bytes) -> None:
        digest = hashlib.sha256(content.encode()).hexdigest()
        # Fixed paths, exclusive temporary creation and two
        # content checks protect concurrent operator edits.
        script = (
            "set -euC; umask 077; "
            "test ! -L /var/lib/kubelet/config.yaml; "
            'test "$(sha256sum /var/lib/kubelet/config.yaml | cut -d\' \' -f1)" = "$1"; '
            "test ! -e /var/lib/kubelet/config.yaml.before-resource-metrics; "
            "test ! -L /var/lib/kubelet/config.yaml.before-resource-metrics; "
            "cp -p /var/lib/kubelet/config.yaml /var/lib/kubelet/config.yaml.before-resource-metrics; "
            "cat > /var/lib/kubelet/config.yaml.resource-metrics-new; "
            'test "$(sha256sum /var/lib/kubelet/config.yaml | cut -d\' \' -f1)" = "$1"; '
            "mv /var/lib/kubelet/config.yaml.resource-metrics-new /var/lib/kubelet/config.yaml"
        )
        self.kind.run(
            [
                "docker",
                "exec",
                "-i",
                identity,
                "sh",
                "-c",
                script,
                "resource-metrics",
                digest,
            ],
            input_data=prepared,
            timeout=30,
        )

    def _restart(self, kube: list[str], name: str, identity: str, expected: bytes) -> None:
        actual_hash = self.kind.run(
            ["docker", "exec", identity, "sha256sum", CONFIG], timeout=15
        ).split()[0]
        expected_hash = hashlib.sha256(expected).hexdigest()
        if actual_hash != expected_hash:
            raise ValueError("Kubelet configuration changed before restart")
        report(
            f"Restarting kubelet serving TLS on {name}; original file retained at {BACKUP}.",
            flush=True,
        )
        self.kind.run(["docker", "exec", identity, "systemctl", "restart", "kubelet"], timeout=60)
        self.kind.run(
            [*kube, "wait", f"node/{name}", "--for=condition=Ready", "--timeout=120s"],
            timeout=130,
        )
