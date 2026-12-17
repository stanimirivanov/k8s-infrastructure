"""Reserve a registered kind target without adopting existing resources."""

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ._files import Refusal, locked, occupied, private, read_receipt, sync_directory, write_receipt
from ._policy import encoded
from ._review import clean_revision, observe_daemon, reviewed

_FIELDS = {"target", "declaration", "dockerHost", "lock", "state", "kubeconfig"}
_BINDING = {"environment", "daemonId", "clusterName", "context", "schemaVersion"}


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"[^\x00-\x1f\x7f]+", value))


def _qualification(value: dict[str, Any]) -> bool:
    if not isinstance(value, dict) or not {"consumer", "httpsPort"} <= value.keys():
        return False
    port = value["httpsPort"]
    if type(port) is not int or not 1024 <= port <= 65535:
        return False
    if "auditPolicySha256" in value and not re.fullmatch(
        "[a-f0-9]{64}", value["auditPolicySha256"]
    ):
        return False
    extra = value.keys() - {"consumer", "httpsPort", "auditPolicySha256"}
    if (
        value["consumer"] == "perfeng-checkout"
        and extra <= {"databaseCapability"}
        and value.get("databaseCapability", True) is True
        and 11000 <= port <= 29999
    ):
        return True
    return (
        extra <= {"approvedTemplates"}
        and isinstance(value.get("approvedTemplates", []), list)
        and "auditPolicySha256" in value
        and bool(re.fullmatch("[a-z][a-z0-9-]{0,30}[a-z0-9]", value["consumer"]))
    )


def _validate(row: dict[str, Any], target: str) -> None:
    if (
        row.keys() - {"qualification", "kubeSystemUid"} != _FIELDS | _BINDING
        or type(row["schemaVersion"]) is not int
        or row["schemaVersion"] != 1
        or row["target"] != target
        or not all(_text(row[k]) for k in _FIELDS | (_BINDING - {"schemaVersion"}))
        or not row["environment"].startswith("/")
        or row["context"] != "kind-" + row["clusterName"]
        or not re.fullmatch("[a-z]([a-z0-9-]{0,47}[a-z0-9])?", row["clusterName"])
        or not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9:._-]*", row["daemonId"])
        or not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9-]*", row.get("kubeSystemUid", "x"))
        or ("qualification" in row and not _qualification(row["qualification"]))
    ):
        raise Refusal("Invalid target registration.")


def paths(row: dict[str, Any]) -> set[Path]:
    """Include both local backend sidecars, stripping just one leading dot."""
    for key in ("state", "lock", "kubeconfig"):
        path = Path(row[key])
        if not path.is_absolute() or str(path) != row[key] or path.name in {"..", ""}:
            raise Refusal("State, target lock and kubeconfig need dedicated absolute paths.")
    state = Path(row["state"])
    result = {
        state,
        Path(row["lock"]),
        Path(row["kubeconfig"]),
        Path(str(state) + ".backup"),
        state.with_name("." + state.name.removeprefix(".") + ".lock.info"),
    }
    if len(result) != 5:
        raise Refusal("The state, lock, kubeconfig, and backend sidecar paths must be distinct.")
    return result


