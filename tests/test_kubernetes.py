"""Verify shared Kubernetes helpers and bounded local-kind execution."""

import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import kubernetes as legacy
from scripts.kube import objects
from scripts.providers.local_kind import runtime
from scripts.providers.local_kind.kubernetes import kube
from scripts.providers.local_kind.profile import Target


class KubernetesObjectTests(unittest.TestCase):
    def test_object_helpers_import_without_local_kind(self) -> None:
        result = subprocess.run(
            [
                sys.executable,
                "-S",
                "-c",
                "import sys\n"
                "from scripts.kube.objects import contains, fingerprint, reference\n"
                "if any(name.startswith('scripts.providers.local_kind') for name in sys.modules):\n"
                "    sys.exit('Importing object helpers loaded local kind')",
            ],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            encoding="utf-8",
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_references_keep_the_kind_name_and_optional_namespace(self) -> None:
        self.assertEqual(
            objects.reference({"kind": "Namespace", "metadata": {"name": "jobs"}}),
            ("Namespace", "jobs", None),
        )
        self.assertEqual(
            objects.reference(
                {"kind": "ConfigMap", "metadata": {"namespace": "jobs", "name": "options"}}
            ),
            ("ConfigMap", "options", "jobs"),
        )

    def test_fingerprints_keep_the_existing_priority_and_crd_digests(self) -> None:
        priority = {"kind": "PriorityClass", "value": 100, "description": "Build jobs"}
        crd = {
            "kind": "CustomResourceDefinition",
            "spec": {"group": "example.com", "scope": "Namespaced"},
        }
        priority_digest = "ea7953a30f2d41356267cdfbe201e0159b04ef668c44b98b37a06af3cd3f45a6"
        crd_digest = "ca8e1c6bf9967872a793071fd66d7fd51fae66dd113428c43498a3700186ee58"
        self.assertEqual(objects.fingerprint(priority), priority_digest)
        self.assertEqual(
            objects.fingerprint(
                {**priority, "globalDefault": False, "preemptionPolicy": "PreemptLowerPriority"}
            ),
            priority_digest,
        )
        self.assertEqual(objects.fingerprint(crd), crd_digest)
        self.assertEqual(
            objects.fingerprint(
                {
                    **crd,
                    "spec": {
                        "preserveUnknownFields": False,
                        "conversion": {"strategy": "None"},
                        "scope": "Namespaced",
                        "group": "example.com",
                    },
                }
            ),
            crd_digest,
        )

    def test_containment_allows_omitted_empty_lists_and_matches_list_order(self) -> None:
        expected = {"spec": {"containers": [{"name": "app"}, {"name": "proxy"}], "volumes": []}}
        app = {"name": "app", "image": "app:test"}
        proxy = {"name": "proxy"}
        self.assertTrue(objects.contains(expected, {"spec": {"containers": [app, proxy]}}))
        for containers in ([proxy, app], [app, proxy, {"name": "extra"}]):
            with self.subTest(containers=containers):
                self.assertFalse(objects.contains(expected, {"spec": {"containers": containers}}))


class LocalKindKubeTests(unittest.TestCase):
    def test_kube_sends_target_options_and_payload_within_operation_deadline(self) -> None:
        document = {
            "kind": "ConfigMap",
            "data": {"language": "caf\N{LATIN SMALL LETTER E WITH ACUTE}"},
        }
        with (
            TemporaryDirectory() as directory,
            patch.object(runtime.time, "monotonic", side_effect=[123, 126]),
            patch.object(runtime, "run", return_value="observed") as run,
        ):
            target = Target("jobs", "local-engine", Path(directory))
            with runtime.deadline(15):
                result = kube(target, ["apply", "-f", "-"], [document], request_timeout=47)

        self.assertEqual(result, "observed")
        run.assert_called_once_with(
            [
                "kubectl",
                "--kubeconfig",
                str(Path(directory).resolve() / ".local/jobs-local.kubeconfig"),
                "--context",
                "kind-jobs-local",
                "--request-timeout=47s",
                "apply",
                "-f",
                "-",
            ],
            input_data=(
                b'{"apiVersion": "v1", "kind": "List", "items": '
                b'[{"kind": "ConfigMap", "data": {"language": "caf\\u00e9"}}]}'
            ),
            docker_context="local-engine",
            timeout=12,
        )

    def test_legacy_imports_resolve_to_the_relocated_functions(self) -> None:
        self.assertIs(legacy.kube, kube)
        self.assertIs(legacy.contains, objects.contains)
        self.assertIs(legacy.fingerprint, objects.fingerprint)
        self.assertIs(legacy.reference, objects.reference)
