"""Prepare private input and admission evidence for direct minimal-demo bootstrap."""

from __future__ import annotations

import json
import os
import re
import secrets
import shlex
import stat
import sys
import sysconfig
import tempfile
import time
from contextlib import ExitStack, redirect_stdout
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import host_admission  # noqa: TID252  Use the selected archive.
from .. import runtime as failure  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ..isolated import compat as isolated  # noqa: TID252  Use the selected archive.
from ..perfeng import compat as perfeng  # noqa: TID252  Use the selected archive.
from ..runtime import checked_output  # noqa: TID252  Use the selected archive.
from ..sources import extract_reviewed_archive  # noqa: TID252  Use the selected archive.
from . import _checks as bootstrap
from . import _docker as docker
from ._types import Document

if TYPE_CHECKING:
    from ._bootstrap import Bootstrap
normalize_state_root = perfeng.normalize_state_root

admission = host_admission.compat
host = admission.observation
MINIMAL_PROFILE = isolated.MINIMAL_PROFILE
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
    "diskPhysicalIds",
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


def private_json(path: Path, *, limit: int = 65536) -> Any:
    """Read bounded, unshared, operator-owned private JSON."""
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise ValueError("Expected a canonical private input path")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        metadata = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_uid != os.geteuid()
            or metadata.st_mode & 0o077
            or metadata.st_nlink != 1
        ):
            raise ValueError("Expected a private ordinary input file")
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Private input exceeds its size limit")
    return json.loads(data, object_pairs_hook=unique_keys)


def private_selection(path: Path) -> dict[str, Any]:
    value = private_json(path)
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
        - {"version", "loopbackHttpsPort", "toolingCgroupIds", "diskPhysicalIds", "memory", "disk"}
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


def git_output(checkout: Path, args: list[str], *, limit: int = 65536) -> bytes:
    return checked_output(
        [
            "git",
            "--no-optional-locks",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.attributesFile=/dev/null",
            "-c",
            "protocol.allow=never",
            *args,
        ],
        checkout,
        env={
            "PATH": os.environ.get("PATH", os.defpath),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_ATTR_NOSYSTEM": "1",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_NO_REPLACE_OBJECTS": "1",
        },
        timeout=15,
        limit=limit,
    )


def request_for(selection: Document, target: Target) -> Document:
    request = {
        "version": 1,
        "target": target.name,
        "artifactDigest": selection["artifactDigest"],
        "memory": selection["memory"],
        "disk": selection["disk"],
    }
    bootstrap.validate_request(target, request, selection["artifactDigest"])
    for accounts, allowed in (
        (request["memory"], {"id", "kind", "limitBytes", "cpuMillicores", "cgroup"}),
        (request["disk"], {"id", "category", "limitBytes", "path"}),
    ):
        if any(set(item) - allowed for item in accounts):
            raise ValueError("Unexpected resource account field")
    tooling = [item for item in request["memory"] if item["kind"] == "tooling"]
    for selected, accounts in (
        (selection["toolingCgroupIds"], tooling),
        (selection["diskPhysicalIds"], request["disk"]),
    ):
        if (
            not isinstance(selected, dict)
            or set(selected) != {item["id"] for item in accounts}
            or any(
                not isinstance(value, str) or not DIGEST.fullmatch(value)
                for value in selected.values()
            )
        ):
            raise ValueError("Reviewed identities required for all tooling and disk accounts")
    if any(not Path(item.get("cgroup", "")).is_absolute() for item in tooling) or any(
        not Path(item["path"]).is_absolute() for item in request["disk"]
    ):
        raise ValueError("Reviewed absolute disk and tooling paths required")
    return request


def verify_directory(path: Path, expected: os.stat_result) -> None:
    try:
        actual = normalize_state_root(path).stat()
    except (OSError, ValueError):
        raise failure.IdentityMismatch("Private attempt directory changed") from None
    if (
        not os.path.samestat(actual, expected)
        or actual.st_uid != os.geteuid()
        or actual.st_mode & 0o077
    ):
        raise failure.IdentityMismatch("Private attempt directory changed")


