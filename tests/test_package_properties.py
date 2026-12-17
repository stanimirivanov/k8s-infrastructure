"""Check public object and qualification contracts without a cluster."""

import socket

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pytest_socket import SocketBlockedError

from src.k8s_infrastructure_provider import contains, fingerprint
from src.k8s_infrastructure_qualification import assert_job_completed


def test_unit_socket_guard() -> None:
    with pytest.warns(UserWarning, match="socket.socket"), pytest.raises(SocketBlockedError):
        socket.socket().close()


@given(st.dictionaries(st.text(), st.integers()))
def test_crd_fingerprint_ignores_map_order(fields: dict[str, int]) -> None:
    def crd(properties: dict[str, int]) -> dict[str, object]:
        return {"kind": "CustomResourceDefinition", "spec": {"properties": properties}}

    assert fingerprint(crd(fields)) == fingerprint(crd(dict(reversed(fields.items()))))


@given(st.lists(st.integers()))
def test_containment_allows_only_empty_list_omission(values: list[int]) -> None:
    assert contains({"values": values}, {}) == (not values)
    assert contains({"values": values}, {"values": values, "other": 1})


@given(st.permutations(["Complete", "Failed", "Suspended"]))
def test_failure_overrides_completion_in_any_order(names: list[str]) -> None:
    conditions = [{"type": name, "status": "True"} for name in names]
    with pytest.raises(AssertionError, match="reported Failed"):
        assert_job_completed(
            {"kind": "Job", "apiVersion": "batch/v1", "status": {"conditions": conditions}}
        )


@pytest.mark.parametrize("condition", [None, {}, {"type": "Complete", "status": True}])
def test_malformed_job_conditions_are_invalid_evidence(condition: object) -> None:
    with pytest.raises(ValueError, match="Each Job condition"):
        assert_job_completed(
            {"kind": "Job", "apiVersion": "batch/v1", "status": {"conditions": [condition]}}
        )


@pytest.mark.parametrize(
    "job", [{}, {"kind": "Job", "apiVersion": "batch/v1", "status": {"conditions": {}}}]
)
def test_non_job_or_malformed_status_is_refused(job: dict) -> None:
    with pytest.raises(ValueError, match="Job"):
        assert_job_completed(job)


@pytest.mark.parametrize("status", ["Unknown", "False", "True"])
def test_only_positive_completion_is_success(status: str) -> None:
    job = {
        "kind": "Job",
        "apiVersion": "batch/v1",
        "status": {"conditions": [{"type": "Complete", "status": status}]},
    }
    if status == "True":
        assert_job_completed(job)
    else:
        with pytest.raises(AssertionError, match="no Complete"):
            assert_job_completed(job)
