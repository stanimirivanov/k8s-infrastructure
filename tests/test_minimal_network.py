"""Offline checks at the minimal networking resource and execution boundaries."""

import unittest

from scripts.capabilities.network import resources as network_resources


class MinimalNetworkTests(unittest.TestCase):
    def test_explicit_stage_accounting_enforces_role_limits_for_fixtures(self):
        mib = 1024**2
        envelopes = {
            "control-plane": {"cpuMillicores": 700, "memoryBytes": 2048 * mib},
            "worker": {"cpuMillicores": 125, "memoryBytes": 320 * mib},
        }
        fixture = network_resources.pod_bounds(
            {
                "containers": [
                    {"name": "probe", "resources": network_resources.resources(25, 50, 32, 64)}
                ]
            }
        )
        fixtures = {"worker": [fixture]}
        report = network_resources.stage_fit_with_envelopes(envelopes, {}, fixtures=fixtures)
        self.assertEqual(
            report["worker"],
            {
                "cpuRequestedMillicores": 125,
                "memoryRequestedBytes": 288 * mib,
                "activeMemoryLimitBytes": 320 * mib,
                "schedulerEnvelope": {"cpuMillicores": 125, "memoryBytes": 320 * mib},
            },
        )
        self.assertEqual(report["control-plane"]["activeMemoryLimitBytes"], 2048 * mib)
        for field in ("cpuMillicores", "memoryBytes"):
            too_small = {
                **envelopes,
                "worker": {**envelopes["worker"], field: envelopes["worker"][field] - 1},
            }
            with (
                self.subTest(field=field),
                self.assertRaisesRegex(
                    ValueError, "Cilium startup exceeds the worker ledger envelope"
                ),
            ):
                network_resources.stage_fit_with_envelopes(too_small, {}, fixtures=fixtures)

    def test_rendered_startup_and_replacement_match_the_legacy_target_report(self):
        from pathlib import Path

        from scripts import network_resources as legacy
        from scripts.providers.local_kind.profile import MINIMAL_PROFILE, Target

        mib = 1024**2
        target = Target("qual-neutral", "local-engine", Path("/tmp"), MINIMAL_PROFILE, 18443)
        envelopes = {
            "control-plane": {"cpuMillicores": 1750, "memoryBytes": 3484 * mib},
            "worker": {"cpuMillicores": 1750, "memoryBytes": 7580 * mib},
        }
        selection = network_resources.selection()
        documents = []
        for name in ("cilium", "cilium-envoy", "cilium-operator"):
            pod = {"containers": [{"name": name, "resources": selection["main"][name]}]}
            if name == "cilium":
                pod["initContainers"] = [
                    {"name": init, "resources": resources}
                    for init, resources in selection["init"].items()
                ]
            documents.append(
                {
                    "kind": "Deployment" if name == "cilium-operator" else "DaemonSet",
                    "metadata": {"name": name},
                    "spec": {"template": {"spec": pod}},
                }
            )
        report = network_resources.rendered_bounds_with_envelopes(envelopes, documents)
        self.assertEqual(legacy.rendered_bounds(target, documents), report)
        startup = report["startupByController"]["cilium"]["control-plane"]
        self.assertEqual(startup["schedulerEnvelope"], envelopes["control-plane"])
        self.assertEqual(startup["activeMemoryLimitBytes"], 3072 * mib)
        replacement = report["oneReplacementByController"]["cilium"]
        self.assertEqual(replacement["control-plane"]["activeMemoryLimitBytes"], 3200 * mib)
        self.assertEqual(replacement["worker"]["schedulerEnvelope"], envelopes["worker"])
        self.assertEqual(replacement["worker"]["activeMemoryLimitBytes"], 1664 * mib)
        self.assertEqual(
            legacy.stage_fit(target, report["pods"], next_controller="cilium"), replacement
        )

    def test_effective_resources_include_overlapping_sidecars_and_overhead(self):
        def container(name, cpu, memory, **fields):
            resources = {"cpu": cpu, "memory": memory}
            return {
                "name": name,
                "resources": {"requests": resources, "limits": resources},
                **fields,
            }

        spec = {
            "containers": [container("agent", "100m", "256Mi")],
            "initContainers": [
                container("first", "50m", "128Mi", restartPolicy="Always"),
                container("prepare", "200m", "512Mi"),
                container("second", "25m", "64Mi", restartPolicy="Always"),
                container("install", "100m", "256Mi"),
            ],
            "overhead": {"cpu": "5m", "memory": "32Mi"},
        }
        evidence = network_resources.pod_bounds(spec)
        self.assertEqual(evidence["effectiveRequests"], {"cpu": 255, "memory": 672 * 1024**2})
        self.assertEqual(evidence["effectiveLimits"], {"cpu": 255, "memory": 672 * 1024**2})
        self.assertEqual(evidence["steadyLimits"], {"cpu": 180, "memory": 480 * 1024**2})

    def test_unbounded_or_underrequested_initializers_refuse_accounting(self):
        app = network_resources.resources(100, 1000, 256, 512)
        for init in ({}, network_resources.resources(100, 1000, 128, 512)):
            with self.subTest(init=init), self.assertRaisesRegex(ValueError, "Initializer|finite"):
                network_resources.pod_bounds(
                    {
                        "containers": [{"name": "agent", "resources": app}],
                        "initContainers": [{"name": "setup", "resources": init}],
                    }
                )

    def test_foundation_requests_over_ledger_refuse_before_controller_creation(self):
        from scripts.providers.local_kind.minimal_demo.network import check_foundation_bounds

        evidence = {
            "control-plane": {"cpu": 650, "memory": 100 * 1024**2},
            "worker": {"cpu": 200, "memory": 140 * 1024**2},
            "unassigned": {"cpu": 0, "memory": 0},
        }
        with self.assertRaisesRegex(ValueError, "850m.*800m"):
            check_foundation_bounds(evidence)

    def test_minimal_network_preview_never_loads_private_admission_or_runs_a_provider(self):
        import io
        import json
        import tempfile
        from contextlib import redirect_stdout
        from unittest.mock import patch

        from scripts.capabilities.network.cli import main

        with (
            tempfile.TemporaryDirectory() as state,
            redirect_stdout(io.StringIO()) as output,
            patch(
                "scripts.providers.local_kind.runtime.command",
                side_effect=AssertionError("provider accessed"),
            ),
            patch(
                "scripts.providers.local_kind.state.read_bounded",
                side_effect=AssertionError("private state read"),
            ),
        ):
            code = main(
                [
                    "qualify",
                    "--profile",
                    "minimal-demo",
                    "--consumer",
                    "qual-neutral",
                    "--docker-context",
                    "local-engine",
                    "--state-root",
                    state,
                    "--https-port",
                    "18443",
                    "--request",
                    "/missing/private/request",
                ]
            )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["execution"], "not-performed")

    def test_initialized_pod_with_oom_or_restart_cannot_qualify(self):
        from scripts.providers.local_kind.minimal_demo.network import completed_containers

        start = "2026-11-22T12:00:00Z"
        end = "2026-11-22T12:00:02Z"
        image = "sha256:" + "a" * 64
        digest = "sha256:" + "b" * 64
        repo = "quay.io/cilium/cilium"
        reference = f"{repo}:v1.20.3@{digest}"
        staged = {reference: {"configDigest": image, "repoDigest": f"{repo}@{digest}"}}
        spec = {
            "containers": [
                {
                    "name": "agent",
                    "image": reference,
                    "resources": network_resources.resources(100, 1000, 256, 512),
                }
            ],
            "initContainers": [
                {
                    "name": "setup",
                    "image": reference,
                    "resources": network_resources.resources(100, 1000, 512, 512),
                }
            ],
        }
        init = {
            "name": "setup",
            "restartCount": 0,
            "imageID": image,
            "state": {"terminated": {"exitCode": 0, "startedAt": start, "finishedAt": end}},
        }
        pod = {
            "spec": spec,
            "status": {
                "phase": "Running",
                "conditions": [{"type": "Ready", "status": "True"}],
                "initContainerStatuses": [init],
                "containerStatuses": [
                    {
                        "name": "agent",
                        "ready": True,
                        "restartCount": 0,
                        "imageID": f"docker-pullable://{repo}@{digest}",
                        "state": {"running": {"startedAt": end}},
                    }
                ],
            },
        }
        bounds = network_resources.pod_bounds(spec)
        self.assertEqual(completed_containers(pod, bounds, staged)["setup"]["finishedAt"], end)
        for updates in ({"exitCode": 137}, {"reason": "OOMKilled"}):
            termination = init["state"]["terminated"]
            prior = termination.copy()
            termination.update(updates)
            with self.subTest(updates=updates), self.assertRaisesRegex(ValueError, "Initializer"):
                completed_containers(pod, bounds, staged)
            termination.clear()
            termination.update(prior)
        for other in ("sha256:" + "c" * 64, f"docker-pullable://quay.io/other/agent@{digest}"):
            with self.subTest(image=other), self.assertRaisesRegex(ValueError, "staged image"):
                init["imageID"] = other
                completed_containers(pod, bounds, staged)
        init["imageID"] = f"containerd://{image}"
        self.assertEqual(completed_containers(pod, bounds, staged)["setup"]["finishedAt"], end)
        init["restartCount"] = 1
        with self.assertRaisesRegex(ValueError, "restarted"):
            completed_containers(pod, bounds, staged)

    def test_installed_fixture_refuses_admission_added_authority(self):
        from copy import deepcopy
        from pathlib import Path
        from unittest.mock import patch

        from scripts.capabilities.network import fixtures as network_fixtures
        from scripts.providers.local_kind.minimal_demo import network as minimal_network
        from scripts.providers.local_kind.profile import MINIMAL_PROFILE, Target

        target = Target("qual-neutral", "local-engine", Path("/tmp"), MINIMAL_PROFILE, 18443)
        document = next(
            item for item in network_fixtures.workloads(target) if item["kind"] == "Pod"
        )
        pod = deepcopy(document)
        pod["metadata"]["uid"] = "pod-uid"
        spec = pod["spec"]
        spec.update(nodeName=f"{target.name}-worker", serviceAccountName="default")
        container = spec["containers"][0]
        digest = "sha256:" + "b" * 64
        staged = {spec["nodeName"]: {container["image"]: {"configDigest": digest}}}
        pod["status"] = {
            "phase": "Running",
            "conditions": [{"type": "Ready", "status": "True"}],
            "containerStatuses": [
                {
                    "name": container["name"],
                    "ready": True,
                    "restartCount": 0,
                    "imageID": digest,
                    "state": {"running": {"startedAt": "2026-11-22T12:00:00Z"}},
                }
            ],
        }
        for changed in (
            {"hostPID": True},
            {"serviceAccountName": "unexpected"},
            {"automountServiceAccountToken": True},
            {"volumes": [{"name": "extra", "hostPath": {"path": "/"}}]},
        ):
            with (
                self.subTest(changed=changed),
                patch.object(minimal_network.provider, "list_resources", return_value=[pod]),
            ):
                minimal_network.fixture_pods(target, [document], staged)
                with patch.dict(spec, changed), self.assertRaisesRegex(ValueError, "authority"):
                    minimal_network.fixture_pods(target, [document], staged)
        with (
            patch.object(minimal_network.provider, "list_resources", return_value=[pod]),
            patch.dict(container["securityContext"], {"privileged": True}),
            self.assertRaisesRegex(ValueError, "authority"),
        ):
            minimal_network.fixture_pods(target, [document], staged)

    def test_installed_cilium_accepts_only_the_standard_projected_token(self):
        from copy import deepcopy
        from pathlib import Path
        from unittest.mock import patch

        from scripts.kubernetes import reference
        from scripts.providers.local_kind.minimal_demo import network as minimal_network
        from scripts.providers.local_kind.profile import MINIMAL_PROFILE, Target

        target = Target("qual-neutral", "local-engine", Path("/tmp"), MINIMAL_PROFILE, 18443)
        node = f"{target.name}-worker"
        name = "cilium-operator"
        digest = "sha256:" + "b" * 64
        container = {
            "name": name,
            "image": f"quay.io/cilium/operator-generic:v1.20.3@{digest}",
            "imagePullPolicy": "Never",
            "resources": network_resources.MAIN[name],
        }
        template: dict = {
            "serviceAccountName": name,
            "automountServiceAccountToken": True,
            "hostNetwork": True,
            "containers": [container],
        }
        controller = {
            "kind": "Deployment",
            "metadata": {"name": name, "namespace": "kube-system", "uid": "controller-uid"},
            "spec": {"template": {"spec": template}},
        }
        token: dict = {
            "name": "kube-api-access-xcml2",
            "projected": {
                "defaultMode": 420,
                "sources": [
                    {"serviceAccountToken": {"expirationSeconds": 3607, "path": "token"}},
                    {
                        "configMap": {
                            "items": [{"key": "ca.crt", "path": "ca.crt"}],
                            "name": "kube-root-ca.crt",
                        }
                    },
                    {
                        "downwardAPI": {
                            "items": [
                                {
                                    "fieldRef": {
                                        "apiVersion": "v1",
                                        "fieldPath": "metadata.namespace",
                                    },
                                    "path": "namespace",
                                }
                            ]
                        }
                    },
                ],
            },
        }
        pod_spec = deepcopy(template)
        pod_spec.update(nodeName=node, volumes=[token])
        pod_spec["containers"][0]["volumeMounts"] = [
            {
                "name": token["name"],
                "mountPath": "/var/run/secrets/kubernetes.io/serviceaccount",
                "readOnly": True,
            }
        ]
        pod = {
            "metadata": {
                "uid": "pod-uid",
                "ownerReferences": [{"uid": "controller-uid", "controller": True}],
            },
            "spec": pod_spec,
            "status": {
                "phase": "Running",
                "conditions": [{"type": "Ready", "status": "True"}],
                "containerStatuses": [
                    {
                        "name": name,
                        "ready": True,
                        "restartCount": 0,
                        "imageID": digest,
                        "state": {"running": {"startedAt": "2026-11-22T12:00:00Z"}},
                    }
                ],
            },
        }
        with (
            patch.object(
                type(minimal_network.provider.network),
                "inventory",
                return_value={reference(controller): controller},
            ),
            patch.object(
                minimal_network.provider,
                "list_resources",
                side_effect=lambda _, key: [pod] if key == "pods" else [],
            ),
        ):
            args = (
                target,
                {name: controller},
                {name: network_resources.pod_bounds(template)},
                {
                    node: {container["image"]: {"configDigest": digest}},
                },
            )
            self.assertIn(f"{name}/worker", minimal_network.controller_pods(*args))
            token["projected"]["sources"][0]["serviceAccountToken"]["audience"] = "unexpected"
            with self.assertRaisesRegex(ValueError, "volume authority"):
                minimal_network.controller_pods(*args)

    def test_asset_timeout_stops_qualification_before_provider_access(self):
        import subprocess
        from pathlib import Path
        from unittest.mock import patch

        from scripts import bootstrap_failure
        from scripts.capabilities.network import assets as network_assets
        from scripts.providers.local_kind.minimal_demo import bootstrap as minimal_bootstrap
        from scripts.providers.local_kind.minimal_demo import network as minimal_network
        from scripts.providers.local_kind.profile import MINIMAL_PROFILE, Target

        target = Target("qual-neutral", "local-engine", Path("/tmp"), MINIMAL_PROFILE, 18443)
        receipt = {"artifactDigest": minimal_bootstrap.source_digest()}

        from src.k8s_infrastructure_provider.assets import _workers

        def timed_out(command, data, *, timeout, **kwargs):
            self.assertGreater(timeout, 0)
            self.assertLess(timeout, 20)
            raise subprocess.TimeoutExpired(command, timeout)

        with (
            minimal_network.runtime.deadline(20),
            patch.object(network_assets, "download", side_effect=AssertionError("unbounded fetch")),
            patch.object(_workers, "run_asset_worker", side_effect=timed_out) as child,
            patch.object(minimal_network.runtime, "command") as provider,
            patch.object(type(minimal_network.provider.network), "install_apis") as mutation,
            self.assertRaises(bootstrap_failure.Failure) as refused,
        ):
            minimal_network.install(target, [], receipt, Path("/unused"), lambda: None)
        self.assertEqual(
            refused.exception.evidence,
            {
                "category": "timeout",
                "phase": "network-assets",
                "timedOut": True,
            },
        )
        child.assert_called_once()
        provider.assert_not_called()
        mutation.assert_not_called()

    def test_fixture_budget_refuses_overlapping_oversized_init(self):
        from pathlib import Path

        from scripts.providers.local_kind.profile import MINIMAL_PROFILE, Target

        target = Target("qual-neutral", "local-engine", Path("/tmp"), MINIMAL_PROFILE, 18443)
        bounds = network_resources.pod_bounds(
            {
                "containers": [
                    {"name": "agent", "resources": network_resources.resources(100, 1000, 256, 512)}
                ],
                "initContainers": [
                    {
                        "name": "setup",
                        "resources": network_resources.resources(100, 1000, 1025, 1025),
                    }
                ],
            }
        )
        with self.assertRaisesRegex(ValueError, "reviewed memory allowance"):
            network_resources.stage_fit(target, {"cilium": bounds}, next_controller="cilium")

    def test_each_initializer_requires_all_four_finite_resources(self):
        from copy import deepcopy

        app = {"name": "cilium-agent", "resources": network_resources.MAIN["cilium"]}
        initial: list[dict] = [
            {"name": name, "resources": network_resources.resources(100, 1000, memory, memory)}
            for name, memory in network_resources.INIT.items()
        ]
        spec: dict = {"containers": [app], "initContainers": initial}
        bounds = network_resources.pod_bounds(spec)
        self.assertEqual(list(bounds["containers"]), [app["name"], *network_resources.INIT])
        self.assertEqual(bounds["effectiveLimits"]["memory"], 1024 * 1024**2)
        for index, initializer in enumerate(initial):
            for kind in ("requests", "limits"):
                for key in ("cpu", "memory"):
                    changed = deepcopy(spec)
                    del changed["initContainers"][index]["resources"][kind][key]
                    with (
                        self.subTest(initializer=initializer["name"], kind=kind, key=key),
                        self.assertRaisesRegex(ValueError, "lacks finite"),
                    ):
                        network_resources.pod_bounds(changed)
