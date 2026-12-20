"""Shared host admission inputs for provider and installation checks."""

from scripts.capabilities.host_admission import policy as admission

GIB = 1024**3


def request():
    return {
        "version": 1,
        "target": "qualification-target",
        "artifactDigest": "sha256:" + "a" * 64,
        "memory": [
            {"id": "nodes", "kind": "workload", "limitBytes": 12 * GIB},
            {"id": "browser", "kind": "browser", "limitBytes": GIB},
            {"id": "tools", "kind": "tooling", "limitBytes": 2 * GIB, "cpuMillicores": 1000},
        ],
        "disk": [
            {"id": name, "category": name, "limitBytes": size * GIB, "path": "/" + name}
            for name, size in (("retained", 11), ("images", 12), ("runtime", 4), ("preparation", 8))
        ],
    }


def observation(value):
    return {
        "version": 1,
        "requestDigest": admission.digest(value),
        "hostId": "sha256:" + "b" * 64,
        "target": value["target"],
        "observedAt": 1000,
        "memAvailableBytes": 19 * GIB,
        "memory": {item["id"]: {"residentBytes": 0} for item in value["memory"]},
        "disk": {
            item["id"]: {
                "physicalId": item["id"],
                "filesystemId": "physical-store",
                "availableBytes": 45 * GIB,
                "residentBytes": 0,
            }
            for item in value["disk"]
        },
    }
