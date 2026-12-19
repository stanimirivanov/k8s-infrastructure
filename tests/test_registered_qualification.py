"""Exercise registered capability bootstrap and its private evidence."""

import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import call, patch

from scripts.providers.local_kind import registered_qualification as qualification
from src.k8s_infrastructure_qualification.network import tls as network_tls


class RegisteredQualificationTests(TestCase):
    def target(self):
        return qualification.QualificationTarget(
            consumer="qual-demo",
            docker_context="default",
            state_root=Path(__file__).resolve().parent,
            profile="isolated-network-local",
            https_port=18453,
            registration="qualification/demo",
            cluster="neutral-qualification",
            provider_revision="a" * 40,
            selected_kubeconfig=Path("/fixture/kubeconfig"),
            expected_uid="7acdeebd-5c0d-4c59-b9d0-06e3a617c2ff",
        )

    def test_refuses_a_replacement_cluster_before_asset_download_or_apply(self):
        target = self.target()
        with (
            patch.object(qualification.runtime, "incarnation", return_value="b" * 36),
            patch.object(qualification.network_assets, "download") as download,
            self.assertRaisesRegex(ValueError, "identity changed"),
        ):
            qualification.qualify(target, Path("/fixture/audit-policy.json"))
        download.assert_not_called()

    def test_network_cleanup_is_preconditioned_on_the_created_fixture_uids(self):
        target = self.target()
        selected, foreign = qualification.network_fixtures.namespaces(target)
        spaces = {
            name: {"kind": "Namespace", "metadata": {"name": name, "uid": f"created-{name}"}}
            for name in (selected, foreign)
        }
        gateway = {
            "kind": "Gateway",
            "metadata": {"name": "neutral-https", "namespace": selected, "uid": "created-gateway"},
        }

        def kubectl(_target, args, _input=None):
            if args[2:4] == ["get", "pod"]:
                return f"{target.name}-{'worker' if args[1] == selected else 'control-plane'}"
            if args[2:4] == ["get", "service"]:
                return "10.96.5.8"
            return ""

        def tls(_target, _hostname, *, gateway_created):
            gateway_created(gateway)
            return {"trustedTLS": "observed"}

        with (
            patch.object(qualification.network, "require_fresh_cni"),
            patch.object(qualification.network_assets, "download", return_value=()),
            patch.object(qualification.network_assets, "render", return_value=([], [])),
            patch.object(qualification.network, "install_apis"),
            patch.object(qualification.network, "apply_objects"),
            patch.object(
                qualification.network,
                "observe",
                return_value={"ciliumVersion": "1.2.3", "gatewayAPIVersion": "1.2.3"},
            ),
            patch.object(qualification, "observe_nodes", return_value={}),
            patch.object(qualification.runtime, "incarnation", return_value=target.expected_uid),
            patch.object(qualification.network_probe, "create_fixtures", return_value=spaces),
            patch.object(qualification.network_probe, "expect_probe"),
            patch.object(qualification.network_probe, "tls", side_effect=tls),
            patch.object(qualification, "kube", side_effect=kubectl),
            patch.object(
                qualification.database_probe,
                "get",
                side_effect=AssertionError("replaceable name lookup"),
            ),
            patch.object(qualification.database_probe, "uid_delete") as delete,
        ):
            self.assertTrue(qualification.qualify_network(target)["qualificationGatewayRemoved"])
        self.assertEqual(
            delete.call_args_list,
            [call(target, gateway), call(target, spaces[selected]), call(target, spaces[foreign])],
        )

    def test_retry_resumes_only_completed_phases_for_the_exact_revision_and_uid(self):
        with TemporaryDirectory() as path:
            target = replace(self.target(), state_root=Path(path))
            policy = target.directory / "audit-policy.json"
            with (
                patch.object(
                    qualification.runtime, "incarnation", return_value=target.expected_uid
                ),
                patch.object(
                    qualification.registered_audit, "approved_scope", return_value=(None, "f" * 64)
                ),
                patch.object(
                    qualification, "qualify_network", return_value={"clusterDNS": True}
                ) as network,
                patch.object(
                    qualification, "qualify_database", return_value={"postgresReadWrite": True}
                ) as database,
                patch.object(
                    qualification, "qualify_workflows", return_value={"neutralExecution": True}
                ) as workflows,
                patch.object(
                    qualification.registered_audit,
                    "qualify",
                    side_effect=[ValueError("audit failure"), {"fixturesRemoved": True}],
                ) as audit,
            ):
                with self.assertRaises(qualification.failure.Failure):
                    qualification.qualify(target, policy)
                receipt = target.directory / "substrate-qualification.json"
                self.assertEqual(json.loads(receipt.read_text())["outcome"], "failed")
                mismatched = replace(target, provider_revision="b" * 40)
                with self.assertRaisesRegex(ValueError, "exact registered target"):
                    qualification.qualify(mismatched, policy)
                qualified = qualification.qualify(target, policy)
                self.assertEqual(qualified["outcome"], "qualified")
                self.assertEqual(qualification.qualify(target, policy), qualified)
                network.assert_called_once_with(target)
                database.assert_called_once_with(target)
                workflows.assert_called_once_with(target)
                self.assertEqual(audit.call_count, 2)

    def checkout_target(self, path):
        return replace(
            self.target(),
            state_root=Path(path),
            consumer="perfeng-checkout",
            https_port=18455,
            registered_profile=qualification.PERFENG_CHECKOUT,
        )

    def test_database_checkout_refuses_foreign_storage_before_any_installation(self):
        with TemporaryDirectory() as path:
            target = replace(self.checkout_target(path), database_capability=True)
            desired = qualification.database_assets.storage_class(target)
            foreign = desired | {
                "metadata": {"name": "local-retained", "uid": "foreign", "labels": {}}
            }
            observed = []

            def kubectl(_target, command, *, input_data=None):
                args = command[5:]
                if args[0].startswith("--request-timeout="):
                    args = args[1:]
                observed.append(args[0])
                if args[:3] == ["get", "namespace", "kube-system"]:
                    return target.expected_uid
                if args[:3] == ["get", "-f", "-"]:
                    assert input_data is not None
                    self.assertIn("local-retained", input_data.decode())
                    return json.dumps(foreign)
                self.fail(f"Refusal must precede any other operation: {args}")

            with (
                patch.object(qualification.runtime, "command", side_effect=kubectl),
                patch.object(
                    type(qualification.database_assets.operations),
                    "download_bounded",
                    return_value={"kind-storage": []},
                ),
                patch.object(
                    type(qualification.database_assets.operations), "render", return_value={}
                ),
                self.assertRaises(qualification.failure.Failure) as raised,
            ):
                qualification.qualify(target, None)

            self.assertEqual(raised.exception.evidence["phase"], "database-preflight")
            self.assertEqual(set(observed), {"get"})
            receipt = json.loads((Path(path) / "substrate-qualification.json").read_text())
            self.assertEqual(receipt["capabilities"], {})
            self.assertEqual(receipt["outcome"], "failed")

    def test_unselected_checkout_never_prepares_database(self):
        with TemporaryDirectory() as path:
            target = self.checkout_target(path)
            with (
                patch.object(
                    qualification.runtime, "incarnation", return_value=target.expected_uid
                ),
                patch.object(qualification, "registered_database") as db,
                patch.object(qualification, "qualify_network", return_value={"qualified": True}),
                patch.object(qualification, "qualify_storage", return_value={"qualified": True}),
            ):
                result = qualification.qualify(target, None)
                self.assertEqual(set(result["capabilities"]), {"network", "storage"})
                self.assertEqual(db.mock_calls, [])

    def test_database_retry_preserves_completed_phases_and_redacts_failure(self):
        with TemporaryDirectory() as path:
            target = replace(self.checkout_target(path), database_capability=True)
            db = qualification.registered_database
            with (
                patch.object(
                    qualification.runtime, "incarnation", return_value=target.expected_uid
                ),
                patch.object(
                    qualification, "qualify_network", return_value={"qualified": True}
                ) as network,
                patch.object(
                    qualification, "qualify_storage", return_value={"qualified": True}
                ) as storage,
                patch.object(db, "prepare"),
                patch.object(db, "require_vacant") as vacant,
                patch.object(
                    db, "qualify", side_effect=[ValueError("private-password"), {"qualified": True}]
                ) as install,
            ):
                with self.assertRaises(qualification.failure.Failure):
                    qualification.qualify(target, None)
                receipt = (target.directory / "substrate-qualification.json").read_text()
                self.assertNotIn("private-password", receipt)
                self.assertEqual(json.loads(receipt)["outcome"], "failed")
                vacant.side_effect = ValueError("occupied")
                with self.assertRaises(qualification.failure.Failure):
                    qualification.qualify(target, None)
                install.assert_called_once()
                vacant.side_effect = None
                result = qualification.qualify(target, None)
                self.assertTrue(result["capabilities"]["database"]["qualified"])
                self.assertNotIn("private-password", json.dumps(result))
                network.assert_called_once()
                storage.assert_called_once()

    def test_database_checkout_refreshes_readiness_and_preserves_original_fixture_proof(self):
        with TemporaryDirectory() as path:
            target = replace(self.checkout_target(path), database_capability=True)
            db = qualification.registered_database
            original = {
                "controllers": {"cnpg": {"podUID": "old-controller"}},
                "cnpgAdmission": {"observed": "first"},
                "postgres": {"podUID": "qualified-postgres"},
                "retention": {"volumeUID": "qualified-volume"},
            }
            latest = {
                "controllers": {"cnpg": {"podUID": "live-controller"}},
                "cnpgAdmission": {"observed": "again"},
                "storageCapacity": {
                    "backingFilesystemAvailableBytes": 17 * 1024**3,
                    "capacityReserved": False,
                    "requestedCapacityHardEnforced": False,
                },
            }

            def first_database(_target, *, record_created, **kwargs):
                record_created(
                    {
                        "kind": "Namespace",
                        "apiVersion": "v1",
                        "metadata": {
                            "name": "db",
                            "uid": "db-namespace",
                        },
                    }
                )
                return original.copy()

            with (
                patch.object(
                    qualification.runtime, "incarnation", return_value=target.expected_uid
                ),
                patch.object(db, "prepare"),
                patch.object(db, "require_vacant"),
                patch.object(qualification, "qualify_network", return_value={"qualified": True}),
                patch.object(qualification, "qualify_storage", return_value={"qualified": True}),
                patch.object(db, "qualify", side_effect=first_database) as first,
                patch.object(db, "verify_installed", return_value=latest),
            ):
                qualification.qualify(target, None)
                repeat = qualification.qualify(target, None)["capabilities"]["database"]
            first.assert_called_once()
            for name, value in latest.items():
                self.assertEqual(repeat[name], value)
            self.assertEqual(repeat["postgres"], original["postgres"])
            self.assertEqual(repeat["retention"], original["retention"])

    def test_checkout_refuses_reserved_or_untyped_port_before_starting_phases(self):
        for port in (10250, 30000, "18455", 18455.5, True, None):
            with (
                self.subTest(port=port),
                TemporaryDirectory() as path,
                patch.object(qualification.runtime, "incarnation") as incarnation,
            ):
                with self.assertRaisesRegex(ValueError, "11000 through 29999"):
                    qualification.qualify(
                        replace(self.checkout_target(path), https_port=port), None
                    )
                incarnation.assert_not_called()
                self.assertEqual(list(Path(path).iterdir()), [])

    def test_checkout_network_proves_placement_policy_and_private_tls_on_exact_uid(self):
        for mode in ("success", "private-tls-failure", "replacement-uid"):
            with self.subTest(mode=mode):
                self._assert_checkout_network(mode)

    def _assert_checkout_network(self, mode):
        with TemporaryDirectory() as path:
            target = self.checkout_target(path)
            receipt = target.directory / "substrate-qualification.json"
            selected, foreign = "perfeng-checkout-net-a", "perfeng-checkout-net-b"
            expected_placement = {
                (selected, "echo"): "neutral-qualification-worker2",
                (selected, "client"): "neutral-qualification-worker",
                (foreign, "echo"): "neutral-qualification-control-plane",
                (foreign, "client"): "neutral-qualification-control-plane",
            }
            external = "https://qualification.invalid:18455"
            expected_uids = [f"uid-{selected}", f"uid-{foreign}", "uid-neutral-https"]
            uid = target.expected_uid
            created_namespaces = set()
            observed_probes = []
            deleted = []
            policy_installed = False

            def kubectl(_target, command, *, input_data=None):
                nonlocal policy_installed, uid
                self.assertEqual(
                    command[:5],
                    [
                        "kubectl",
                        "--kubeconfig",
                        str(target.path("kubeconfig")),
                        "--context",
                        target.context,
                    ],
                )
                args = command[6:]
                if args == ["create", "-f", "-", "-o", "json"]:
                    assert isinstance(input_data, bytes)
                    [item] = json.loads(input_data)["items"]
                    metadata = item["metadata"]
                    name = metadata["name"]
                    if item["kind"] == "Namespace":
                        if name == foreign:
                            evidence = json.loads(receipt.read_text())
                            self.assertEqual(
                                evidence["fixtureIdentities"]["network"][0]["uid"],
                                expected_uids[0],
                            )
                        created_namespaces.add(name)
                    else:
                        self.assertEqual(item["kind"], "Gateway")
                        self.assertEqual(item["spec"]["listeners"][0]["port"], 18455)
                    metadata["uid"] = f"uid-{name}"
                    return json.dumps(item)
                if args == ["create", "-f", "-"]:
                    assert isinstance(input_data, bytes)
                    items = json.loads(input_data)["items"]
                    for item in items:
                        if item["kind"] == "Pod" and item["metadata"]["namespace"] == selected:
                            expected = {"echo": "sut", "client": "generator"}
                            self.assertEqual(
                                item["spec"]["nodeSelector"]["perfeng.io/node-type"],
                                expected[item["metadata"]["name"]],
                            )
                    policy_installed |= any(item["kind"] == "NetworkPolicy" for item in items)
                    return ""
                if args[:2] == ["get", "namespace"]:
                    return f"uid-{args[2]}" if args[2] in created_namespaces else ""
                if args[:3] == ["get", "node", "neutral-qualification-worker2"]:
                    return "172.20.0.4"
                if args[2:4] == ["get", "pod"]:
                    return expected_placement[(args[1], args[4])]
                if args[2:4] == ["get", "service"]:
                    return "10.96.5.8"
                if args[2:4] == ["exec", "client"]:
                    observed_probes.append((args[1], args[-1], policy_installed))
                    return "28 000" if policy_installed and args[1] == foreign else "0 200"
                if args[2:5] == ["exec", "-i", "client"]:
                    evidence = json.loads(receipt.read_text())
                    self.assertEqual(
                        [item["uid"] for item in evidence["fixtureIdentities"]["network"]],
                        expected_uids,
                    )
                    self.assertEqual(command[5], "--request-timeout=15s")
                    self.assertEqual(args[1], foreign)
                    self.assertEqual(
                        args[args.index("--resolve") + 1],
                        "qualification.invalid:18455:172.20.0.4",
                    )
                    self.assertEqual(args[args.index("--cacert") + 1], "/dev/stdin")
                    self.assertEqual(args[-1], external + "/status/200")
                    assert isinstance(input_data, bytes)
                    self.assertIn(b"BEGIN CERTIFICATE", input_data)
                    self.assertNotIn(b"PRIVATE KEY", input_data)
                    if mode == "replacement-uid":
                        uid = "replacement-kube-system-uid"
                    return "503" if mode == "private-tls-failure" else "200"
                if args[2:4] in (["get", "gateway"], ["get", "httproute"]):
                    gateway = args[3] == "gateway"
                    conditions = [
                        {
                            "type": "Programmed" if gateway else "Accepted",
                            "status": "True" if args[1] == selected else "False",
                            "observedGeneration": 1,
                        }
                    ]
                    status = (
                        {"conditions": conditions}
                        if gateway
                        else {
                            "parents": [{"conditions": conditions}],
                        }
                    )
                    return json.dumps({"metadata": {"generation": 1}, "status": status})
                if args[0] == "delete":
                    assert isinstance(input_data, bytes)
                    deleted.append(json.loads(input_data)["preconditions"]["uid"])
                    return ""
                if args[0] == "wait" or args[2] == "wait":
                    return ""
                self.fail(f"unexpected kubectl invocation {args}")

            def request(_context, hostname, port, resource, headers=None):
                self.assertEqual((hostname, port), ("qualification.invalid", 18455))
                if headers == {"Host": "unselected.invalid"}:
                    return 404, [], b""
                if resource.startswith("/response-headers?"):
                    return (
                        200,
                        [
                            (
                                "Set-Cookie",
                                "network-probe=neutral; Secure; HttpOnly; SameSite=Lax",
                            )
                        ],
                        b"",
                    )
                self.assertEqual(headers, {"Origin": external, "Cookie": "network-probe=neutral"})
                return (
                    200,
                    [],
                    json.dumps(
                        {"headers": {"Host": "qualification.invalid:18455", **(headers or {})}}
                    ).encode(),
                )

            with (
                patch.object(qualification.runtime, "incarnation", side_effect=lambda _: uid),
                patch.object(qualification.runtime, "command", side_effect=kubectl),
                patch.object(qualification.network, "require_fresh_cni"),
                patch.object(qualification.network_assets, "download", return_value=()),
                patch.object(
                    qualification.network_assets, "render", return_value=([], [])
                ) as render,
                patch.object(qualification.network, "install_apis"),
                patch.object(
                    qualification.network,
                    "observe",
                    return_value={
                        "ciliumVersion": "1.20.3",
                        "gatewayAPIVersion": "1.6.3",
                        "gatewayClass": "cilium",
                    },
                ),
                patch.object(qualification, "observe_nodes", return_value={}),
                patch.object(network_tls, "request", side_effect=request),
                patch.object(network_tls, "rejection"),
                patch.object(network_tls, "wrong_host_rejection", return_value="sni"),
                patch.object(
                    qualification, "qualify_storage", return_value={"claimPhase": "Bound"}
                ) as storage,
            ):
                if mode == "success":
                    result = qualification.qualify(target, None)
                    self.assertEqual(result["outcome"], "qualified")
                    network = result["capabilities"]["network"]
                    self.assertEqual(network["https"]["privateTrustedTLS"], "observed")
                    self.assertEqual(network["https"]["origin"], external)
                    self.assertEqual(network["listener"]["privateAddress"], "172.20.0.4")
                    self.assertEqual(deleted, [expected_uids[2], *expected_uids[:2]])
                    storage.assert_called_once()
                else:
                    with self.assertRaises(qualification.failure.Failure):
                        qualification.qualify(target, None)
                    result = json.loads(receipt.read_text())
                    self.assertEqual(result["outcome"], "failed")
                    self.assertEqual(
                        result["failure"],
                        {"phase": "network", "category": "dependency-failure"},
                    )
                    self.assertEqual(result["capabilities"], {})
                    self.assertEqual(deleted, [])
                    storage.assert_not_called()
                render.assert_called_once_with(
                    target, gateway_node_labels={"perfeng.io/node-type": "sut"}
                )
            self.assertEqual(
                [item["uid"] for item in result["fixtureIdentities"]["network"]], expected_uids
            )
            service = f"http://echo.{selected}.svc.cluster.local:8080/status/200"
            direct = "http://10.96.5.8:8080/status/200"
            self.assertEqual(
                observed_probes,
                [
                    (selected, service, False),
                    (foreign, service, False),
                    (foreign, direct, False),
                    (selected, service, True),
                    (foreign, direct, True),
                ],
            )
            self.assertNotIn("PRIVATE KEY", receipt.read_text())

    def test_shared_storage_preserves_fixture_identity_and_cleanup_policy(self):
        for profile in ("kind-perfeng-checkout", "kind-baseline"):
            for mode in (
                "success",
                "wait-failure",
                "replaced-claim",
                "replaced-job",
                "failed-job",
                "conflicting-job",
                "malformed-job",
                "wrong-storage",
                "unbound",
                "replaced-namespace",
                "occupied",
                "changed-uid",
            ):
                with self.subTest(profile=profile, mode=mode):
                    self._assert_storage(profile, mode)

    def _assert_storage(self, profile, mode):
        with TemporaryDirectory() as path:
            baseline = profile == "kind-baseline"
            target = self.checkout_target(path)
            if baseline:
                target = replace(
                    target,
                    registered_profile=profile,
                    profile="isolated-local",
                    consumer="qual-baseline",
                    https_port=None,
                    verified_create_digest="a" * 64,
                )
            receipt = target.directory / "substrate-qualification.json"
            resources = {}
            deleted = []

            def kubectl(_target, command, *, input_data=None):
                self.assertEqual(
                    command[:5],
                    [
                        "kubectl",
                        "--kubeconfig",
                        str(target.path("kubeconfig")),
                        "--context",
                        target.context,
                    ],
                )
                args = command[6:]
                items = json.loads(input_data)["items"] if input_data else []
                if args == ["create", "-f", "-", "-o", "json"]:
                    [item] = items
                    name = item["metadata"]["name"]
                    item["metadata"]["uid"] = f"created-{name}"
                    resources[name] = item
                    return json.dumps(item)
                if args == [
                    "get",
                    "namespace",
                    "kind-rehearsal",
                    "--ignore-not-found",
                    "-o",
                    "name",
                ]:
                    return "namespace/kind-rehearsal" if mode == "occupied" else ""
                if args[:3] == ["get", "namespace", "kind-rehearsal"]:
                    if mode == "replaced-namespace" and "pvc" in resources:
                        return "replacement-namespace"
                    return resources["kind-rehearsal"]["metadata"]["uid"]
                if args[:4] == ["-n", "kind-rehearsal", "wait", "--for=condition=Complete"]:
                    self.assertEqual(args[-2:], ["job/dns", "job/pvc"])
                    self.assertEqual(
                        [
                            entry["uid"]
                            for entry in json.loads(receipt.read_text())["fixtureIdentities"][
                                "storage"
                            ]
                        ],
                        [
                            "created-kind-rehearsal",
                            "created-probe-data",
                            "created-dns",
                            "created-pvc",
                        ],
                    )
                    if mode == "wait-failure":
                        raise TimeoutError("neutral Job timed out")
                    return ""
                if args[:3] == ["-n", "kind-rehearsal", "get"]:
                    kind, name = args[3:5]
                    item = resources[name]
                    if kind == "pvc":
                        item["status"] = {"phase": "Bound"}
                        if mode == "wrong-storage":
                            item["spec"]["storageClassName"] = "foreign"
                        if mode == "unbound":
                            item["status"]["phase"] = "Pending"
                        if mode == "replaced-claim":
                            item["metadata"]["uid"] = "replacement-claim"
                    else:
                        self.assertEqual(kind, "job")
                        condition = (
                            "Failed" if name == "pvc" and mode == "failed-job" else "Complete"
                        )
                        item["status"] = {"conditions": [{"type": condition, "status": "True"}]}
                        if name == "pvc" and mode in ("conflicting-job", "malformed-job"):
                            item["status"]["conditions"].append(
                                {
                                    "type": "Failed",
                                    "status": "True" if mode == "conflicting-job" else "invalid",
                                }
                            )
                        if name == "pvc" and mode == "replaced-job":
                            item["metadata"]["uid"] = "replacement-job"
                    return json.dumps(item)
                if args == ["wait", "--for=delete", "namespace/kind-rehearsal", "--timeout=120s"]:
                    return ""
                self.fail(f"unexpected kubectl invocation {args}")

            def incarnation(_target):
                if mode == "changed-uid" and "pvc" in resources:
                    return "replacement"
                return target.expected_uid

            def delete(_target, item):
                deleted.append(item["metadata"]["uid"])

            with (
                patch.object(qualification.runtime, "incarnation", side_effect=incarnation),
                patch.object(qualification.runtime, "command", side_effect=kubectl),
                patch.object(
                    qualification, "qualify_network", return_value={"clusterDNS": True}
                ) as network,
                patch.object(qualification.database_probe, "uid_delete", side_effect=delete),
            ):
                if mode == "success":
                    result = qualification.qualify(target, None)
                    self.assertEqual(result["outcome"], "qualified")
                    self.assertEqual(
                        result["capabilities"]["storage"],
                        {
                            "storageClass": "standard",
                            "claimPhase": "Bound",
                            "persistentReadWrite": True,
                            "serviceDNS": True,
                        },
                    )
                    self.assertEqual(deleted, [] if baseline else ["created-kind-rehearsal"])
                else:
                    with self.assertRaises(qualification.failure.Failure):
                        qualification.qualify(target, None)
                    result = json.loads(receipt.read_text())
                    self.assertEqual(result["outcome"], "failed")
                    self.assertEqual(result["failure"]["phase"], "storage")
                    if mode != "occupied":
                        self.assertEqual(
                            [item["uid"] for item in result["fixtureIdentities"]["storage"]],
                            [
                                "created-kind-rehearsal",
                                "created-probe-data",
                                "created-dns",
                                "created-pvc",
                            ],
                        )
                    if mode == "wait-failure":
                        self.assertEqual(result["failure"]["category"], "timeout")
                    self.assertEqual(deleted, [])
                self.assertEqual(
                    set(resources),
                    set() if mode == "occupied" else {"kind-rehearsal", "probe-data", "dns", "pvc"},
                )
            self.assertEqual(receipt.stat().st_mode & 0o777, 0o600)
            self.assertEqual(network.call_count, 0 if baseline else 1)

    def test_storage_refuses_a_pin_without_both_probe_jobs_before_mutation(self):
        with TemporaryDirectory() as path:
            target = self.checkout_target(path)
            manifest = target.directory / "probes.yaml"
            source = qualification.PROBES.read_text(encoding="utf-8")
            manifest.write_text(source.rsplit("\n---\n", 1)[0], encoding="utf-8")
            with (
                patch.object(qualification, "PROBES", manifest),
                patch.object(qualification, "kube") as kube,
                self.assertRaisesRegex(ValueError, "requires the DNS and PVC Jobs"),
            ):
                qualification.qualify_storage(target, fixture_created=lambda _item: None)
            kube.assert_not_called()

    def test_private_handoff_binds_the_exact_registered_target(self):
        target = self.target()
        evidence = qualification.target_identity(target)
        self.assertEqual(
            evidence["target"],
            {
                "registration": "qualification/demo",
                "clusterName": "neutral-qualification",
                "kubeSystemUid": target.expected_uid,
            },
        )
        self.assertEqual(evidence["providerRevision"], "a" * 40)
        self.assertEqual(evidence["context"], "kind-neutral-qualification")
        self.assertEqual(evidence["profile"], "kind-recovery-qualification")
        self.assertNotIn("kubeconfig", evidence)
