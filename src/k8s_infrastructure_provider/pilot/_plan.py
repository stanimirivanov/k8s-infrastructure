"""Validate the public tofu show -json projection for the two historical profiles."""

from typing import Any

from ..cli import rehearsal  # noqa: TID252  Use the selected archive vocabulary.

PROVIDER = "registry.terraform.io/elioseverojunior/kind"
PACKAGE = "terraform-provider-kind_0.0.4_linux_amd64.zip"
ADDRESS = "kind_cluster.pilot"
CLUSTER_LABEL = "io.x-k8s.kind.cluster"


def validate_plan(data: dict[str, Any], action: str, name: str) -> list[dict[str, Any]]:
    if name not in {profile[0] for profile in rehearsal.PROFILES.values()} or action not in {
        "create",
        "repeat",
        "destroy",
    }:
        raise ValueError("Unexpected or incomplete #74 saved plan")
    if name != rehearsal.PROFILES["pilot"][0] and action == "destroy":
        raise ValueError("Retirement of this retained profile requires a separate workflow.")
    version = data.get("format_version")
    if (
        not isinstance(version, str)
        or version.split(".")[0] != "1"
        or data.get("errored") is not False
        or data.get("complete", True) is not True
        or data.get("deferred_changes")
        or data.get("action_invocations")
        or data.get("output_changes")
        or data.get("variables", {}).get("cluster_name", {}).get("value") != name
    ):
        raise ValueError("Unexpected or incomplete #74 saved plan")
    expected = {"create": ["create"], "destroy": ["delete"], "repeat": ["no-op"]}[action]
    items = data.get("resource_changes", [])
    if not isinstance(items, list) or len(items) != 1:
        raise ValueError("The saved plan must contain only the registered pilot resource")
    (item,) = items
    change = item.get("change", {})
    value = change.get("before" if action == "destroy" else "after")
    if (
        item.get("address") != ADDRESS
        or item.get("mode") != "managed"
        or item.get("provider_name") != PROVIDER
        or item.get("previous_address")
        or item.get("deposed")
        or change.get("actions") != expected
        or not isinstance(value, dict)
        or value.get("name") != name
        or change.get("importing")
    ):
        raise ValueError("The saved plan proposes an unapproved action or target")
    drift = data.get("resource_drift", [])
    if not isinstance(drift, list):
        raise ValueError("Invalid drift summary in the saved plan")
    return [{"address": entry["address"], "actions": entry["change"]["actions"]} for entry in drift]
