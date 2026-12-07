"""Prepare private input and admission evidence for direct minimal-demo bootstrap."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from typing import Any

from ....capabilities.host_admission import observation as host
from ....capabilities.host_admission import policy as admission
from ....local_kind import ROOT, normalize_state_root
from ....runtime import diagnostics as failure
from .. import runtime
from ..profile import MINIMAL_PROFILE, Target, identity, load_profile
from . import bootstrap, docker

SELECTION_FIELDS = {
    "version",
    "providerRevision",
    "artifactDigest",
    "consumer",
    "dockerContext",
    "dockerEndpoint",
    "dockerEngineId",
    "loopbackHttpsPort",
    "hostId",
    "toolingCgroupIds",
    "attemptsRoot",
    "memory",
    "disk",
}
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
REVISION = re.compile(r"[0-9a-f]{40}")


def unique_keys(items: list[tuple[str, Any]]) -> dict[str, Any]:
    value = dict(items)
    if len(value) != len(items):
        raise ValueError("Duplicate reviewed input field")
    return value


def private_selection(path: Path) -> dict[str, Any]:
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise ValueError("Expected a canonical private selection path")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        metadata = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_uid != os.geteuid()
            or metadata.st_mode & 0o077
            or metadata.st_nlink != 1
        ):
            raise ValueError("Expected a private ordinary selection file")
        data = stream.read(65537)
    if len(data) > 65536:
        raise ValueError("Selection exceeds its size limit")
    value = json.loads(data, object_pairs_hook=unique_keys)
    if (
        not isinstance(value, dict)
        or set(value) != SELECTION_FIELDS
        or type(value["version"]) is not int
        or value["version"] != 1
    ):
        raise ValueError("Unexpected reviewed selection fields")
    if any(
        not isinstance(value[key], str)
        for key in SELECTION_FIELDS
        - {"version", "loopbackHttpsPort", "toolingCgroupIds", "memory", "disk"}
    ):
        raise ValueError("Invalid reviewed selection values")
    if (
        not REVISION.fullmatch(value["providerRevision"])
        or any(not DIGEST.fullmatch(value[key]) for key in ("artifactDigest", "hostId"))
        or not re.fullmatch(r"[a-zA-Z0-9:_-]{1,128}", value["dockerEngineId"])
        or not value["dockerEndpoint"].startswith("unix:///")
        or len(value["dockerEndpoint"]) > 256
        or any(ord(char) < 32 for char in value["dockerEndpoint"])
        or type(value["loopbackHttpsPort"]) is not int
    ):
        raise ValueError("Explicit reviewed revision, artifact, boot, daemon and port required")
    return value


def reviewed_checkout(checkout: Path, selection: dict) -> None:
    """Check the selected Git source and use that source's own artifact algorithm."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}

    def checked(args: list[str]) -> str:
        # Keep Git and the pinned offline command bounded and their raw output private.
        return subprocess.check_output(
            args, cwd=checkout, env=env, stderr=subprocess.PIPE, text=True, timeout=15
        ).strip()

    git = ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(checkout)]
    if (
        not (checkout / ".git").exists()
        or checked([*git, "rev-parse", "--show-toplevel"]) != str(checkout)
        or checked([*git, "rev-parse", "HEAD"]) != selection["providerRevision"]
        or checked([*git, "status", "--porcelain", "--untracked-files=all"])
    ):
        raise failure.IdentityMismatch("Reviewed provider checkout or revision differs")
    artifact = checked(
        [sys.executable, "-E", "-s", "-B", "-m", "scripts.minimal_bootstrap", "source-digest"]
    )
    if artifact != selection["artifactDigest"]:
        raise failure.IdentityMismatch("Reviewed provider artifact differs")
    load_profile(checkout / "clusters/local-kind/minimal-demo/profile.yaml", name=MINIMAL_PROFILE)


