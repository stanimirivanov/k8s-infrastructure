"""Reconcile registered controllers under the launcher's existing qualification lock."""

import fcntl
import hashlib
import os
import subprocess  # noqa: S404  Classify bounded native failures without exposing output.
from pathlib import Path
from tempfile import TemporaryFile

from ..argo_cd import Controllers  # noqa: TID252  Use the selected controller inventory.
from ..assets import DownloadError, fetch_assets  # noqa: TID252  Verify the pinned installer.
from ..runtime import checked_output  # noqa: TID252  Bound local Kustomize.
from ._files import Refusal, private, read_receipt, write_receipt
from ._identity import kubectl, managed
from ._plan_policy import require
from ._plans import Selection, digest
from ._policy import encoded
from ._review import clean_revision

_OVERLAY = "clusters/local-kind/kind-baseline/addons/argocd"
_INSTALL = "https://raw.githubusercontent.com/argoproj/argo-cd/e258ee23c3e52266d407572f4bcdfe7d9ed36cb5/manifests/install.yaml"
_SHA = "9a87f2b3e14c278f12501eb0ef5c3955b27cf05370ca425381c6a908cf85a5c5"
_MANAGER = "--field-manager=k8s-infrastructure"
_OWNER = r'jsonpath={.metadata.name}{" "}{.metadata.labels.app\.kubernetes\.io/name}{" "}{.metadata.labels.app\.kubernetes\.io/managed-by}{" "}{.metadata.labels.app\.kubernetes\.io/part-of}'
_NATIVE = (subprocess.SubprocessError, OSError, ValueError)


def _render(selected: Selection, folder: Path, home: Path) -> bytes:
    overlay = folder / "overlay"
    overlay.mkdir(mode=0o700)
    config = selected.source(f"{_OVERLAY}/kustomization.yaml")
    # Pin the complete Kustomization so no additional remote resources,
    # generators or patches can bypass the verified local installer.
    require(
        hashlib.sha256(config).hexdigest()
        == "eac99b5aa70f95b7f3084f8904bfa7c24cf05f2b5f58c16ddc11bfae302f8071"
        and config.count(_INSTALL.encode()) == 1,
        "Unreviewed Argo CD installer selection.",
    )
    for name in ("namespace.yaml", "redis-pull-policy.yaml"):
        write_receipt(overlay / name, selected.source(f"{_OVERLAY}/{name}"))
    write_receipt(
        overlay / "kustomization.yaml", config.replace(_INSTALL.encode(), b"install.yaml")
    )
    try:
        (installer,) = fetch_assets([(_INSTALL, _SHA)], limit=2_000_000)
    except DownloadError as error:
        raise Refusal(f"Argo CD installer verification failed: {error.failure.name}.") from None
    write_receipt(overlay / "install.yaml", installer)
    try:
        data = checked_output(
            ["kubectl", "kustomize", str(overlay)],
            home,
            env={"PATH": os.environ["PATH"], "HOME": str(home)},
            timeout=120,
            limit=16777216,
        )
    except _NATIVE:
        raise Refusal("The Argo CD render failed.") from None
    require(data.strip(), "The Argo CD render is empty.")
    write_receipt(folder / "argocd.yaml", data)
    write_receipt(folder / "SHA256SUMS", _checksum(data))
    return data


def _checksum(data: bytes) -> bytes:
    return f"{hashlib.sha256(data).hexdigest()}  argocd.yaml\n".encode()


def _verify(folder: Path, data: bytes) -> None:
    require(
        digest(folder / "argocd.yaml") == hashlib.sha256(data).hexdigest()
        and digest(folder / "SHA256SUMS") == hashlib.sha256(_checksum(data)).hexdigest(),
        "The rendered Argo CD manifest differs from its recorded SHA-256.",
    )


def _identity(selected: Selection, home: Path) -> None:
    selected.daemon()
    uid = selected.row.get("kubeSystemUid")
    if not uid:
        raise Refusal("This operation requires a registered live kube-system UID.")
    managed(selected.row, home, uid)


