"""Read immutable Git inputs and observe an explicit local Docker endpoint."""

import os
import re
import subprocess  # noqa: S404  Catch failures from the bounded runner.
from pathlib import Path
from typing import Any

from .. import Kubectl  # noqa: TID252  Use the checkout-bound command builder.
from ..declarations import validate_declaration  # noqa: TID252  Bind to the selected source tree.
from ..runtime import checked_output  # noqa: TID252  Bind to the selected source tree.
from ._files import Refusal, mapping, private
from ._policy import profile


def _git(root: Path, *args: str) -> bytes:
    return checked_output(
        [
            "git",
            "--no-replace-objects",
            "--literal-pathspecs",
            "--no-optional-locks",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "protocol.allow=never",
            *args,
        ],
        root,
        env={
            "PATH": os.environ["PATH"],
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_NO_LAZY_FETCH": "1",
        },
        timeout=30,
        limit=16 * 1024 * 1024,
    )


def clean_revision(root: Path) -> str:
    """Reject hidden entries, changes, nested checkouts and moving HEADs."""
    if Path(os.fsdecode(_git(root, "rev-parse", "--show-toplevel").rstrip(b"\n"))) != root:
        raise Refusal("Select the environment checkout root.")
    head = ("rev-parse", "--verify", "HEAD^{commit}")
    revision = _git(root, *head)
    flags = _git(root, "ls-files", "-v", "-z")
    if (
        any(item[:1].islower() or item.startswith(b"S ") for item in flags.split(b"\0"))
        or _git(
            root, "status", "--porcelain=v1", "--untracked-files=all", "--ignore-submodules=none"
        )
        or revision != _git(root, *head)
    ):
        raise Refusal("Use a clean, reviewed environment checkout at a stable HEAD.")
    return revision.decode().strip()


def _blob(root: Path, revision: str, name: str) -> bytes:
    if not _git(root, "ls-tree", revision, "--", name).startswith(
        (b"100644 blob ", b"100755 blob ")
    ):
        raise Refusal("A reviewed, regular Git input is required.")
    return _git(root, "cat-file", "blob", f"{revision}:{name}")


def _pin(pin: dict[str, Any], provider: Path) -> str:
    source = pin.get("source")
    if (
        type(pin.get("schemaVersion")) is not int
        or pin.get("schemaVersion") != 1
        or not isinstance(source, dict)
        or source.get("repository") != "https://github.com/stanimirivanov/k8s-infrastructure.git"
        or not isinstance(source.get("revision"), str)
        or not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", source["revision"])
    ):
        raise Refusal("The provider pin must select an exact k8s-infrastructure commit.")
    revision = str(source["revision"])
    if (
        _git(provider, "rev-parse", "--verify", "--quiet", f"{revision}^{{commit}}")
        .decode()
        .strip()
        != revision
    ):
        raise Refusal("The exact pinned provider commit is unavailable in this checkout.")
    return revision


def reviewed(
    provider: Path, environment: Path, revision: str, name: str, target: str
) -> dict[str, Any]:
    """Resolve the selected declaration, provider revision and supported root files."""
    schema = provider / "clusters/local-kind/registered-kind/declaration-v1.schema.json"
    declaration = mapping(validate_declaration(_blob(environment, revision, name), schema=schema))
    try:
        pin = _pin(mapping(_blob(environment, revision, declaration["providerPin"])), provider)
    except subprocess.CalledProcessError:
        raise Refusal("The exact pinned provider commit is unavailable in this checkout.") from None
    module = "clusters/local-kind/" + declaration["profile"]
    for entry in _git(provider, "ls-tree", "-z", "--name-only", f"{pin}:{module}").split(b"\0"):
        if entry != b"main.tf" and (
            entry.endswith(
                (
                    b".tf",
                    b".tf.json",
                    b".tofu",
                    b".tofu.json",
                    b".auto.tfvars",
                    b".auto.tfvars.json",
                )
            )
            or entry in {b"terraform.tfvars", b"terraform.tfvars.json"}
        ):
            raise Refusal(
                "Unsupported configuration in the pinned baseline root. Review the profile before using this pin."
            )
    for filename in ("main.tf", ".terraform.lock.hcl"):
        _blob(provider, pin, f"{module}/{filename}")
    if declaration.get("databaseCapability"):
        if target == "perfeng/checkout-439":
            raise Refusal("Use a separate disposable target for the database capability.")
        _blob(provider, pin, f"{module}/database.json")
        _blob(provider, pin, "clusters/local-kind/isolated-network-local/database/releases.json")
    return profile(declaration) | {"revision": pin}


def observe_daemon(host: str) -> str:
    """Read the selected daemon without inheriting Docker context overrides."""
    if not re.fullmatch(r"unix:///[^\s\x00-\x1f\x7f]+", host):
        raise Refusal("Use an explicit local Unix Docker socket.")
    try:
        daemon = (
            checked_output(
                ["docker", "--host", host, "info", "--format", "{{.ID}}"],
                Path.cwd(),
                env={key: os.environ[key] for key in ("PATH", "HOME") if key in os.environ},
                timeout=15,
                limit=4096,
            )
            .decode()
            .rstrip("\n")
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        raise Refusal("Could not observe the selected Docker daemon.") from None
    if not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9:._-]*", daemon):
        raise Refusal("Docker did not report a daemon ID.")
    return daemon


def live_uid(config: Path, context: str, home: Path, *, expected: str) -> str:
    """Observe the private, previously CA-checked target and enforce its recorded UID."""
    private(config)

    def command(args: list[str], *, input_data: bytes | None) -> str:
        return (
            checked_output(
                args,
                home,
                env={"PATH": os.environ["PATH"], "HOME": str(home)},
                timeout=15,
                limit=4096,
            )
            .decode()
            .rstrip("\n")
        )

    try:
        uid = Kubectl(config, context, command).run(
            ["get", "namespace", "kube-system", "-o", "jsonpath={.metadata.uid}"],
            request_timeout=10,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        raise Refusal("Could not read the live kube-system UID.") from None
    if not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9-]*", uid):
        raise Refusal("The live kube-system UID is invalid.")
    if expected and uid != expected:
        raise Refusal("The live kube-system UID differs from the registration.")
    return uid