def request_for(selection: dict, target: Target) -> dict:
    request = {
        "version": 1,
        "target": target.name,
        "artifactDigest": selection["artifactDigest"],
        "memory": selection["memory"],
        "disk": selection["disk"],
    }
    bootstrap.validate_request(target, request, selection["artifactDigest"])
    for kind, allowed in (
        ("memory", {"id", "kind", "limitBytes", "cpuMillicores", "cgroup"}),
        ("disk", {"id", "category", "limitBytes", "path"}),
    ):
        if any(set(item) - allowed for item in request[kind]):
            raise ValueError("Unexpected resource account field")
    scopes = selection["toolingCgroupIds"]
    tooling = [item for item in request["memory"] if item["kind"] == "tooling"]
    if (
        not isinstance(scopes, dict)
        or set(scopes) != {item["id"] for item in tooling}
        or any(
            not isinstance(value, str) or not DIGEST.fullmatch(value) for value in scopes.values()
        )
        or any(not Path(item.get("cgroup", "")).is_absolute() for item in tooling)
        or any(not Path(item["path"]).is_absolute() for item in request["disk"])
    ):
        raise ValueError("Reviewed absolute disk and tooling paths and scope identities required")
    return request


def prepare(selection_path: Path, provider_checkout: Path, *, execute: bool) -> dict:
    with failure.phase("reviewed-selection", "invalid-configuration"):
        selection = private_selection(selection_path)
        target = Target(
            selection["consumer"],
            selection["dockerContext"],
            Path(selection["attemptsRoot"]),
            MINIMAL_PROFILE,
            selection["loopbackHttpsPort"],
        )
        root = target.state_root
        if (
            not target.consumer.startswith("qual-")
            or str(root) != selection["attemptsRoot"]
            or root.stat().st_uid != os.geteuid()
            or root.stat().st_mode & 0o077
        ):
            raise ValueError("Expected a disposable qual- consumer and an existing private root")
        request = request_for(selection, target)
    with failure.phase("reviewed-provider", "invalid-configuration"):
        checkout = normalize_state_root(provider_checkout)
        if any(
            path.is_relative_to(tree)
            for path in (selection_path, root)
            for tree in (ROOT, checkout)
        ):
            raise ValueError("Keep the selection and attempts outside the provider checkouts")
        reviewed_checkout(checkout, selection)
    result = {
        **bootstrap.preview(target, "prepare"),
        "effects": "Read-only host preparation with private attempt evidence",
        "context": target.context,
        "profileDigest": identity(target)["profileDigest"],
        "providerRevision": selection["providerRevision"],
        "artifactDigest": request["artifactDigest"],
        "selectionDigest": admission.digest(selection),
        "requestDigest": admission.digest(request),
        "liveAdmission": False,
    }

    if not execute:
        return result

    # A new directory is the state root for the exact later invocation. Never
    # resume preparation into a directory that may hold an earlier receipt.
    with failure.phase("attempt-inputs", "private-evidence-unavailable"):
        attempt = Path(tempfile.mkdtemp(prefix=f"{target.name}-", dir=root))
        target = replace(target, state_root=attempt)
        request_path = attempt / "admission-request.json"
        receipt_path = attempt / "admission.json"
        docker.write_receipt(attempt / "selection.json", selection, exclusive=True)
        docker.write_receipt(request_path, request, exclusive=True)
    result.update(
        stateRoot=str(attempt),
        kubeconfig=str(target.path("kubeconfig")),
        providerCheckout=str(checkout),
        admissionReceipt=str(receipt_path),
        startedAt=int(time.time()),
        execution="read-only",
    )

    try:
        # Provider commands print progress. Keep stdout a single JSON receipt.
        with redirect_stdout(sys.stderr), runtime.deadline(90):
            observe(target, selection, request, result)
    except (failure.Failure, KeyboardInterrupt) as error:
        result["failure"] = failure.evidence(error, "host-preparation")
    result["finishedAt"] = int(time.time())
    if result["liveAdmission"]:
        result["bootstrapArgv"] = [
            "-m",
            "scripts.minimal_bootstrap",
            "qualify",
            "--consumer",
            target.consumer,
            "--docker-context",
            target.docker_context,
            "--state-root",
            str(attempt),
            "--https-port",
            str(target.https_port),
            "--request",
            str(request_path),
            "--host-id",
            selection["hostId"],
        ]
    with failure.phase("attempt-receipt", "private-evidence-unavailable"):
        docker.write_receipt(receipt_path, result)
    return result


