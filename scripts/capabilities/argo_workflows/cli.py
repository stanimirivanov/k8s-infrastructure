"""Install the verified, namespace-scoped Argo Workflows substrate."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import yaml

from src.k8s_infrastructure_provider.workflows_assets import (
    CRDS as CRDS,
)
from src.k8s_infrastructure_provider.workflows_assets import (
    KINDS as KINDS,
)
from src.k8s_infrastructure_provider.workflows_assets import (
    MAX_MANIFEST_BYTES as MAX_MANIFEST_BYTES,
)
from src.k8s_infrastructure_provider.workflows_assets import (
    download_manifest as download_manifest,
)
from src.k8s_infrastructure_provider.workflows_assets import (
    validate_manifest as validate_manifest,
)
from src.k8s_infrastructure_provider.workflows_assets import (
    validate_selection,
)

from ... import local_kind

ROOT = Path(__file__).resolve().parents[3]
ADDON = Path("clusters/local-kind/perfeng-local/addons/argo-workflows")
NAMESPACE = "argo-workflows"


def load_selection(root: Path = ROOT) -> dict[str, str]:
    """Validate the immutable upstream release selection without network access."""
    selection = json.loads((root / ADDON / "release.json").read_text(encoding="utf-8"))
    return validate_selection(selection)


def validate_namespace(root: Path = ROOT) -> dict[str, Any]:
    """Require the exact locally owned namespace and selected release label."""
    value = yaml.safe_load((root / ADDON / "namespace.yaml").read_text(encoding="utf-8"))
    version = load_selection(root)["version"]
    expected = {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {
            "name": NAMESPACE,
            "labels": {
                "app.kubernetes.io/name": NAMESPACE,
                "app.kubernetes.io/version": version,
                "app.kubernetes.io/managed-by": "k8s-infrastructure",
                "app.kubernetes.io/part-of": "kubernetes-substrate",
            },
        },
    }
    if value != expected:
        raise ValueError("Invalid Argo Workflows namespace identity")
    return expected


def kubectl(state_root: Path) -> list[str]:
    """Bind kubectl to the selected kind target and Workflows namespace."""
    return [
        "kubectl",
        "--kubeconfig",
        str(local_kind.kubeconfig(state_root)),
        "--context",
        local_kind.CONTEXT,
        "--namespace",
        NAMESPACE,
        "--request-timeout=30s",
    ]


def namespace_command(kube: list[str]) -> list[str]:
    """Build a namespace lookup that permits a missing object."""
    return [*kube, "get", "namespace", NAMESPACE, "--ignore-not-found", "-o", "json"]


def validate_live_namespace(output: str, expected: dict[str, Any], *, allow_missing: bool) -> None:
    """Require the reviewed identity, allowing absence only as requested."""
    if not output.strip():
        if allow_missing:
            return
        raise ValueError("Argo Workflows namespace is missing")
    value = json.loads(output)
    if not isinstance(value, dict):
        raise ValueError("Invalid Argo Workflows namespace response")
    metadata = value.get("metadata", {})
    if not isinstance(metadata, dict):
        raise ValueError("Invalid Argo Workflows namespace response")
    labels = metadata.get("labels", {}) if isinstance(metadata, dict) else {}
    if not isinstance(labels, dict):
        raise ValueError("Invalid Argo Workflows namespace response")
    if (
        value.get("apiVersion") != "v1"
        or value.get("kind") != "Namespace"
        or metadata.get("name") != NAMESPACE
        or any(labels.get(key) != item for key, item in expected["metadata"]["labels"].items())
    ):
        raise ValueError("Argo Workflows namespace has an unexpected owner or version")


def commands(action: str, root: Path = ROOT, state_root: Path = ROOT) -> list[list[str]]:
    """Build target-bound bootstrap or health commands offline."""
    if action not in {"bootstrap", "health"}:
        raise ValueError("Unknown Argo Workflows action")
    validate_namespace(root)
    kube = kubectl(state_root)
    result = [namespace_command(kube)]
    if action == "bootstrap":
        result.extend(
            [
                [*kube, "get", "crd", *sorted(CRDS), "--ignore-not-found", "-o", "name"],
                [
                    *kube,
                    "get",
                    "priorityclass",
                    "workflow-controller",
                    "--ignore-not-found",
                    "-o",
                    "name",
                ],
                [*kube, "apply", "--server-side", "-f", str(root / ADDON / "namespace.yaml")],
                [*kube, "apply", "--server-side", "-f", "-"],
                namespace_command(kube),
            ]
        )
    result.extend(
        [
            [*kube, "rollout", "status", f"deployment/{name}", "--timeout=300s"]
            for name in ("workflow-controller", "argo-server")
        ]
    )
    return result


def execute(action: str, root: Path = ROOT, state_root: Path = ROOT) -> None:
    """Check the target and ownership before bootstrapping or checking health."""
    state_root = local_kind.normalize_state_root(state_root)
    expected = validate_namespace(root)
    local_kind.execute("health", state_root)
    plan = commands(action, root, state_root)
    current = local_kind.run(plan[0])
    validate_live_namespace(current, expected, allow_missing=action == "bootstrap")
    if action == "bootstrap":
        selection = load_selection(root)
        data = download_manifest(selection)
        if not current.strip() and (
            local_kind.run(plan[1]).strip() or local_kind.run(plan[2]).strip()
        ):
            raise ValueError(
                "Workflow CRDs or priority class already exist without an owned namespace"
            )
        local_kind.run(plan[3])
        validate_live_namespace(local_kind.run(plan[0]), expected, allow_missing=False)
        local_kind.run(plan[4], input_data=data)
        validate_live_namespace(local_kind.run(plan[5]), expected, allow_missing=False)
    for command in plan[-2:]:
        local_kind.run(command)
    print(f"Local Argo Workflows action completed: {action}")


def main(argv: list[str] | None = None) -> int:
    """Run the requested validation, preview, or authorized operation."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("validate", "asset-check", "bootstrap", "health"))
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--state-root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    try:
        if args.action == "validate":
            selection = load_selection()
            validate_namespace()
            print(f"Validated Argo Workflows {selection['version']} selection and namespace.")
        elif args.action == "asset-check":
            selection = load_selection()
            download_manifest(selection)
            print(f"Verified Argo Workflows {selection['version']} asset, topology and SHA-256.")
        elif args.execute:
            execute(args.action, state_root=args.state_root)
        else:
            state_root = local_kind.normalize_state_root(args.state_root)
            selection = load_selection()
            for command in commands(args.action, state_root=state_root):
                print(json.dumps(command))
            print(f"Manifest: {selection['url']} (SHA-256 {selection['sha256']})")
            print("Preview only. Add --execute to contact the selected kind cluster.")
    except (OSError, ValueError, TypeError, KeyError, yaml.YAMLError) as error:
        print(f"Local Argo Workflows error: {error}")
        return 1
    return 0
