"""Bounded OpenTofu, kind and Kubernetes calls for the #74 laptop pilot."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any, ClassVar, Protocol

import yaml

from ..perfeng import compat as local_kind  # noqa: TID252  Share the reviewed node checks.
from ..runtime import CommandRunner  # noqa: TID252  Preserve archive command identity.
from ._identity import checked_config, docker_nodes
from ._plan import CLUSTER_LABEL, PACKAGE, PROVIDER, validate_plan
from ._state import (
    DOCKER_ENDPOINT,
    PACKAGE_DIGEST,
    Target,
    check_path,
    digest,
    encoded,
    fingerprint,
    mapping,
    private_directory,
    read_file,
    store,
    uid,
)


class Status(Protocol):
    """Controller selection and bounded rollout commands owned by Argo CD."""

    @property
    def DEPLOYMENTS(self) -> tuple[str, ...]: ...
    @property
    def STATEFULSETS(self) -> tuple[str, ...]: ...

    def rollout_commands(self, kube: list[str]) -> list[list[str]]:
        """Build the reviewed rollout commands."""
        ...


class Argo(Protocol):
    """Use the selected checkout's Argo CD rules until its own migration."""

    @property
    def BOOTSTRAP(self) -> Path: ...
    @property
    def NAMESPACE(self) -> str: ...
    @property
    def argocd_status(self) -> Status: ...

    def validate_configuration(self, root: Path) -> str:
        """Check the selected overlay."""
        ...

    def namespace_command(self, kube: list[str]) -> list[str]:
        """Build the namespace read."""
        ...

    def validate_live_namespace(self, output: str, *, allow_missing: bool = False) -> None:
        """Require the reviewed owner."""
        ...

    def apply_command(self, kube: list[str], source: list[str], *, fresh: bool) -> list[str]:
        """Build the reviewed apply command."""
        ...


