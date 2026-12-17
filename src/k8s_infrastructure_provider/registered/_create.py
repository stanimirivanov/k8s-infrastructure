"""Plan once, execute approved bytes at most once and resume only confirmed work."""

import os
import subprocess  # noqa: S404  Preserve native detailed exit status.
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ._files import Refusal, mapping, occupied, private, read_receipt, sync_directory, write_receipt
from ._identity import identify, kubectl, observe, vacant
from ._plan_policy import Record, inventory, require
from ._plans import Plan, Selection, approval, digest, load, select
from ._policy import encoded
from ._registry import locked_target
from ._review import clean_revision
from ._tofu import Native


class RepeatStatus(Refusal):
    """Preserve OpenTofu's distinction between drift and failure."""

    def __init__(self, status: int) -> None:
        self.status = status
        super().__init__(
            f"Repeat plan exited {status} (2 means changes, 1 means error). See repeat.log."
        )


@contextmanager
def _target(provider: Path, target: str, *, resume: bool = False) -> Iterator[Record]:
    with locked_target(provider, target) as row:
        require(
            resume or "kubeSystemUid" not in row,
            "The reserved cluster already has a registered UID. Use verify with its applied plan.",
        )
        require(
            not occupied(
                Path(os.environ["KIND_REGISTRATIONS"]) / ".plans" / target / "active-destroy.json"
            ),
            "A destroy is pending. Resume its verified retirement or use explicit Operations recovery.",
        )
        yield row


@contextmanager
def _runtime(plan: Plan) -> Iterator[Native]:
    try:
        with tempfile.TemporaryDirectory(prefix=".runtime.", dir=plan.folder) as home:
            yield Native(plan, Path(home))
    except BaseException:
        sys.stderr.write(f"Operation stopped. Private evidence is in {plan.folder}\n")
        raise


def create_plan(provider: Path, target: str, environment: Path) -> Path:
    """Save a native plan for review without applying it."""
    with _target(provider, target) as row:
        environment = environment.resolve(strict=True)
        require(
            str(environment) == row["environment"],
            "Use the environment checkout originally selected for this registration.",
        )
        selection = select(provider, row, clean_revision(environment))
        root = selection.root
        require(
            not occupied(root / "active-apply.json"),
            "An apply is pending. Resume verification or use explicit Operations recovery.",
        )
        vacant(selection)
        for directory in (root.parent.parent, root.parent, root):
            directory.mkdir(mode=0o700, exist_ok=True)
            private(directory, directory=True)
        plan = Plan(selection, Path(tempfile.mkdtemp(prefix="plan.", dir=root)))
        with _runtime(plan) as native:
            plan.stage()
            require(
                clean_revision(environment) == selection.revision,
                "The environment changed while staging its inputs.",
            )
            native.initialize(saved=False)
            native.run(
                180,
                "plan",
                "-no-color",
                "-input=false",
                "-refresh=false",
                "-lock-timeout=30s",
                f"-out={plan.file}",
                log="plan.log",
            )
            plan.snapshot()
            native.inspect(saved=False)
            write_receipt(
                plan.folder / "plan.txt", native.run(60, "show", "-no-color", str(plan.file))
            )
            return plan.publish()


def operation(plan: Plan, sha: str) -> Record:
    """Bind the approval to the plan, target and daemon."""
    row = plan.selected.row
    return {
        "schemaVersion": 1,
        "target": row["target"],
        "plan": str(plan.file),
        "planSha256": sha,
        "bindingSha256": digest(plan.folder / "binding.json"),
        "daemonId": row["daemonId"],
        "state": row["state"],
    }


def _audit(plan: Plan, *, publish: bool = False) -> None:
    if plan.selected.audit:
        path = Path(plan.selected.audit)
        if publish and not occupied(path):
            write_receipt(path, encoded(plan.selected.inputs["policy"]))
        require(
            digest(path) == plan.selected.row["qualification"]["auditPolicySha256"],
            "The saved audit policy differs from the reviewed declaration.",
        )


def _execute(native: Native, sha: str, approved: Record) -> None:
    plan = native.plan
    pending = plan.selected.root / "active-apply.json"
    attempted = plan.folder / "apply-attempted.json"
    completed = plan.folder / "applied.json"
    require(
        not any(
            occupied(path) for path in (attempted, completed, pending, plan.folder / "apply.log")
        ),
        "An apply was already attempted. Resume verification or use explicit Operations recovery.",
    )
    native.freshness()
    plan.snapshot()
    plan.selected.daemon()
    plan.checksum(sha)
    vacant(plan.selected)
    _audit(plan, publish=True)
    record = operation(plan, sha) | approved
    write_receipt(pending, encoded(record))
    write_receipt(attempted, encoded(record))
    plan.checksum(sha)
    try:
        native.run(
            300,
            "apply",
            "-no-color",
            "-input=false",
            "-lock-timeout=30s",
            f"-state={native.state}",
            f"-state-out={native.state}",
            f"-backup={native.state}.backup",
            str(plan.file),
            log="apply.log",
        )
    except subprocess.SubprocessError:
        raise Refusal(
            "OpenTofu apply did not confirm success. Use explicit Operations recovery."
        ) from None
    write_receipt(completed, encoded(record | {"stateSha256": digest(native.state)}))


