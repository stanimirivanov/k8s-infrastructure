"""Destroy a disposable registered target once and retire only confirmed empty state."""

import subprocess  # noqa: S404  Record only the native exit status.
from pathlib import Path

from ._encryption import encryption
from ._files import Refusal, locked, occupied, read_receipt, sync_directory, write_receipt
from ._identity import absent, observe
from ._plan_policy import Record, require
from ._plans import Plan, Selection, approval, digest, load, new_attempt, operation, planning
from ._policy import encoded
from ._registry import locked_target
from ._review import clean_revision
from ._tofu import Native, runtime


def _disposable(selection: Selection) -> None:
    require(
        selection.inputs["declaration"].get("disposable") is True,
        "Only a reviewed disposable target can be destroyed.",
    )
    require(
        selection.row.get("kubeSystemUid"), "Destroy requires a registered live kube-system UID."
    )


def _unchanged(native: Native, prior: str) -> None:
    require(digest(native.state) == prior, "The registered state changed after destroy planning.")


def plan_destroy(provider: Path, target: str, environment: Path) -> Path:
    """Save an encrypted deletion proposal without executing it or exposing state."""
    with locked_target(provider, target) as row:
        selection = planning(provider, row, environment)
        _disposable(selection)
        require(
            not occupied(selection.root / "active-destroy.json"),
            "A destroy is pending. Resume its verified retirement or use explicit Operations recovery.",
        )
        plan = new_attempt(selection, "destroy")
        with runtime(plan) as native:
            observe(native, row["kubeSystemUid"])
            prior = digest(native.state)
            encryption(selection, create=True)
            plan.stage(prior)
            native.initialize(saved=False)
            native.save()
            plan.snapshot()
            native.inspect(saved=False)
            native.freshness()
            observe(native, row["kubeSystemUid"])
            _unchanged(native, prior)
            require(
                clean_revision(Path(row["environment"])) == selection.revision,
                "The environment changed while staging its inputs.",
            )
            summary = f"OpenTofu destroy plan for {target} ({row['clusterName']})\n\n  - kind_cluster.baseline\n\nPlan: 0 to add, 0 to change, 1 to destroy.\n"
            write_receipt(plan.folder / "plan.txt", summary.encode())
            return plan.publish()


def _apply(native: Native) -> None:
    log = native.plan.folder / "destroy.log"
    try:
        native.apply()
    except subprocess.SubprocessError as error:
        status = (
            error.returncode if isinstance(error, subprocess.CalledProcessError) else "unconfirmed"
        )
        write_receipt(log, f"OpenTofu destroy exited {status}.\n".encode())
        raise Refusal(
            "OpenTofu did not confirm destroy success. Use explicit Operations recovery."
        ) from None
    write_receipt(log, b"OpenTofu destroy exited 0.\n")


def _execute(native: Native, record: Record) -> None:
    plan = native.plan
    selection = plan.selected
    pending = selection.root / "active-destroy.json"
    applied = plan.folder / "destroy-applied.json"
    require(
        not any(
            occupied(path)
            for path in (
                pending,
                applied,
                plan.folder / "destroy-verified.json",
                plan.folder / "destroy.log",
            )
        ),
        "A destroy is already pending. Use explicit Operations recovery.",
    )
    require(
        clean_revision(Path(selection.row["environment"])) == selection.revision,
        "The reviewed environment changed. Save and separately approve a new destroy plan.",
    )
    _unchanged(native, record["priorStateSha256"])
    native.freshness()
    observe(native, record["kubeSystemUid"])
    plan.snapshot()
    _unchanged(native, record["priorStateSha256"])
    require(
        digest(native.file) == record["planSha256"],
        "The destroy plan snapshot differs from the exact approved file.",
    )
    write_receipt(pending, encoded(record))
    write_receipt(plan.folder / "destroy-attempted.json", encoded(record))
    _apply(native)
    write_receipt(applied, encoded(record | {"postDestroyStateSha256": digest(native.state)}))


def _confirmed(plan: Plan, record: Record) -> Record:
    require(
        read_receipt(plan.folder / "destroy-attempted.json") == record,
        "The destroy attempt differs from this exact plan and approval.",
    )
    completed = plan.folder / "destroy-applied.json"
    require(occupied(completed), "There is no confirmed destroy. Use explicit Operations recovery.")
    applied = read_receipt(completed)
    require(
        applied == record | {"postDestroyStateSha256": applied["postDestroyStateSha256"]},
        "The confirmed destroy evidence differs from this exact plan and approval.",
    )
    pending = plan.selected.root / "active-destroy.json"
    if occupied(pending):
        require(
            read_receipt(pending) == record, "Another destroy is pending for the registered target."
        )
    else:
        require(occupied(plan.folder / "destroy-verified.json"), "Missing destroy verification.")
    return applied


def _retire(plan: Plan, applied: Record) -> Path:
    selection = plan.selected
    state = Path(applied["state"])
    current = read_receipt(state)
    require(
        digest(state) == applied["postDestroyStateSha256"]
        and current.get("resources") == []
        and current.get("outputs") == {},
        "The post-destroy state differs from the confirmed empty state.",
    )
    selection.daemon()
    absent(
        selection.row,
        selection.profile,
        "The registered kind nodes remain. The registration was retained.",
    )
    verified = plan.folder / "destroy-verified.json"
    proof = applied | {"dockerNodesAbsent": True, "emptyState": True}
    if occupied(verified):
        require(
            read_receipt(verified) == proof,
            "The prior destroy verification differs from the current evidence.",
        )
    else:
        write_receipt(verified, encoded(proof))
    registration = selection.registration
    retired = plan.folder / "retired-registration.json"
    with locked(registration.parent.parent / ".registry.lock", "registration directory"):
        require(
            read_receipt(registration) == selection.row,
            "The registration changed before retirement.",
        )
        require(not occupied(retired), "A retired registration already exists in this attempt.")
        try:
            registration.rename(retired)
        except OSError:
            raise Refusal(
                "Could not archive the verified registration. Retry the same approved destroy."
            ) from None
        sync_directory(plan.folder)
        sync_directory(registration.parent)
        (selection.root / "active-destroy.json").unlink(missing_ok=True)
        sync_directory(selection.root)
    return retired


def destroy(provider: Path, target: str, file: str, authorization: tuple[str, str, str]) -> Path:
    """Apply the exact approved ciphertext or finish its confirmed retirement."""
    sha, name, time = authorization
    approved = approval(name, time)
    with locked_target(provider, target) as row:
        plan = load(provider, row, file, sha, "destroy")
        _disposable(plan.selected)
        require(
            not occupied(plan.selected.root / "active-apply.json"),
            "An apply is pending. Resume verification or use explicit Operations recovery.",
        )
        require(
            not occupied(plan.folder / "retired-registration.json"),
            "A retired registration already exists in this attempt.",
        )
        prior = read_receipt(plan.folder / "binding.json")["priorStateSha256"]
        record = (
            operation(plan, sha)
            | approved
            | {
                "intent": "destroy",
                "kubeSystemUid": row["kubeSystemUid"],
                "priorStateSha256": prior,
            }
        )
        with runtime(plan, sealed=True) as native:
            write_receipt(native.file, plan.file.read_bytes())
            require(
                digest(native.file) == sha,
                "The destroy plan snapshot differs from the exact approved file.",
            )
            native.initialize(saved=True)
            native.inspect(saved=True)
            if not occupied(plan.folder / "destroy-attempted.json"):
                _execute(native, record)
            return _retire(plan, _confirmed(plan, record))