def verify_scope(selection: Document, memory: Document) -> None:
    if any(
        memory[account].get("cgroupId") != scope
        for account, scope in selection["toolingCgroupIds"].items()
    ):
        raise failure.IdentityMismatch("Reviewed tooling cgroup changed")


def physical_id(host_id: str, path: Path) -> str:
    info = path.stat()
    return admission.digest([host_id, info.st_dev, info.st_ino])


def store_ids(boot: str, stores: dict[str, list[Path]]) -> dict[str, list[str]]:
    return {
        category: sorted({physical_id(boot, path) for path in paths})
        for category, paths in stores.items()
    }


@dataclass
class Preparation:
    """Verify an exact Git archive before collecting read-only admission evidence."""

    provider: Bootstrap

    def reviewed_checkout(self, checkout: Path, selection: Document) -> None:
        """Check the local Git revision and status without executing its Python."""
        if not (checkout / ".git").exists():
            raise failure.IdentityMismatch("Expected an exact Git checkout")
        # Git can invoke configured clean filters while checking worktree files.
        keys = git_output(checkout, ["config", "--name-only", "--list"]).splitlines()
        if any(key.startswith(b"filter.") for key in keys):
            raise ValueError("Reviewed checkout must not configure Git content filters")
        if (
            git_output(checkout, ["rev-parse", "--show-toplevel"]).rstrip(b"\n")
            != os.fsencode(checkout)
            or git_output(checkout, ["rev-parse", "HEAD"]).strip()
            != selection["providerRevision"].encode("ascii")
            or git_output(checkout, ["status", "--porcelain", "--untracked-files=all"])
        ):
            raise failure.IdentityMismatch("Reviewed provider checkout or revision differs")
        self.provider.lifecycle.profiles.load_profile(
            checkout / "clusters/local-kind/minimal-demo/profile.yaml", name=MINIMAL_PROFILE
        )

    def verify_artifact(self, checkout: Path, selection: Document) -> None:
        """Run the selected digest algorithm from a private archive of the pin."""
        archive = git_output(
            checkout, ["archive", "--format=tar", selection["providerRevision"]], limit=16 * 1024**2
        )
        with tempfile.TemporaryDirectory(prefix="reviewed-provider-", dir="/tmp") as directory:
            source = Path(directory)
            extract_reviewed_archive(
                archive,
                source,
                git_output(
                    checkout,
                    [
                        "ls-tree",
                        "-rz",
                        selection["providerRevision"],
                        "--",
                        "scripts",
                        "src",
                        "clusters/local-kind",
                        "uv.lock",
                    ],
                    limit=1024**2,
                ),
            )
            self.provider.lifecycle.profiles.load_profile(
                source / "clusters/local-kind/minimal-demo/profile.yaml", name=MINIMAL_PROFILE
            )
            # Skip startup hooks while retaining the current locked dependencies.
            runner = (
                "import runpy, sys\n"
                "sys.path.extend(sys.argv[1:3])\n"
                "del sys.argv[1:3]\n"
                "sys.path.insert(0, '.')\n"
                "runpy.run_module('scripts.minimal_bootstrap', run_name='__main__', alter_sys=True)\n"
            )
            artifact = checked_output(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    "-B",
                    "-c",
                    runner,
                    sysconfig.get_path("purelib"),
                    sysconfig.get_path("platlib"),
                    "source-digest",
                ],
                source,
                env={"PATH": os.defpath},
                timeout=15,
                limit=128,
            )
        if artifact.strip() != selection["artifactDigest"].encode("ascii"):
            raise failure.IdentityMismatch("Reviewed provider artifact differs")

    def prepare(self, selection_path: Path, provider_checkout: Path, *, execute: bool) -> Document:
        """Preview a reviewed selection or collect evidence in a new private attempt."""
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
            root_info = root.stat()
            if (
                not target.consumer.startswith("qual-")
                or str(root) != selection["attemptsRoot"]
                or root_info.st_uid != os.geteuid()
                or root_info.st_mode & 0o077
            ):
                raise ValueError(
                    "Expected a disposable qual- consumer and an existing private root"
                )
            request = request_for(selection, target)
        with failure.phase("reviewed-provider", "invalid-configuration"):
            checkout = normalize_state_root(provider_checkout)
            if any(
                path.is_relative_to(tree)
                for path in (selection_path, root)
                for tree in (self.provider.root, checkout)
            ):
                raise ValueError("Keep the selection and attempts outside the provider checkouts")
            self.reviewed_checkout(checkout, selection)
            if execute:
                self.verify_artifact(checkout, selection)
        result = {
            **bootstrap.preview(target, "prepare"),
            "effects": "Read-only host preparation with private attempt evidence",
            "context": target.context,
            "profileDigest": self.provider.lifecycle.profiles.identity(target)["profileDigest"],
            "providerRevision": selection["providerRevision"],
            "artifactDigest": request["artifactDigest"],
            "artifactVerified": execute,
            "selectionDigest": admission.digest(selection),
            "requestDigest": admission.digest(request),
            "liveAdmission": False,
        }

        if not execute:
            return result

        result["providerCheckout"] = str(checkout)
        return self.prepare_attempt(root_info, target, selection, request, result)

    def prepare_attempt(
        self,
        root_info: os.stat_result,
        target: Target,
        selection: Document,
        request: Document,
        result: Document,
    ) -> Document:
        with ExitStack() as descriptors:
            root = target.state_root
            with failure.phase("attempt-inputs", "private-evidence-unavailable"):
                attempt, descriptor, attempt_info = self._reserve(descriptors, root_info, target)
                target = replace(target, state_root=attempt)
                # Pin receipt writes to the directory even if its pathname changes.
                evidence = Path(f"/proc/self/fd/{descriptor}")
                request_path = attempt / "admission-request.json"
                receipt_path = attempt / "admission.json"
                docker.write_receipt(evidence / "selection.json", selection, exclusive=True)
                docker.write_receipt(evidence / request_path.name, request, exclusive=True)
            result.update(
                stateRoot=str(attempt),
                kubeconfig=str(target.path("kubeconfig")),
                admissionReceipt=str(receipt_path),
                startedAt=int(time.time()),
                execution="read-only",
            )

            try:
                # Provider commands print progress. Keep stdout a single JSON receipt.
                with redirect_stdout(sys.stderr), isolated.deadline(90):
                    self.observe(target, selection, request, result)
                with failure.phase("attempt-receipt", "private-evidence-unavailable"):
                    verify_directory(root, root_info)
                    verify_directory(attempt, attempt_info)
            except (failure.Failure, KeyboardInterrupt) as error:
                result["liveAdmission"] = False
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
                command = shlex.join(
                    ["uv", "run", "--locked", "--offline", "--no-sync", "python", "-B"]
                    + result["bootstrapArgv"]
                )
                result["bootstrapCommand"] = (
                    f"cd -- {shlex.quote(result['providerCheckout'])} && {command}"
                )
            with failure.phase("attempt-receipt", "private-evidence-unavailable"):
                docker.write_receipt(evidence / receipt_path.name, result)
            return result

    def verify_daemon(self, target: Target, selection: Document) -> None:
        if self.provider.lifecycle.runtime.engine(target) != selection["dockerEndpoint"]:
            raise failure.IdentityMismatch("Reviewed Docker endpoint changed")
        engine_id = json.loads(
            self.provider.lifecycle.runtime.command(
                target,
                ["docker", "--context", target.docker_context, "info", "--format", "{{json .ID}}"],
            )
        )
        if engine_id != selection["dockerEngineId"]:
            raise failure.IdentityMismatch("Reviewed Docker daemon changed")

    def observe(
        self, target: Target, selection: Document, request: Document, result: Document
    ) -> None:
        boot = selection["hostId"]
        endpoint = self._prerequisites(target, selection, request, result)
        with failure.phase("physical-stores", "unsupported-storage"):
            if self.provider.commands.remaining_timeout(15) < 15:
                raise TimeoutError("Insufficient deadline for native daemon proof")
            stores = self.provider.physical_engine(target, endpoint)
            bootstrap.verify_stores(request, None, stores)
            roots = store_ids(boot, stores)
        with failure.phase("physical-admission", "invalid-configuration"):
            if self.provider.commands.remaining_timeout(30) < 30:
                raise TimeoutError("Insufficient deadline for fresh host observation")
            try:
                observation = host.observe(request, expected_host_id=boot)
            except host_admission.Refusal as error:
                raise failure.Failure(
                    {"phase": "physical-admission", "category": error.code}
                ) from None
            bootstrap.verify_stores(request, observation, stores)
            verify_scope(selection, observation["memory"])
            disk_ids = {
                name: account["physicalId"] for name, account in observation["disk"].items()
            }
            if disk_ids != selection["diskPhysicalIds"]:
                raise failure.IdentityMismatch("Reviewed disk account changed")
            if store_ids(boot, stores) != roots or disk_ids != {
                item["id"]: physical_id(boot, Path(item["path"])) for item in request["disk"]
            }:
                raise failure.IdentityMismatch("Physical stores changed during observation")
            self.verify_daemon(target, selection)
            decision = host_admission.evaluate(
                request, observation, host_id=host.host_id(), now=int(time.time())
            )
            result.update(
                admission=decision,
                dockerEndpoint=endpoint,
                dockerEngineId=selection["dockerEngineId"],
                hostId=boot,
                toolingCgroupIds=selection["toolingCgroupIds"],
                dockerStoreIds=roots,
                diskPhysicalIds=disk_ids,
                diskAccounts=observation["disk"],
            )
            if not decision["admitted"]:
                raise failure.Failure({"phase": "physical-admission", "category": "resource-floor"})
            result["liveAdmission"] = True

    def _reserve(
        self, descriptors: ExitStack, root_info: os.stat_result, target: Target
    ) -> tuple[Path, int, os.stat_result]:
        # A new directory is the state root for the exact later invocation. Never
        # resume preparation into a directory that may hold an earlier receipt.
        with failure.phase("attempt-inputs", "private-evidence-unavailable"):
            root = target.state_root
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            verify_directory(root, root_info)
            root_fd = os.open(root, flags)
            descriptors.callback(os.close, root_fd)
            if not os.path.samestat(os.fstat(root_fd), root_info):
                raise failure.IdentityMismatch("Private attempts root changed")
            name = f"{target.name}-{secrets.token_hex(8)}"
            os.mkdir(name, mode=0o700, dir_fd=root_fd)
            descriptor = os.open(name, flags, dir_fd=root_fd)
            descriptors.callback(os.close, descriptor)
            attempt = root / name
            attempt_info = os.fstat(descriptor)
            verify_directory(attempt, attempt_info)
            return attempt, descriptor, attempt_info

    def _prerequisites(
        self, target: Target, selection: Document, request: Document, result: Document
    ) -> str:
        boot = selection["hostId"]
        with failure.phase("host-identity", "host-evidence-unavailable"):
            if host.host_id() != boot:
                raise failure.IdentityMismatch("Reviewed host boot changed")
        with failure.phase("tooling-scope", "invalid-configuration"):
            verify_scope(selection, host.memory_observation(request))
        with failure.phase("loopback-port", "port-conflict"):
            bootstrap.listener_available(target)

        with failure.phase("docker-daemon", "invalid-configuration"):
            self.verify_daemon(target, selection)
        with failure.phase("pinned-tools", "missing-prerequisite"):
            endpoint = self.provider.lifecycle.runtime.prerequisites(target, creating=True)
            if endpoint != selection["dockerEndpoint"]:
                raise failure.IdentityMismatch("Reviewed Docker endpoint changed")
            versions = self.provider.lifecycle.runtime.tools(target)
            if versions["kubectl"] != "v1.35.0":
                raise ValueError("Preparation requires the checked kubectl v1.35.0")
            result["toolVersions"] = versions
        with failure.phase("daemon-prerequisites", "missing-prerequisite"):
            self.provider.cached_image(target)
            self.provider.lifecycle.runtime.command(
                target, ["docker", "--context", target.docker_context, "network", "inspect", "kind"]
            )
            if target.name in self.provider.lifecycle.runtime.clusters(target):
                raise failure.IdentityMismatch("Reviewed cluster already exists")

        return endpoint