def _confirmed(plan: Plan) -> Record:
    applied = read_receipt(plan.folder / "applied.json")
    attempted = read_receipt(plan.folder / "apply-attempted.json")
    expected = operation(plan, applied["planSha256"]) | approval(
        attempted["approver"], attempted["approvalUtc"]
    )
    require(
        attempted == expected and applied == expected | {"stateSha256": applied["stateSha256"]},
        "The apply evidence differs from the exact saved plan and target.",
    )
    plan.checksum(applied["planSha256"])
    pending = plan.selected.root / "active-apply.json"
    if occupied(pending):
        require(
            read_receipt(pending) == attempted,
            "Another apply is pending for this registered target.",
        )
    else:
        read_receipt(
            plan.folder
            / (
                "identity-observed.json"
                if "qualification" in plan.selected.row
                else "verified.json"
            )
        )
    require(
        digest(Path(applied["state"])) == applied["stateSha256"],
        "The registered state changed after the completed apply.",
    )
    return applied


def database_precondition(selection: Selection) -> None:
    """Match the current database selection to an approved apply and live UID."""
    uid = selection.row.get("kubeSystemUid")
    require(uid, "Database bootstrap requires a registered live kube-system UID.")
    for attempt in selection.root.glob("plan.*"):
        observation = attempt / "identity-observed.json"
        if not occupied(observation):
            continue
        private(attempt, directory=True)
        observed = read_receipt(observation)
        if observed["kubeSystemUid"] == uid:
            plan = load(selection.provider, selection.row, str(attempt / "saved.tfplan"), None)
            require(
                plan.selected.inputs == selection.inputs
                and plan.selected.files() == selection.files(),
                "The reviewed database selection differs from the approved completed apply.",
            )
            require(
                observed == _confirmed(plan) | {"kubeSystemUid": uid},
                "The completed database apply evidence differs from the registered state or approved plan.",
            )
            return
    raise Refusal(
        "Database bootstrap requires the approved completed apply for the registered UID."
    )


def _clear(plan: Plan) -> None:
    (plan.selected.root / "active-apply.json").unlink(missing_ok=True)
    sync_directory(plan.selected.root)


def _verify(native: Native, expected: Record, applied: Record, uid: str) -> str:
    plan = native.plan
    log = plan.folder / "verify.log"
    if not occupied(log):
        log.touch(mode=0o600, exist_ok=False)
    private(log)
    try:
        ready = kubectl(
            plan.selected.row,
            native.home,
            "--request-timeout=90s",
            "wait",
            "--for=condition=Ready",
            "--timeout=90s",
            *("node/" + name for name in expected),
            timeout=100,
        )
    except subprocess.SubprocessError:
        raise Refusal("The required baseline nodes did not become Ready.") from None
    with log.open("ab") as stream:
        stream.write(ready)
    plan.snapshot()
    try:
        native.run(
            180,
            "plan",
            "-no-color",
            "-input=false",
            "-lock-timeout=30s",
            f"-state={native.state}",
            "-detailed-exitcode",
            log="repeat.log",
        )
    except subprocess.CalledProcessError as error:
        raise RepeatStatus(error.returncode) from None
    require(
        digest(native.state) == applied["stateSha256"],
        "The registered state changed after the completed apply.",
    )
    observe(native, uid)
    nodes = inventory(
        mapping(
            kubectl(
                plan.selected.row,
                native.home,
                "--request-timeout=10s",
                "get",
                "nodes",
                "-o",
                "json",
            )
        )["items"],
        expected,
    )
    write_receipt(plan.folder / "nodes.json", encoded(nodes))
    write_receipt(
        plan.folder / "verified.json",
        encoded(applied | {"kubeSystemUid": uid, "repeatPlanExit": 0}),
    )
    _clear(plan)
    message = "Repeat plan reports zero changes.\n"
    with log.open("ab") as stream:
        stream.write(message.encode())
    return message


def saved_operation(
    provider: Path, target: str, file: str, authorization: tuple[str, str, str] | None = None
) -> str:
    """Verify a confirmed plan, optionally first executing an explicit approval."""
    with _target(provider, target, resume=authorization is None) as row:
        plan = load(provider, row, file, authorization[0] if authorization else None)
        with _runtime(plan) as native:
            native.initialize(saved=True)
            expected = native.inspect(saved=True)
            if authorization:
                sha, name, time = authorization
                _execute(native, sha, approval(name, time))
            applied = _confirmed(plan)
            uid = identify(native, applied)
            if "qualification" in row:
                _audit(plan)
                _clear(plan)
                if authorization:
                    return f"Registered live identity in {plan.folder}/identity-observed.json. Run the reviewed bootstrap before verify.\n"
            return _verify(native, expected, applied, uid)