def verify_scope(selection: dict, memory: dict) -> None:
    if any(
        memory[account].get("cgroupId") != scope
        for account, scope in selection["toolingCgroupIds"].items()
    ):
        raise failure.IdentityMismatch("Reviewed tooling cgroup changed")


def verify_daemon(target: Target, selection: dict) -> None:
    if runtime.engine(target) != selection["dockerEndpoint"]:
        raise failure.IdentityMismatch("Reviewed Docker endpoint changed")
    engine_id = json.loads(
        runtime.command(
            target,
            ["docker", "--context", target.docker_context, "info", "--format", "{{json .ID}}"],
        )
    )
    if engine_id != selection["dockerEngineId"]:
        raise failure.IdentityMismatch("Reviewed Docker daemon changed")


def physical_id(host_id: str, path: Path) -> str:
    info = path.stat()
    return admission.digest([host_id, info.st_dev, info.st_ino])


def store_ids(boot: str, stores: dict[str, list[Path]]) -> dict[str, list[str]]:
    return {
        category: sorted({physical_id(boot, path) for path in paths})
        for category, paths in stores.items()
    }


def observe(target: Target, selection: dict, request: dict, result: dict) -> None:
    boot = selection["hostId"]
    with failure.phase("host-identity", "host-evidence-unavailable"):
        if host.host_id() != boot:
            raise failure.IdentityMismatch("Reviewed host boot changed")
    with failure.phase("tooling-scope", "invalid-configuration"):
        verify_scope(selection, host.memory_observation(request))
    with failure.phase("loopback-port", "port-conflict"):
        bootstrap.listener_available(target)

    with failure.phase("docker-daemon", "invalid-configuration"):
        verify_daemon(target, selection)
    with failure.phase("pinned-tools", "missing-prerequisite"):
        endpoint = runtime.prerequisites(target, creating=True)
        if endpoint != selection["dockerEndpoint"]:
            raise failure.IdentityMismatch("Reviewed Docker endpoint changed")
        versions = runtime.tools(target)
        if versions["kubectl"] != "v1.35.0":
            raise ValueError("Preparation requires the checked kubectl v1.35.0")
        result["toolVersions"] = versions
    with failure.phase("daemon-prerequisites", "missing-prerequisite"):
        bootstrap.cached_image(target)
        runtime.command(
            target, ["docker", "--context", target.docker_context, "network", "inspect", "kind"]
        )
        if target.name in runtime.clusters(target):
            raise failure.IdentityMismatch("Reviewed cluster already exists")

    with failure.phase("physical-stores", "unsupported-storage"):
        if runtime.remaining_timeout(15) < 15:
            raise TimeoutError("Insufficient deadline for native daemon proof")
        stores = bootstrap.physical_engine(target, endpoint)
        bootstrap.verify_stores(request, None, stores)
        roots = store_ids(boot, stores)
    with failure.phase("physical-admission", "invalid-configuration"):
        if runtime.remaining_timeout(30) < 30:
            raise TimeoutError("Insufficient deadline for fresh host observation")
        try:
            observation = host.observe(request, expected_host_id=boot)
        except admission.Refusal as error:
            raise failure.Failure({"phase": "physical-admission", "category": error.code}) from None
        bootstrap.verify_stores(request, observation, stores)
        verify_scope(selection, observation["memory"])
        if store_ids(boot, stores) != roots or any(
            physical_id(boot, Path(item["path"])) != observation["disk"][item["id"]]["physicalId"]
            for item in request["disk"]
        ):
            raise failure.IdentityMismatch("Physical stores changed during observation")
        verify_daemon(target, selection)
        decision = admission.evaluate(
            request, observation, host_id=host.host_id(), now=int(time.time())
        )
        result.update(
            admission=decision,
            dockerEndpoint=endpoint,
            dockerEngineId=selection["dockerEngineId"],
            toolingCgroupIds=selection["toolingCgroupIds"],
            dockerStoreIds=roots,
            diskAccounts=observation["disk"],
        )
        if not decision["admitted"]:
            raise failure.Failure({"phase": "physical-admission", "category": "resource-floor"})
        result["liveAdmission"] = True