class Runtime:
    """Bind the held lock, selected sources and private execution environment."""

    package_digest: ClassVar[str] = PACKAGE_DIGEST

    def __init__(
        self, target: Target, lock: int, *, provider: Path, argo: Argo, runner: CommandRunner
    ) -> None:
        self.provider = provider
        self.argo = argo
        self.runner = runner
        self.target = target
        self.lock = lock
        self.work = target.directory / "opentofu"
        self.tofu_home = target.directory / "provider-home"
        self.cli_config = target.directory / "opentofu.tfrc"

    def run(
        self,
        command: list[str],
        *,
        write: bool = False,
        data: bytes | None = None,
        tofu: bool = False,
        timeout: int = 120,
    ) -> str:
        environment = {
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": str(self.tofu_home if tofu else Path.home()),
            "LANG": "C.UTF-8",
            "DOCKER_HOST": DOCKER_ENDPOINT,
            # Prevent provider/CLI side effects against the operator's kubeconfig.
            "KUBECONFIG": str(self.target.directory / "provider.kubeconfig"),
        }
        if tofu:
            environment.update(
                {
                    "TF_CLI_CONFIG_FILE": str(self.cli_config),
                    "TF_IN_AUTOMATION": "1",
                    "TF_INPUT": "0",
                    "CHECKPOINT_DISABLE": "1",
                }
            )
        return self.runner(
            command,
            input_data=data,
            isolated_environment=environment,
            hold_lock=self.lock if write else None,
            timeout=timeout,
        )

    def docker_info(self) -> dict[str, Any]:
        import platform

        if platform.system() != "Linux" or platform.machine() != "x86_64":
            raise ValueError("The #74 rehearsal requires Linux AMD64")
        endpoint = json.loads(
            self.run(
                [
                    "docker",
                    "context",
                    "inspect",
                    "default",
                    "--format",
                    "{{json .Endpoints.docker.Host}}",
                ]
            )
        )
        if endpoint != DOCKER_ENDPOINT:
            raise ValueError("Expected the laptop's default local Docker daemon")
        info = mapping(self.run(["docker", "info", "--format", "{{json .}}"]))
        if not isinstance(info.get("ID"), str) or not info["ID"]:
            raise ValueError("Expected the laptop's default local Docker daemon")
        return info

    def preflight(self, info: dict[str, Any]) -> None:
        if str(info["CgroupVersion"]) != "2":
            raise ValueError("The #74 rehearsal requires cgroup v2")
        storage = os.statvfs(info["DockerRootDir"])
        instances = Path("/proc/sys/fs/inotify/max_user_instances").read_text().strip()
        watches = Path("/proc/sys/fs/inotify/max_user_watches").read_text().strip()
        available = next(
            line.split()[1]
            for line in Path("/proc/meminfo").read_text().splitlines()
            if line.startswith("MemAvailable:")
        )
        sys.stdout.write(
            f"Laptop Docker: {info['NCPU']} CPUs, {int(available) // 1024} MiB RAM available, "
            f"{storage.f_bavail * storage.f_frsize / 1024**3:.1f} GiB Docker disk free, "
            f"{storage.f_favail} free inodes. Inotify per UID: {instances} instances, {watches} watches.\n"
        )
        self.report_inotify_usage()

    @staticmethod
    def report_inotify_usage() -> None:
        for owner in sorted({0, os.geteuid()}):
            visible = hidden = 0
            for process in Path("/proc").glob("[0-9]*"):
                try:
                    if process.stat().st_uid != owner:
                        continue
                    for fd in (process / "fd").iterdir():
                        with suppress(FileNotFoundError):
                            visible += str(fd.readlink()) == "anon_inode:inotify"
                except PermissionError:
                    hidden += 1
                except (FileNotFoundError, ProcessLookupError):
                    continue
            sys.stdout.write(
                f"UID {owner}: {visible} visible inotify FDs, {hidden} processes inaccessible.\n"
            )

    def nodes(self) -> dict[str, str]:
        output = self.run(
            [
                "docker",
                "ps",
                "--all",
                "--no-trunc",
                "--format",
                '{{.ID}} {{.Names}} {{.Label "' + CLUSTER_LABEL + '"}}',
            ]
        )
        return docker_nodes(output, self.target.name)

    def kube_prefix(self, config: Path | str | None = None) -> list[str]:
        return [
            "kubectl",
            "--kubeconfig",
            str(config or self.target.kubeconfig),
            "--context",
            self.target.context,
            "--request-timeout=30s",
        ]

    def kind_config(self) -> bytes:
        output = self.run(["kind", "get", "kubeconfig", "--name", self.target.name]).encode()
        return checked_config(output, self.target.context)

    def _published(self) -> object:
        check_path(self.target.kubeconfig, directory=False, owner=os.geteuid(), prohibited=0o077)
        return yaml.safe_load(read_file(self.target.kubeconfig, 131072))

    def live_uid(self, *, unpublished: bool = False) -> str:
        fresh = self.kind_config()
        if unpublished:
            config = "/dev/stdin"
        else:
            if self._published() != yaml.safe_load(fresh):
                raise ValueError(
                    "Dedicated kubeconfig has drifted from the registered kind cluster"
                )
            config = str(self.target.kubeconfig)
        return uid(
            self.run(
                [
                    *self.kube_prefix(config),
                    "get",
                    "namespace",
                    "kube-system",
                    "-o",
                    "jsonpath={.metadata.uid}",
                ],
                data=fresh if unpublished else None,
            ).strip()
        )

    def publish_config(self) -> str:
        candidate = self.kind_config()
        cluster_uid = self.live_uid(unpublished=True)
        # Only publish the bytes verified against the same live cluster.
        if self.kind_config() != candidate:
            raise ValueError("kind kubeconfig changed during identity verification")
        if os.path.lexists(self.target.kubeconfig):
            if self._published() != yaml.safe_load(candidate):
                raise ValueError("Refusing to overwrite a different dedicated kubeconfig")
        else:
            store(self.target.kubeconfig, candidate)
        if self.live_uid() != cluster_uid:
            raise ValueError("Cluster UID changed while publishing the dedicated kubeconfig")
        return cluster_uid

    def verify_ready(self, nodes: dict[str, str]) -> dict[str, str]:
        data = mapping(self.run([*self.kube_prefix(), "get", "nodes", "-o", "json"]))
        local_kind.check_nodes(data)
        result = {item["metadata"]["name"]: uid(item["metadata"]["uid"]) for item in data["items"]}
        if result.keys() != nodes.keys() or len(set(result.values())) != 3:
            raise ValueError("Kubernetes nodes differ from the three distinct Docker nodes")
        for item in data["items"]:
            labels = item["metadata"]["labels"]
            expected = {"performance-generator": "generator", "sut": "sut"}.get(labels["workload"])
            if expected is not None and labels.get("perfeng.io/node-type") != expected:
                raise ValueError("Missing reviewed worker placement label")
        self._rollout("kube-system", "coredns")
        storage = mapping(
            self.run(
                [
                    *self.kube_prefix(),
                    "get",
                    "storageclass",
                    "standard",
                    "-o",
                    "json",
                ]
            )
        )
        if storage.get("provisioner") != "rancher.io/local-path":
            raise ValueError("Expected the standard kind local-path storage capability")
        self._rollout("local-path-storage", "local-path-provisioner")
        return result

    def _rollout(self, namespace: str, name: str) -> None:
        self.run(
            [
                *self.kube_prefix(),
                "-n",
                namespace,
                "rollout",
                "status",
                f"deployment/{name}",
                "--timeout=60s",
            ]
        )

    def snapshot(
        self, *, cluster_uid: bool = False, tolerate_unreachable: bool = False
    ) -> dict[str, Any]:
        result: dict[str, Any] = {"state": fingerprint(self.target.state), "nodes": self.nodes()}
        if cluster_uid and result["nodes"]:
            try:
                result["uid"] = self.live_uid(unpublished=tolerate_unreachable)
            except (OSError, ValueError, TypeError, yaml.YAMLError):
                if not tolerate_unreachable:
                    raise
                result["uid"] = "unreachable"
        else:
            result["uid"] = None
        return result

    def exists_in_state(self) -> bool:
        path = self.target.state
        if not os.path.lexists(path):
            return False
        check_path(path, directory=False, owner=os.geteuid(), prohibited=0o077)
        resources = mapping(read_file(path)).get("resources")
        if resources == []:
            return False
        if not isinstance(resources, list) or len(resources) != 1:
            raise ValueError("Canonical state has unexpected resources")
        item = resources[0]
        instances = item.get("instances")
        if (
            item.get("type") != "kind_cluster"
            or item.get("name") != "pilot"
            or item.get("mode") != "managed"
            or item.get("module")
            or item.get("provider") != f'provider["{PROVIDER}"]'
            or not isinstance(instances, list)
            or len(instances) != 1
            or instances[0].get("index_key") is not None
            or instances[0].get("attributes", {}).get("name") != self.target.name
        ):
            raise ValueError("Canonical state does not bind the registered #74 target")
        return True

    def verify_state_kubeconfig(self) -> None:
        """Bind a completed create to the live kind cluster before recording its first UID."""
        state = mapping(read_file(self.target.state))
        attributes = state["resources"][0]["instances"][0]["attributes"]
        live = yaml.safe_load(self.kind_config())
        if (
            yaml.safe_load(attributes["kubeconfig"]) != live
            or attributes["endpoint"] != live["clusters"][0]["cluster"]["server"]
        ):
            raise ValueError("OpenTofu's saved kubeconfig differs from the live kind cluster")

    def tofu(self, *args: str, write: bool = False, timeout: int = 180) -> str:
        return self.run(
            ["tofu", f"-chdir={self.work}", *args], tofu=True, write=write, timeout=timeout
        )

    def initialize(self) -> str:
        private_directory(self.work)
        private_directory(self.tofu_home)
        private_directory(self.tofu_home / ".kube")
        mirror = self.target.directory / "mirror"
        package = mirror / PROVIDER / PACKAGE
        check_path(package, directory=False, owner=os.geteuid(), prohibited=0o222)
        if fingerprint(package) != self.package_digest:
            raise ValueError("Local mirror archive differs from the pinned package")
        configuration = {
            name: read_file(self.provider / "clusters/local-kind/iac-pilot" / name)
            for name in ("main.tf", ".terraform.lock.hcl")
        }
        for name, value in configuration.items():
            store(self.work / name, value)
        # OpenTofu may load any .tf/.tofu input in this directory. Reject extras.
        if any(
            path.name not in configuration
            and path.name.endswith(
                (".tf", ".tf.json", ".tofu", ".tofu.json", ".tfvars", ".tfvars.json")
            )
            for path in self.work.iterdir()
        ):
            raise ValueError("Unexpected OpenTofu configuration in the approved private directory")
        store(
            self.cli_config,
            (
                "provider_installation {\n"
                "  filesystem_mirror {\n"
                f"    path = {json.dumps(str(mirror))}\n"
                f"    include = [{json.dumps(PROVIDER)}]\n"
                "  }\n}\n"
            ).encode(),
        )
        if mapping(self.tofu("version", "-json")).get("terraform_version") != "1.13.10":
            raise ValueError("The rehearsal requires OpenTofu 1.13.10")
        self.tofu(
            "init",
            "-no-color",
            "-input=false",
            "-reconfigure",
            "-lockfile=readonly",
            f"-backend-config=path={self.target.state}",
            write=True,
        )
        return digest(encoded({name: digest(value) for name, value in configuration.items()}))

    @contextmanager
    def staged_plan(self, source: Path | None = None) -> Iterator[Path]:
        import tempfile

        with tempfile.TemporaryDirectory(prefix="plan-", dir=self.target.directory) as directory:
            path = Path(directory) / "saved.tfplan"
            if source is not None:
                check_path(source, directory=False, owner=os.geteuid(), prohibited=0o077)
                store(path, read_file(source))
            yield path

    def inspect(self, plan: Path, action: str) -> list[dict[str, Any]]:
        return validate_plan(
            mapping(self.tofu("show", "-json", str(plan))), action, self.target.name
        )

    def render_argo(self) -> bytes:
        self.argo.validate_configuration(self.provider)
        output = self.run(
            ["kubectl", "kustomize", str(self.provider / self.argo.BOOTSTRAP)], timeout=180
        )
        if not output.strip():
            raise ValueError("Argo CD rendered an empty manifest")
        return output.encode()

    def argo_inventory(self) -> dict[str, str]:
        kube = [*self.kube_prefix(), "-n", self.argo.NAMESPACE]
        namespace = self.run(self.argo.namespace_command(kube))
        self.argo.validate_live_namespace(namespace)
        deployments = self.argo.argocd_status.DEPLOYMENTS
        statefulsets = self.argo.argocd_status.STATEFULSETS
        objects = mapping(
            self.run(
                [
                    *kube,
                    "get",
                    *(f"deployment/{name}" for name in deployments),
                    *(f"statefulset/{name}" for name in statefulsets),
                    "-o",
                    "json",
                ]
            )
        )
        result = {
            item["metadata"][
                "name"
            ]: f"{uid(item['metadata']['uid'])}:{item['metadata']['generation']}"
            for item in objects["items"]
        }
        if result.keys() != set(deployments + statefulsets):
            raise ValueError("Argo CD controller inventory is incomplete")
        result[self.argo.NAMESPACE] = uid(mapping(namespace)["metadata"]["uid"])
        for command in self.argo.argocd_status.rollout_commands(kube):
            self.run(command, timeout=330)
        return result