def _manifest(selected: Selection, home: Path, data: bytes, action: str) -> bytes:
    _verify(home.parent, data)
    try:
        with TemporaryFile(dir=home) as stream:
            stream.write(data)
            stream.seek(0)
            if action == "get":
                return kubectl(
                    selected.row,
                    home,
                    "--request-timeout=10s",
                    "get",
                    "-f",
                    "-",
                    "--ignore-not-found",
                    "--no-headers",
                    "-o",
                    r"custom-columns=OWNER:.metadata.labels.infra\.k8s-infrastructure\.io/owner",
                    timeout=90,
                    stdin=stream,
                )
            return kubectl(
                selected.row,
                home,
                "--request-timeout=30s",
                action,
                "--server-side",
                _MANAGER,
                "-f",
                "-",
                timeout=120,
                stdin=stream,
            )
    except _NATIVE:
        raise Refusal(
            {
                "get": "Could not verify existing Argo CD object ownership.",
                "apply": "The Argo CD server-side apply failed.",
                "diff": "The Argo CD server-side diff found changes or failed.",
            }[action]
        ) from None


def _apply(selected: Selection, home: Path, data: bytes) -> None:
    namespace = kubectl(
        selected.row,
        home,
        "--request-timeout=10s",
        "get",
        "namespace",
        "argocd",
        "--ignore-not-found",
        "-o",
        _OWNER,
    )
    require(
        namespace.rstrip(b"\n") in (b"", b"argocd argocd k8s-infrastructure kubernetes-substrate"),
        "The argocd namespace lacks the infrastructure ownership labels.",
    )
    owners = _manifest(selected, home, data, "get")
    require(
        all(line == b"registered-kind-argocd" for line in owners.splitlines()),
        "An existing Argo CD object lacks the registered baseline ownership label.",
    )
    _identity(selected, home)
    _manifest(selected, home, data, "apply")
    write_receipt(home.parent / "apply.log", b"Argo CD server-side apply succeeded.\n")


def _rollout(selected: Selection, home: Path) -> int:
    targets = [f"{kind}/{name}" for kind, name in Controllers.targets()]
    log = home.parent / "rollout.log"
    try:
        kubectl(
            selected.row,
            home,
            "--request-timeout=240s",
            "-n",
            "argocd",
            "rollout",
            "status",
            "--timeout=240s",
            *targets,
            timeout=250,
        )
    except _NATIVE:
        write_receipt(log, b"Controller rollout failed or exceeded its deadline.\n")
        raise Refusal("An expected Argo CD rollout failed. See rollout.log.") from None
    write_receipt(log, b"Argo CD controller rollouts passed.\n")
    return len(targets)


def reconcile(selected: Selection, folder: Path, home: Path) -> Path:
    """Finish the locked attempt only after the caller has qualified its substrate."""
    row = selected.row
    require(
        os.path.samestat(os.fstat(9), private(Path(row["lock"]))), "Missing registered target lock."
    )
    fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
    private(folder, directory=True)
    private(home, directory=True)
    require(
        folder.parent == selected.root
        and folder.name.startswith("bootstrap.")
        and home.parent == folder,
        "Invalid private bootstrap attempt.",
    )
    require(
        read_receipt(selected.registration) == row,
        "The registration changed while qualifying the substrate.",
    )
    require(
        clean_revision(Path(row["environment"])) == selected.revision,
        "The environment changed while staging its inputs.",
    )
    _identity(selected, home)
    data = _render(selected, folder, home)
    _apply(selected, home, data)
    count = _rollout(selected, home)
    require(
        not _manifest(selected, home, data, "diff"), "The Argo CD server-side diff is not empty."
    )
    (folder / "diff.log").touch(mode=0o600, exist_ok=False)
    _identity(selected, home)
    _verify(folder, data)
    receipt = folder / "bootstrapped.json"
    write_receipt(
        receipt,
        encoded(
            {
                "schemaVersion": 1,
                "target": row["target"],
                "profile": selected.profile,
                "environmentRevision": selected.revision,
                "providerRevision": selected.inputs["revision"],
                "daemonId": row["daemonId"],
                "kubeSystemUid": row["kubeSystemUid"],
                "manifestSha256": hashlib.sha256(data).hexdigest(),
                "controllerRollouts": count,
                "emptyServerSideDiff": True,
            }
        ),
    )
    return receipt
