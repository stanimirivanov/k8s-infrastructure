"""Check Docker node ownership and loopback kubeconfig identity offline."""

import re

import yaml


def docker_nodes(output: str, cluster: str) -> dict[str, str]:
    nodes: dict[str, str] = {}
    for line in output.splitlines():
        fields = line.split()
        if len(fields) not in {2, 3}:
            raise ValueError("Unexpected Docker inventory response")
        identifier, name = fields[:2]
        label = fields[2] if len(fields) == 3 else None
        has_name = name.startswith(f"{cluster}-")
        if not has_name and label != cluster:
            continue
        if not has_name or label != cluster or not re.fullmatch(r"[a-f0-9]{64}", identifier):
            raise ValueError("Unowned or unexpected Docker node for the #74 target")
        if name in nodes or identifier in nodes.values():
            raise ValueError("Ambiguous Docker node identity for the #74 target")
        nodes[name] = identifier
    return nodes


def checked_config(output: bytes, expected: str) -> bytes:
    value = yaml.safe_load(output)
    if not isinstance(value, dict) or value.get("current-context") != expected:
        raise ValueError("kind returned an unexpected Kubernetes context")
    contexts = value.get("contexts", [])
    clusters = value.get("clusters", [])
    users = value.get("users", [])
    if not all(
        isinstance(items, list) and len(items) == 1 for items in (contexts, clusters, users)
    ):
        raise ValueError("Expected exactly one dedicated kubeconfig context, cluster and user")
    context = contexts[0]
    cluster = clusters[0]
    user = users[0]
    access = user.get("user", {})
    connection = cluster.get("cluster", {})
    # kind emits a numeric port on this exact TLS endpoint.
    endpoint = re.fullmatch(r"https://127[.]0[.]0[.]1:([0-9]{1,5})", connection.get("server", ""))
    if (
        context.get("name") != expected
        or context.get("context", {}).get("cluster") != expected
        or context.get("context", {}).get("user") != expected
        or cluster.get("name") != expected
        or user.get("name") != expected
        or endpoint is None
        or not 1 <= int(endpoint[1]) <= 65535
        or set(connection) != {"server", "certificate-authority-data"}
        or not connection["certificate-authority-data"]
        or set(access) != {"client-certificate-data", "client-key-data"}
        or not all(isinstance(value, str) and value for value in access.values())
    ):
        raise ValueError("kind kubeconfig does not select the approved loopback TLS target")
    return output
