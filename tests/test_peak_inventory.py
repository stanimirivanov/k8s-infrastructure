"""Preserve exact Kubernetes attempt chronology at the observation boundary."""

import pytest

from scripts import peak_observation


def test_reversed_submicrosecond_attempt_cannot_be_charged():
    with pytest.raises(ValueError, match="ended before"):
        peak_observation.attempt(
            {
                "terminated": {
                    "startedAt": "2026-01-01T00:00:00.000000002Z",
                    "finishedAt": "2026-01-01T00:00:00.000000001Z",
                }
            },
            None,
        )


def pod():
    return {
        "metadata": {
            "name": "job",
            "namespace": "default",
            "uid": "00000000-0000-0000-0000-000000000001",
        },
        "spec": {"nodeName": "worker", "containers": [{"name": "app"}]},
        "status": {
            "containerStatuses": [{"name": "app", "restartCount": 0, "state": {"waiting": {}}}]
        },
    }


def rows(items):
    return peak_observation.pod_attempts(
        {"items": items}, {"worker"}, window_start_ns=2_000_000_000
    )


def test_pending_and_finished_before_window():
    pending = pod()
    assert rows([pending])[0]["state"] == "waiting"
    pending["spec"].pop("nodeName")
    assert rows([pending]) == []
    old = pod()
    status = old["status"]["containerStatuses"][0]
    status.pop("state")
    status["lastState"] = {"terminated": {"finishedAt": "1970-01-01T00:00:01Z"}}
    assert rows([old]) == []


@pytest.mark.parametrize("size", [255, 256, 257])
def test_api_page_bound(size):
    items = [{"spec": {}}] * size
    if size > 256:
        with pytest.raises(ValueError, match="bound"):
            rows(items)
    else:
        assert rows(items) == []


@pytest.mark.parametrize("count", [511, 512, 513])
def test_attempt_bound(count):
    item = pod()
    item.pop("status")
    item["spec"]["containers"] = [{"name": f"app-{n}"} for n in range(count)]
    if count > 512:
        with pytest.raises(ValueError, match="bound"):
            rows([item])
    else:
        assert len(rows([item])) == count


@pytest.mark.parametrize("damage", ["pod", "status", "attempt", "name", "time", "state"])
def test_invalid_or_duplicate_identity(damage):
    item = pod()
    state = item["status"]["containerStatuses"][0]
    items = [item]
    if damage == "pod":
        items.append(item)
    elif damage == "status":
        state["name"] = "undeclared"
    elif damage == "attempt":
        state["state"] = state["lastState"] = {
            "terminated": {"containerID": "containerd://" + "a" * 64}
        }
    elif damage == "name":
        item["metadata"]["name"] = "!"
    elif damage == "time":
        state["state"] = {"running": {"startedAt": "yesterday"}}
    else:
        state["state"] = {"invalid": {}}
    with pytest.raises(ValueError):
        rows(items)
