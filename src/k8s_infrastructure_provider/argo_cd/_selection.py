"""Validate the exact overlay and the namespace handoff without running tools."""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class Selection:
    """Bind the reviewed checkout to the namespace and owner read by Environment."""

    provider: Path
    namespace: str
    owner: str

    LEGACY_OWNER = "perfeng-environment"
    BOOTSTRAP = Path("clusters/local-kind/perfeng-local/addons/argocd")

    def __post_init__(self) -> None:
        """Refuse a different bootstrap owner or namespace."""
        if (self.namespace, self.owner) != ("argocd", "k8s-infrastructure"):
            raise ValueError("Invalid Argo CD bootstrap identity")

    @staticmethod
    def load_yaml(path: Path) -> dict[str, Any]:
        """Load one mapping from a reviewed YAML file."""
        value = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError(f"Invalid YAML document: {path.name}")
        return value

    def argocd_version(self, kustomization: dict[str, Any]) -> str:
        """Return the semantic release selected by the official install manifest."""
        resources = kustomization.get("resources")
        if (
            set(kustomization)
            != {"apiVersion", "kind", "namespace", "resources", "images", "patches"}
            or kustomization.get("apiVersion") != "kustomize.config.k8s.io/v1beta1"
            or kustomization.get("kind") != "Kustomization"
            or kustomization.get("namespace") != self.namespace
            or not isinstance(resources, list)
            or len(resources) != 2
            or resources[0] != "namespace.yaml"
            or not isinstance(resources[1], str)
            or kustomization.get("images")
            != [
                {
                    "name": "public.ecr.aws/docker/library/redis",
                    "newName": "docker.io/library/redis",
                    "digest": "sha256:08ad0b1d280850169a790dba1393ff7a90aef951fc19632cf4d3ce4f78e679ba",
                }
            ]
            or kustomization.get("patches") != [{"path": "redis-pull-policy.yaml"}]
        ):
            raise ValueError("Invalid Argo CD Kustomize bootstrap")

        manifest = re.fullmatch(
            r"https://raw[.]githubusercontent[.]com/argoproj/argo-cd/([^/?#]*)/manifests/install[.]yaml",
            resources[1],
        )
        if manifest is None:
            raise ValueError("Argo CD must use the official versioned install manifest")
        version = manifest[1]
        if not re.fullmatch(r"v[0-9]+[.][0-9]+[.][0-9]+", version):
            raise ValueError("Argo CD must use an explicit semantic release tag")
        if version != "v3.5.2":
            raise ValueError("The Redis image override is reviewed only for Argo CD v3.5.2")
        return version

    def validate_namespace(self, namespace: dict[str, Any]) -> None:
        """Require the exact infrastructure-owned namespace identity."""
        expected = {
            "apiVersion": "v1",
            "kind": "Namespace",
            "metadata": {
                "name": self.namespace,
                "labels": {
                    "app.kubernetes.io/name": self.namespace,
                    "app.kubernetes.io/managed-by": self.owner,
                    "app.kubernetes.io/part-of": "kubernetes-substrate",
                },
            },
        }
        if namespace != expected:
            raise ValueError("Invalid Argo CD namespace identity")

    def validate_configuration(self, root: Path | None = None) -> str:
        """Validate the complete bootstrap selection without external access."""
        bootstrap = (root or self.provider) / self.BOOTSTRAP
        version = self.argocd_version(self.load_yaml(bootstrap / "kustomization.yaml"))
        self.validate_namespace(self.load_yaml(bootstrap / "namespace.yaml"))
        if self.load_yaml(bootstrap / "redis-pull-policy.yaml") != {
            "apiVersion": "apps/v1",
            "kind": "Deployment",
            "metadata": {"name": "argocd-redis"},
            "spec": {
                "template": {
                    "spec": {"containers": [{"name": "redis", "imagePullPolicy": "IfNotPresent"}]}
                }
            },
        }:
            raise ValueError("Invalid reviewed Redis pull-policy patch")
        return version

    def namespace_command(self, kube: list[str]) -> list[str]:
        """Build the read-only namespace ownership query."""
        return [*kube, "get", "namespace", self.namespace, "--ignore-not-found", "-o", "json"]

    def apply_command(self, kube: list[str], source: list[str], *, fresh: bool) -> list[str]:
        """Use a dedicated field manager for a fresh cluster and preserve legacy handoff."""
        ownership = f"--field-manager={self.owner}" if fresh else "--force-conflicts"
        return [*kube, "apply", "--server-side", ownership, *source]

    def validate_live_namespace(
        self,
        output: str,
        *,
        allow_missing: bool = False,
        allow_legacy: bool = False,
    ) -> None:
        """Require an owned namespace or the exact reviewed legacy handoff identity."""
        if not output.strip():
            if allow_missing:
                return
            raise ValueError("Argo CD namespace is missing")
        value = json.loads(output)
        if not isinstance(value, dict):
            raise ValueError("Invalid Argo CD namespace response")
        metadata = value.get("metadata")
        if (
            value.get("apiVersion") != "v1"
            or value.get("kind") != "Namespace"
            or not isinstance(metadata, dict)
            or metadata.get("name") != self.namespace
            or not isinstance(metadata.get("labels"), dict)
        ):
            raise ValueError("Invalid Argo CD namespace response")
        labels = metadata["labels"]
        owner = labels.get("app.kubernetes.io/managed-by")
        if owner == self.owner:
            if (
                labels.get("app.kubernetes.io/name") != self.namespace
                or labels.get("app.kubernetes.io/part-of") != "kubernetes-substrate"
            ):
                raise ValueError("Argo CD namespace has incomplete infrastructure ownership")
            return
        if allow_legacy and owner == self.LEGACY_OWNER:
            if labels.get("perfeng.io/purpose") != "gitops-control-plane":
                raise ValueError("Argo CD namespace has an invalid legacy ownership identity")
            return
        raise ValueError("Argo CD namespace has an unexpected owner")


def validate_configuration(root: Path, namespace: str, owner: str) -> str:
    """Return the reviewed controller version without binding live operations."""
    return Selection(root, namespace, owner).validate_configuration()
