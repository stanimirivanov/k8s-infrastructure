"""Stage the reviewed hosted CI fixtures in private scratch space."""

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from typing import BinaryIO

from .native import run_tool, write_diagnostics


@dataclass(frozen=True)
class _Artifact:
    filename: str
    url: str
    sha256: str
    timeout: int
    max_bytes: int
    mode: int


_ROOT = Path(__file__).resolve().parents[1]
_PROVIDER = "registry.terraform.io/elioseverojunior/kind"
_PROVIDER_ARCHIVE = _Artifact(
    "terraform-provider-kind_0.0.4_linux_amd64.zip",
    "https://github.com/elioseverojunior/terraform-provider-kind/releases/download/v0.0.4/"
    "terraform-provider-kind_0.0.4_linux_amd64.zip",
    "7c9d7a8817d0a3293e4a358d9ab88f16c69ef13c6479130e5a790c0b2d1a4e46",
    120,
    17_000_000,
    0o444,
)
_ARTIFACTS = {
    "kind": _Artifact(
        "kind",
        "https://github.com/kubernetes-sigs/kind/releases/download/v0.31.0/kind-linux-amd64",
        "eb244cbafcc157dff60cf68693c14c9a75c4e6e6fedaf9cd71c58117cb93e3fa",
        60,
        12_000_000,
        0o500,
    ),
    "kubectl": _Artifact(
        "kubectl",
        "https://dl.k8s.io/release/v1.35.0/bin/linux/amd64/kubectl",
        "a2e984a18a0c063279d692533031c1eff93a262afcc0afdc517375432d060989",
        120,
        60_000_000,
        0o500,
    ),
    "baseline-argocd": _Artifact(
        "install.yaml",
        "https://raw.githubusercontent.com/argoproj/argo-cd/"
        "e258ee23c3e52266d407572f4bcdfe7d9ed36cb5/manifests/install.yaml",
        "9a87f2b3e14c278f12501eb0ef5c3955b27cf05370ca425381c6a908cf85a5c5",
        120,
        2_000_000,
        0o600,
    ),
}
ARTIFACT_FIXTURES = tuple(_ARTIFACTS)
_JUST_ARCHIVE = "just-1.59.0-x86_64-unknown-linux-musl.tar.gz"
_JUST_URL = f"https://github.com/casey/just/releases/download/1.59.0/{_JUST_ARCHIVE}"
_JUST_CHECKSUM = _ROOT / "clusters/local-kind/iac-pilot/just-linux-amd64.sha256"
_JUST_MAX_BYTES = 3_000_000


def _fetch(url: str, output: Path, timeout: int, max_bytes: int) -> None:
    _run_native(
        [
            "curl",
            "--fail",
            "--silent",
            "--show-error",
            "--location",
            "--proto",
            "=https",
            "--max-time",
            str(timeout),
            "--max-filesize",
            str(max_bytes),
            url,
            "--output",
            str(output),
        ],
        timeout=timeout + 5,
    )


def _download(artifact: _Artifact, path: Path, timeout: int | None = None) -> None:
    _fetch(artifact.url, path, timeout or artifact.timeout, artifact.max_bytes)
    with path.open("rb") as downloaded:
        digest = hashlib.file_digest(downloaded, "sha256").hexdigest()
    if digest != artifact.sha256:
        raise ValueError(
            f"{artifact.filename}: SHA-256 mismatch (expected {artifact.sha256}, got {digest})"
        )
    path.chmod(artifact.mode)


def _publish_pair(first: Path, first_output: Path, second: Path, second_output: Path) -> None:
    os.link(first, first_output)
    try:
        os.link(second, second_output)
    except OSError:
        first_output.unlink()
        raise


