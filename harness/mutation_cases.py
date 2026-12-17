"""Offline public API cases collected only inside the mutation sandbox."""

import pytest

from k8s_infrastructure_provider import contains, fingerprint, reference
from k8s_infrastructure_qualification import assert_job_completed


def test_object_identity() -> None:
    for namespace in ({}, {"namespace": "demo"}):
        item = {"kind": "Job", "metadata": {"name": "a", **namespace}}
        assert reference(item) == ("Job", "a", namespace.get("namespace"))
    with pytest.raises(KeyError):
        reference({"kind": "Job", "metadata": {}})


def test_matching_fields() -> None:
    assert contains({"items": []}, {})
    assert contains({"a": [1]}, {"a": [1], "b": 2})
    for other in (None, {}, {"a": {}}, {"a": [2]}, {"a": [1, 2]}, {"a": []}):
        assert not contains({"a": [1]}, other)
    assert not contains({"a": None}, {})
    assert not contains({"a": []}, {"a": None})


def test_priority_defaults_and_overrides() -> None:
    item = {"kind": "PriorityClass", "value": 100, "description": "Build jobs"}
    assert fingerprint(item) == "ea7953a30f2d41356267cdfbe201e0159b04ef668c44b98b37a06af3cd3f45a6"
    for field, value in (("globalDefault", True), ("preemptionPolicy", "Never")):
        assert fingerprint(item) != fingerprint(item | {field: value})


def test_crd_defaults() -> None:
    item = {"kind": "CustomResourceDefinition"}
    defaults = {"conversion": {"strategy": "None"}, "preserveUnknownFields": False}
    assert fingerprint(item) == fingerprint(item | {"spec": defaults})
    assert fingerprint(item) != fingerprint(item | {"spec": {"group": "example.org"}})


JOB = {"kind": "Job", "apiVersion": "batch/v1"}
COMPLETE = {"type": "Complete", "status": "True"}


def test_job_evidence() -> None:
    for field in JOB:
        with pytest.raises(ValueError, match="Expected a batch/v1 Job observation"):
            assert_job_completed(JOB | {field: "other"})
    for status in (None, {}, {"conditions": {}}):
        with pytest.raises(ValueError, match="Job observation requires status.conditions"):
            assert_job_completed(JOB | {"status": status})
    for invalid in (None, {}, COMPLETE | {"type": 1}, COMPLETE | {"status": True}):
        with pytest.raises(ValueError, match="Each Job condition"):
            assert_job_completed(JOB | {"status": {"conditions": [invalid]}})


def test_terminal_conditions() -> None:
    failed = {"type": "Failed", "status": "True"}
    for status in ("False", "Unknown"):
        assert_job_completed(
            JOB | {"status": {"conditions": [COMPLETE, failed | {"status": status}]}}
        )
        with pytest.raises(AssertionError, match="Job has no Complete condition with status True"):
            assert_job_completed(JOB | {"status": {"conditions": [COMPLETE | {"status": status}]}})
    with pytest.raises(AssertionError, match="Job reported Failed"):
        assert_job_completed(JOB | {"status": {"conditions": [COMPLETE, failed]}})
