"""Check terminal Job conditions in a saved observation."""

from collections.abc import Mapping


def assert_job_completed(job: Mapping[str, object]) -> None:
    """Require a complete and non-failed batch/v1 Job observation.

    Raise ValueError for missing or malformed evidence. Raise AssertionError
    when the observed Job has failed or has yet to complete.
    """
    if job.get("apiVersion") != "batch/v1" or job.get("kind") != "Job":
        raise ValueError("Expected a batch/v1 Job observation")
    status = job.get("status")
    if not isinstance(status, Mapping) or not isinstance(
        conditions := status.get("conditions"), list
    ):
        raise ValueError("Job observation requires status.conditions")
    active = _active_conditions(conditions)
    if "Failed" in active:
        raise AssertionError("Job reported Failed")
    if "Complete" not in active:
        raise AssertionError("Job has no Complete condition with status True")


def _active_conditions(conditions: list[object]) -> set[str]:
    active = set()
    for condition in conditions:
        if not isinstance(condition, Mapping):
            raise ValueError("Each Job condition must be an object")
        name, status = condition.get("type"), condition.get("status")
        if not isinstance(name, str) or status not in ("True", "False", "Unknown"):
            raise ValueError("Each Job condition requires a type and Kubernetes status")
        if status == "True":
            active.add(name)
    return active