@dataclass(frozen=True)
class Registry:
    """Bind private paths to the selected checkouts and Operations registry."""

    root: Path
    provider: Path
    environment: Path

    def __post_init__(self) -> None:
        private(self.root, directory=True)
        self._outside(self.root)

    def _outside(self, path: Path) -> None:
        if path.is_relative_to(self.provider) or path.is_relative_to(self.environment):
            raise Refusal("Keep private Operations paths outside both checkouts.")

    def check_path(self, path: Path) -> None:
        """Keep private target files outside the registry and checkouts."""
        private(path.parent, directory=True)
        self._outside(path)
        if path.is_relative_to(self.root):
            raise Refusal("Keep state, lock and kubeconfig outside the registry.")
        if occupied(path):
            private(path)

    def load(self, file: Path, target: str) -> dict[str, Any]:
        """Validate an original or staged registration and every reserved path."""
        private(file.parent, directory=True)
        row = read_receipt(file)
        _validate(row, target)
        for path in paths(row):
            self.check_path(path)
        return row

    def candidate(self, file: Path, target: str) -> dict[str, Any]:
        """Reject invalid or aliased candidates before observing Docker."""
        self.check_path(file)
        row = read_receipt(file)
        if (
            row.keys() != _FIELDS
            or row["target"] != target
            or not all(map(_text, row.values()))
            or not re.fullmatch(
                r"([A-Za-z0-9_-][A-Za-z0-9_.-]*/)*[A-Za-z0-9_-][A-Za-z0-9_.-]*\.json",
                row["declaration"],
            )
        ):
            raise Refusal("Invalid registration candidate.")
        for key in ("state", "lock", "kubeconfig"):
            path = Path(row[key])
            if not path.is_absolute() or row[key].endswith(("/", "/.", "/..")):
                raise Refusal("State, target lock and kubeconfig need dedicated absolute paths.")
            row[key] = str(path.parent.resolve(strict=True) / path.name)
        for path in paths(row):
            self.check_path(path)
        return row

    def publish(self, row: dict[str, Any]) -> Path:
        """Serialize collision detection and durable publication across all owners."""
        target = row["target"]
        file = self.root / f"{target}.json"
        if occupied(self.root / ".plans" / target / "active-destroy.json"):
            raise Refusal(
                "A destroy is pending. Resume its verified retirement or use explicit Operations recovery."
            )
        _validate(row, target)
        for directory in self.root.iterdir():
            if directory.is_symlink():
                raise Refusal("Redirected registry entry.")
            if directory.is_dir() and not directory.name.startswith("."):
                private(directory, directory=True)
                for other in directory.iterdir():
                    if other.suffix == ".json":
                        _compare(
                            row, self.load(other, str(other.relative_to(self.root).with_suffix("")))
                        )
        if not occupied(file):
            file.parent.mkdir(mode=0o700, exist_ok=True)
            sync_directory(self.root)
            write_receipt(file, encoded(row))
        return file


def _compare(row: dict[str, Any], other: dict[str, Any]) -> None:
    if row["target"] == other["target"]:
        other.pop("kubeSystemUid", None)
        if encoded(row) != encoded(other):
            raise Refusal("The target key already has a different registration.")
        return
    if row["daemonId"] == other["daemonId"]:
        if row["clusterName"] == other["clusterName"]:
            raise Refusal("This Docker daemon and cluster name are already reserved.")
        if "qualification" in row and row["qualification"]["httpsPort"] == other.get(
            "qualification", {}
        ).get("httpsPort"):
            raise Refusal("This Docker daemon and qualification HTTPS port are already reserved.")
    if paths(row) & paths(other):
        raise Refusal("Another target already reserves a canonical path.")


def _location(target: str) -> Path:
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*/[a-z0-9]+(-[a-z0-9]+)*", target):
        raise Refusal("Select an explicit owner/target key.")
    return Path(os.environ["KIND_REGISTRATIONS"])


@contextmanager
def locked_target(provider: Path, target: str) -> Iterator[dict[str, Any]]:
    """Yield the original binding only after re-reading it under the selected target lock."""
    root = _location(target)
    file = root / f"{target}.json"
    private(root, directory=True)
    if not occupied(file):
        raise Refusal("No registration exists for this target.")
    private(file.parent, directory=True)
    original = read_receipt(file)
    _validate(original, target)
    environment = Path(original["environment"])
    if environment.resolve(strict=True) != environment or environment == Path("/"):
        raise Refusal("The registered environment checkout path is unavailable or redirected.")
    registry = Registry(root, provider.resolve(strict=True), environment)
    for path in paths(original):
        registry.check_path(path)
    with locked(Path(original["lock"]), "target"):
        if encoded(original) != encoded(registry.load(file, target)):
            raise Refusal("The registration changed while acquiring the target lock.")
        yield original


def register(provider: Path, target: str, environment: Path, candidate: Path) -> Path:
    """Reserve reviewed paths and daemon identity, retaining an existing UID on retry."""
    environment = environment.resolve(strict=True)
    registry = Registry(_location(target), provider.resolve(strict=True), environment)
    row = registry.candidate(candidate, target)
    revision = clean_revision(environment)
    inputs = reviewed(provider, environment, revision, row["declaration"], target)
    cluster = inputs["declaration"]["clusterName"]
    daemon = observe_daemon(row["dockerHost"])
    with locked(registry.root / ".registry.lock", "registration directory"):
        if row != registry.candidate(candidate, target) or revision != clean_revision(environment):
            raise Refusal("The environment or candidate changed while staging its inputs.")
        row.update(
            schemaVersion=1,
            environment=str(environment),
            clusterName=cluster,
            context="kind-" + cluster,
            daemonId=daemon,
        )
        if "qualification" in inputs:
            row["qualification"] = inputs["qualification"]
        return registry.publish(row)
