"""Exercise the database controller boundary without touching a cluster."""

import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from scripts.capabilities.database import assets
from scripts.capabilities.database.pins import CHECKOUT_SUT
from scripts.providers.local_kind.profile import Target


class DatabaseOverlayTests(unittest.TestCase):
    def setUp(self):
        self.target = Target(
            "neutral", "local-engine", Path("/tmp"), "isolated-network-local", 18444
        )
        self.groups = yaml.safe_load(
            (Path(__file__).parent / "fixtures/database-controllers.yaml").read_bytes()
        )

    def test_selector_drift_is_refused_before_rendering(self):
        self.groups["cnpg"][-1]["spec"]["selector"]["matchLabels"]["unexpected"] = "value"
        with patch("subprocess.run") as run, self.assertRaises(ValueError):
            assets.render(self.target, self.groups)
        run.assert_not_called()

    def test_profiles_preserve_order_placement_images_and_totals(self):
        from dataclasses import replace

        images = assets.selection()["images"]
        for profile, checkout in (
            ("isolated-network-local", False),
            ("isolated-network-full-local", False),
            ("minimal-demo", False),
            ("isolated-network-local", True),
        ):
            with self.subTest(profile=profile, checkout=checkout):
                target = replace(self.target, profile=profile, consumer="qual-db")
                groups = assets.render(
                    target, self.groups, worker_labels=CHECKOUT_SUT if checkout else None
                )
                self.assertEqual(list(groups), ["cert-manager", "cnpg", "barman"])
                total = [0, 0, 0, 0]
                for group, docs in groups.items():
                    self.assertEqual(
                        [d["metadata"]["name"] for d in docs],
                        [d["metadata"]["name"] for d in self.groups[group]],
                    )
                    for item in docs:
                        if item["kind"] != "Deployment":
                            continue
                        spec = item["spec"]
                        pod = spec["template"]["spec"]
                        control = profile != "minimal-demo" and group == "cert-manager"
                        expected = {
                            "k8s-infrastructure.io/consumer": "qual-db",
                            "k8s-infrastructure.io/role": "control-plane" if control else "worker",
                        }
                        if checkout and not control:
                            expected.update(CHECKOUT_SUT)
                        self.assertEqual(pod["nodeSelector"], expected)
                        self.assertEqual(bool(pod["tolerations"]), control)
                        (container,) = pod["containers"]
                        if item["metadata"]["name"] == "cert-manager":
                            self.assertIn(
                                "--acme-http01-solver-image=" + images["acme-solver"],
                                container["args"],
                            )
                        if group == "cnpg":
                            self.assertEqual(container["env"][0]["value"], images["cnpg"])
                        if group == "barman":
                            self.assertIn("--log-level=info", container["args"])
                            ref = container["env"][0]["valueFrom"]["configMapKeyRef"]
                            self.assertEqual(ref["name"], docs[1]["metadata"]["name"])
                        for index, key in enumerate(("requests", "limits")):
                            bounds = container["resources"][key]
                            total[2 * index] += int(bounds["cpu"].removesuffix("m"))
                            total[2 * index + 1] += int(bounds["memory"].removesuffix("Mi"))
                self.assertEqual(
                    total,
                    [300, 512, 2500, 1024] if profile == "minimal-demo" else [300, 448, 2500, 1408],
                )

    def test_drift_cannot_be_hidden_by_patches(self):
        from copy import deepcopy

        for change in ("image", "secret", "privilege", "crd", "extra"):
            groups = deepcopy(self.groups)
            deployment = groups["cnpg"][-1]
            container = deployment["spec"]["template"]["spec"]["containers"][0]
            if change == "image":
                del container["image"]
            elif change == "secret":
                groups["barman"][1]["stringData"] = {"unexpected": "fixture"}
            elif change == "privilege":
                container["securityContext"]["capabilities"]["add"] = ["SYS_ADMIN"]
            elif change == "crd":
                groups["cnpg"][0]["metadata"]["name"] = "other.example.test"
            else:
                groups["cnpg"].append(deployment)
            with (
                self.subTest(change=change),
                patch("subprocess.run") as run,
                self.assertRaises(ValueError),
            ):
                assets.render(self.target, groups)
            run.assert_not_called()

    def test_target_cannot_override_the_worker_role(self):
        with self.assertRaises(ValueError):
            assets.render(
                self.target,
                self.groups,
                worker_labels={"k8s-infrastructure.io/role": "control-plane"},
            )

    def test_renderer_refuses_unreviewed_output_and_retains_no_private_diagnostics(self):
        import subprocess

        version = b'{"clientVersion":{"gitVersion":"v1.35.0"},"kustomizeVersion":"v5.7.1"}'
        for response in (
            subprocess.CompletedProcess([], 0, b"kind: Secret\nmetadata: {name: unexpected}"),
            subprocess.TimeoutExpired("private", 15),
        ):
            with (
                patch(
                    "subprocess.run",
                    side_effect=[subprocess.CompletedProcess([], 0, version), response],
                ) as run,
                self.assertRaises(ValueError) as failed,
            ):
                assets.render(self.target, self.groups)
            self.assertNotIn("private", str(failed.exception))
            command = run.call_args.args[0]
            for option in (
                "--network=false",
                "--enable-alpha-plugins=false",
                "--enable-helm=false",
                "--load-restrictor=LoadRestrictionsRootOnly",
            ):
                self.assertIn(option, command)
            self.assertEqual(run.call_args.kwargs["env"]["KUBECONFIG"], "/dev/null")
            self.assertFalse(run.call_args.kwargs["cwd"].exists())
