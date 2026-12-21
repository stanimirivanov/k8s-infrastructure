"""Offline kind v0.31.0 / Kubernetes v1.35.0 experiment. Never run kind or kubeadm."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

from scripts.providers.local_kind.capacity.policy import (
    AllocatableMismatch,
    kubelet_configuration,
    quantity,
    verify_allocatable,
)
from scripts.providers.local_kind.profile import (
    NETWORK_PROFILES,
    PROFILES,
    Target,
    configuration,
    load_profile,
)

FIXTURES = Path(__file__).parent / "fixtures/kubeadm"
RAW = {"cpu": "4", "memory": "16Gi"}
DISK = {
    "nodefs.available": "0%",
    "nodefs.inodesFree": "0%",
    "imagefs.available": "0%",
}
BASE = {
    "apiVersion": "kubelet.config.k8s.io/v1beta1",
    "kind": "KubeletConfiguration",
    "cgroupDriver": "systemd",
    "cgroupRoot": "/kubelet",
    "imageGCHighThresholdPercent": 100,
    "evictionHard": DISK,
}


def merge(path: Path) -> dict:
    """Exercise JSON merge locally against the relevant kind template fields."""
    with tempfile.TemporaryDirectory() as home:
        patch = Path(home) / "kubeletconfiguration+merge.yaml"
        patch.write_bytes(path.read_bytes())
        result = subprocess.run(
            [
                "kubectl",
                "patch",
                "--local",
                "--type=merge",
                "-f",
                "-",
                "--patch-file",
                str(patch),
                "-o",
                "json",
            ],
            cwd=home,
            env={"HOME": home, "KUBECONFIG": "/dev/null", "PATH": os.environ["PATH"]},
            input=json.dumps(BASE),
            text=True,
            capture_output=True,
            timeout=10,
            check=True,
        )
    return json.loads(result.stdout)


class ReservationExperiment(unittest.TestCase):
    def test_equal_and_asymmetric_patches_match_observed_capacity_policy(self):
        for profile in ("isolated-argo-local", "isolated-local"):
            selected = load_profile(name=profile)
            self.assertEqual(selected["kindVersion"], "v0.31.0")
            self.assertEqual(
                selected["nodeImage"],
                "kindest/node:v1.35.0@sha256:452d707d4862f52530247495d180205e029056831160e22870e37e3f6c1ac31f",
            )
            nodes = yaml.safe_load((FIXTURES / "nodes.yaml").read_text())["nodes"]
            self.assertEqual([node["role"] for node in nodes], ["control-plane", "worker"])
            for node, phase in zip(nodes, ("InitConfiguration", "JoinConfiguration"), strict=True):
                role = node["role"]
                with self.subTest(profile=profile, role=role):
                    (patch,) = node["kubeadmConfigPatches"]
                    directory = f"/kind/reservations/{role}"
                    self.assertEqual(
                        yaml.safe_load(patch),
                        {
                            "kind": phase,
                            "apiVersion": "kubeadm.k8s.io/v1beta3",
                            "patches": {"directory": directory},
                        },
                    )
                    (mount,) = node["extraMounts"]
                    self.assertEqual(
                        mount,
                        {"hostPath": f"./{role}", "containerPath": directory, "readOnly": True},
                    )
                    budget = selected["nodes"][role]
                    actual = merge(
                        FIXTURES / profile / mount["hostPath"] / "kubeletconfiguration-merge.yaml"
                    )
                    self.assertEqual(actual, kubelet_configuration(BASE, RAW, budget))
                    self.assertEqual(actual["kubeReserved"], {"cpu": "250m", "memory": "536870912"})
                    self.assertEqual(actual["evictionHard"], DISK | {"memory.available": "100Mi"})
                    self.assertEqual(actual["enforceNodeAllocatable"], ["pods"])
                    status = modeled_status(actual, RAW)
                    expected = (
                        ("750m", "1436Mi")
                        if (profile, role) == ("isolated-local", "control-plane")
                        else ("1750m", "3484Mi")
                    )
                    self.assertEqual(
                        status["allocatable"],
                        {"cpu": expected[0], "memory": expected[1], "pods": "110"},
                    )
                    verify_allocatable(status, budget)

    def test_shared_worker_patch_overstates_the_smaller_control_plane(self):
        budget = load_profile(name="isolated-local")["nodes"]["control-plane"]
        worker = merge(FIXTURES / "isolated-local/worker/kubeletconfiguration-merge.yaml")
        with self.assertRaises(AllocatableMismatch):
            verify_allocatable(modeled_status(worker, RAW), budget)

    def test_a_stale_preinit_sample_fails_the_existing_handoff_gate(self):
        budget = load_profile(name="isolated-local")["nodes"]["worker"]
        patch = merge(FIXTURES / "isolated-local/worker/kubeletconfiguration-merge.yaml")
        for changed in ({"cpu": "5"}, {"memory": "16383Mi"}):
            with self.subTest(changed=changed):
                later = RAW | changed
                with self.assertRaises(AllocatableMismatch):
                    verify_allocatable(modeled_status(patch, later), budget)
                reconciled = kubelet_configuration(BASE, later, budget)
                verify_allocatable(modeled_status(reconciled, later), budget)

    def test_experiment_is_absent_from_fresh_profiles_and_preserves_foundation(self):
        with tempfile.TemporaryDirectory() as root:
            cases = [(name, 18443 if name in NETWORK_PROFILES else None) for name in PROFILES]
            cases.append(("minimal-demo", 18443))
            for profile, port in cases:
                with self.subTest(profile=profile, port=port):
                    target = Target("qual-reservations", "default", Path(root), profile, port)
                    config = configuration(target)
                    control, worker = config["nodes"]
                    for scope in (config, control, worker):
                        self.assertNotIn("kubeadmConfigPatchesJSON6902", scope)
                    self.assertNotIn("kubeadmConfigPatches", config)
                    self.assertNotIn("kubeadmConfigPatches", worker)
                    for node in (control, worker):
                        self.assertNotIn("extraMounts", node)
                    if profile == "minimal-demo" and port is not None:
                        (foundation,) = control["kubeadmConfigPatches"]
                        self.assertEqual(
                            yaml.safe_load(foundation),
                            {
                                "apiVersion": "kubeadm.k8s.io/v1beta3",
                                "kind": "InitConfiguration",
                                "patches": {"directory": "/kind/minimal-demo-patches"},
                            },
                        )
                    else:
                        self.assertNotIn("kubeadmConfigPatches", control)


def modeled_status(config: dict, raw: dict) -> dict:
    """Subtract the actual merged quantities. No Node observation is implied."""
    system, daemon = config["systemReserved"], config["kubeReserved"]
    cpu = (
        quantity(raw["cpu"], cpu=True)
        - quantity(system["cpu"], cpu=True)
        - quantity(daemon["cpu"], cpu=True)
    )
    memory = (
        quantity(raw["memory"])
        - quantity(system["memory"])
        - quantity(daemon["memory"])
        - quantity(config["evictionHard"]["memory.available"])
    )
    mib, remainder = divmod(memory, 1024**2)
    if remainder:
        raise ValueError("Fixture expects whole MiB")
    return {"capacity": raw, "allocatable": {"cpu": f"{cpu}m", "memory": f"{mib}Mi", "pods": "110"}}