def _stage_provider(destination: Path) -> None:
    mirror = destination / "mirror"
    if os.path.lexists(mirror):
        raise FileExistsError(f"mirror already exists: {mirror}")
    if os.path.lexists(destination / "opentofu.tfrc"):
        raise FileExistsError(f"mirror configuration already exists in {destination}")
    provider = mirror / _PROVIDER
    with TemporaryDirectory(dir=destination) as temporary:
        archive = Path(temporary) / _PROVIDER_ARCHIVE.filename
        _download(_PROVIDER_ARCHIVE, archive)
        config = Path(temporary) / "opentofu.tfrc"
        # OpenTofu CLI configuration parses paths as literal strings.
        config.write_text(
            "provider_installation {\n"
            "  filesystem_mirror {\n"
            f"    path    = {json.dumps(str(mirror), ensure_ascii=False)}\n"
            f'    include = ["{_PROVIDER}"]\n'
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        mirror.mkdir(mode=0o700)
        try:
            provider.mkdir(mode=0o700, parents=True)
            config.chmod(0o600)
            _publish_pair(archive, provider / archive.name, config, destination / config.name)
        except OSError:
            shutil.rmtree(mirror)
            raise


def _stage_just(destination: Path) -> None:
    ledger = _JUST_CHECKSUM.read_bytes()
    if not re.fullmatch(rf"[0-9a-f]{{64}}  {re.escape(_JUST_ARCHIVE)}\n".encode(), ledger):
        raise ValueError(f"checksum must name {_JUST_ARCHIVE}")
    with TemporaryDirectory(dir=destination) as temporary:
        stage = Path(temporary)
        archive = stage / _JUST_ARCHIVE
        just = stage / "just"
        _fetch(_JUST_URL, archive, 60, _JUST_MAX_BYTES)
        with TemporaryFile(dir=stage) as checksum:
            checksum.write(ledger)
            checksum.seek(0)
            _run_native(
                ["sha256sum", "--check", "--strict", "-"],
                cwd=stage,
                stdin=checksum,
                timeout=30,
            )
        _run_native(["tar", "-xzf", str(archive), "just"], cwd=stage, timeout=30)
        _run_native([str(just), "--version"], cwd=stage, timeout=10)
        archive.chmod(0o600)
        _publish_pair(archive, destination / archive.name, just, destination / just.name)


def _stage_artifact(fixture: str, destination: Path, timeout: int | None = None) -> None:
    artifact = _ARTIFACTS[fixture]
    with TemporaryDirectory(dir=destination) as temporary:
        path = Path(temporary) / artifact.filename
        _download(artifact, path, timeout)
        os.link(path, destination / artifact.filename)


def _check_kind_tofu(scratch: Path) -> None:
    _stage_provider(scratch)
    env = os.environ | {
        "DOCKER_HOST": f"unix://{scratch}/no-docker.sock",
        "KUBECONFIG": str(scratch / "no-kubeconfig"),
        "CHECKPOINT_DISABLE": "1",
        "TF_CLI_CONFIG_FILE": str(scratch / "opentofu.tfrc"),
    }
    for module, data_dir, target in (
        ("iac-pilot", "module-data", "iac-pilot-check"),
        ("kind-baseline", "baseline-module-data", "kind-baseline-check"),
        (
            "kind-recovery-qualification",
            "qualification-module-data",
            "kind-recovery-qualification-check",
        ),
        ("kind-perfeng-checkout", "perfeng-checkout-module-data", "kind-perfeng-checkout-check"),
    ):
        env["TF_DATA_DIR"] = str(scratch / data_dir)
        _run_native(
            [
                "tofu",
                f"-chdir=clusters/local-kind/{module}",
                "init",
                "-backend=false",
                "-lockfile=readonly",
                "-input=false",
            ],
            env,
            timeout=120,
        )
        _run_native(["make", target], env, timeout=300)


def _check_baseline_argo(scratch: Path) -> None:
    _stage_artifact("kubectl", scratch)
    _stage_artifact("baseline-argocd", scratch)
    env = os.environ | {
        "KIND_BASELINE_KUBECTL": str(scratch / "kubectl"),
        "KIND_BASELINE_ARGO_INSTALL": str(scratch / "install.yaml"),
    }
    _run_native(["make", "kind-baseline-argo-check"], env, timeout=300)


def _run_native(
    command: list[str],
    env: dict[str, str] | None = None,
    *,
    timeout: int,
    cwd: Path = _ROOT,
    stdin: BinaryIO | None = None,
) -> None:
    limit = 512 * 1024

    def forward(stdout: bytes, stderr: bytes) -> None:
        write_diagnostics(stdout, sys.stdout, limit=limit)
        write_diagnostics(stderr, sys.stderr, limit=limit)

    try:
        result = run_tool(
            command,
            cwd,
            env=env,
            stdin=stdin,
            timeout=timeout,
            stdout_limit=limit,
            stderr_limit=limit,
            cancel_on_sigterm=True,
            on_cancel=forward,
        )
    except FileNotFoundError as error:
        if error.filename != command[0]:
            raise
        print(f"incomplete: {command[0]}: {error.strerror}", file=sys.stderr)
        raise subprocess.CalledProcessError(127, command) from error
    except subprocess.TimeoutExpired as error:
        forward(error.stdout or b"", error.stderr or b"")
        raise
    forward(result.stdout, result.stderr)
    result.check_returncode()


HOSTED_CHECKS = {"kind-tofu": _check_kind_tofu, "baseline-argocd": _check_baseline_argo}


def run_hosted_check(check: str, scratch_parent: Path) -> int:
    """Stage inputs in private scratch and run the native gate."""
    try:
        with TemporaryDirectory(prefix=f"{check}.", dir=scratch_parent) as temporary:
            HOSTED_CHECKS[check](Path(temporary).resolve(strict=True))
    except subprocess.CalledProcessError as error:
        return _shell_status(error)
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"{check}: {error}", file=sys.stderr)
        return 1
    return 0


def _shell_status(error: subprocess.CalledProcessError) -> int:
    return error.returncode if error.returncode > 0 else 128 - error.returncode


def run_hosted_stage(fixture: str, destination: Path, timeout: int | None) -> int:
    """Stage a reviewed fixture and preserve a failing native status."""
    previous_umask = os.umask(0o077)
    try:
        destination = destination.resolve(strict=True)
        metadata = destination.stat()
        if (
            not stat.S_ISDIR(metadata.st_mode)
            or metadata.st_uid != os.getuid()
            or metadata.st_mode & 0o077
        ):
            raise ValueError("destination must be a private directory owned by the current user")
        if fixture == "kind-provider":
            _stage_provider(destination)
        elif fixture == "just":
            _stage_just(destination)
        else:
            _stage_artifact(fixture, destination, timeout)
    except subprocess.CalledProcessError as error:
        return _shell_status(error)
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"{fixture}: {error}", file=sys.stderr)
        return 1
    finally:
        os.umask(previous_umask)
    return 0


def staged_releases() -> dict[str, tuple[str, str]]:
    """Expose the actual release URLs and filenames for offline comparison."""
    return {
        "kind": (_ARTIFACTS["kind"].url, "kind-linux-amd64"),
        "kubectl": (_ARTIFACTS["kubectl"].url, "kubectl"),
        "just": (_JUST_URL, _JUST_ARCHIVE),
        "kind provider": (_PROVIDER_ARCHIVE.url, _PROVIDER_ARCHIVE.filename),
    }
