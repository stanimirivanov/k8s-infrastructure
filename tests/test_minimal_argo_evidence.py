"""Check attribution and refusal paths using a complete fixture sampling window."""

import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

from scripts.providers.local_kind.minimal_demo.argo import cli as argo
from scripts.providers.local_kind.minimal_demo.argo import qualification as evidence
from tests.test_minimal_argo import LifecycleFixture


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.cluster = self.enterContext(LifecycleFixture())
        self.cluster.started(initializer=True)
        self.cluster.invoke("suspend")
        self.cluster.invoke("resume")
        self.history = self.cluster.read()["history"]
        self.target = self.cluster.target
        self.path = self.cluster.peak_receipt(self.history, {})
        self.window, self.samples, self.result, _ = evidence.peak_records(
            self.target, self.path, {}
        )
        self.tooling = {
            "tooling": {
                "cgroupIdentity": "tooling-metric",
                "lifetimeMemoryPeakBytes": 1000,
                "cpuLimitMillicores": 500,
                "memoryLimitBytes": 10000,
            }
        }

    def qualify(self):
        return self.cluster.invoke("qualify", request={}, host_id="host", peak_receipt=self.path)

    def test_existing_receipt_is_reused_only_for_identical_evidence(self):
        binding = SimpleNamespace(provenance={}, initial_tooling=self.tooling)
        with (
            patch.object(argo.resource_peaks, "bind", return_value=binding),
            patch.object(argo, "check_failure_events"),
        ):
            result = self.qualify()
            self.assertEqual(self.qualify(), result)
            output = self.target.directory / result["qualificationEvidence"]
            output.write_text("{}")
            with self.assertRaisesRegex(ValueError, "differs; retain"):
                self.qualify()
            self.assertEqual(output.read_text(), "{}")

    def test_rejects_replaced_pods_during_assessment(self):
        def replace(target):
            self.cluster.workloads["argocd-redis"]["metadata"]["generation"] += 1

        with (
            patch.object(
                argo.resource_peaks,
                "bind",
                return_value=SimpleNamespace(provenance={}, initial_tooling=self.tooling),
            ),
            patch.object(argo, "check_failure_events", side_effect=replace),
            self.assertRaisesRegex(ValueError, "changed while qualifying"),
        ):
            self.qualify()
        self.assertFalse(list(self.target.directory.glob("*.argo-qualification.*")))

    def test_rejects_stale_history_and_unbound_paths_before_measurement(self):
        receipt = self.cluster.read()
        with patch.object(argo.resource_peaks, "bind") as bind:
            with (
                patch.object(argo.resource_peaks, "MAX_RECEIPT_BYTES", 1),
                self.assertRaisesRegex(ValueError, "byte bound"),
            ):
                self.qualify()
            with self.assertRaisesRegex(ValueError, "exact target directory"):
                self.cluster.invoke(
                    "qualify", request={}, host_id="host", peak_receipt=self.cluster.receipt
                )
            for updates, message in [
                ({"phase": "suspended"}, "running disposable"),
                ({"history": {}}, "observed suspend"),
                ({"history": {**self.history, "restoredInitializers": []}}, "initializer evidence"),
            ]:
                self.cluster.receipt.write_text(json.dumps({**receipt, **updates}))
                with self.assertRaisesRegex(ValueError, message):
                    self.qualify()
            bind.assert_not_called()

    def test_synthetic_and_oversized_windows_are_rejected(self):
        with (
            patch.object(argo.resource_peaks, "MAX_SAMPLES", 1),
            self.assertRaisesRegex(ValueError, "record bound"),
        ):
            evidence.peak_records(self.target, self.path, {})
        self.path.write_text("{}\n")
        with self.assertRaisesRegex(ValueError, "complete native"):
            evidence.peak_records(self.target, self.path, {})

    def test_raw_samples_are_checked_before_accepting_summary(self):
        records = [json.loads(line) for line in self.path.read_text().splitlines()]
        for index, changes, message in [
            (1, {"intervalSeconds": True}, "cadence"),
            (2, {"index": 1}, "stale"),
            (2, {"nodes": {}}, "scope"),
            (2, {"host": {"memAvailableBytes": -1}}, "invalid native"),
            (-1, {"collectorToolingCharge": {}}, "native summary"),
        ]:
            with self.subTest(message=message):
                changed = deepcopy(records)
                changed[index].update(changes)
                self.path.write_text("".join(json.dumps(row) + "\n" for row in changed))
                with self.assertRaisesRegex(ValueError, message):
                    evidence.peak_records(self.target, self.path, {})

    def test_initializer_attempt_must_match_identity_timing_and_limit(self):
        init = self.history["restoredInitializers"][0]
        row = {
            **init,
            "kind": "init",
            "state": "observed",
            "lifetimeMemoryPeakBytes": 1,
            "intervalCpuDelta": {},
        }

        def assess(**updates):
            return evidence.initializer_peaks(
                self.history, {init["containerId"]: {**row, **updates}}
            )

        peaks, reasons = assess()
        self.assertEqual(reasons, [])
        self.assertEqual(peaks[0]["state"], "observed")
        self.assertIn("restored-init-native-identity-mismatch", assess(node="other")[1])
        self.assertIn(
            "restored-init-native-limit-exceeded", assess(lifetimeMemoryPeakBytes=2**31)[1]
        )
        self.assertEqual(assess(finishedAtNs=None)[0][0]["state"], "unavailable")
        self.history["resumeStartedAtUnixNs"] += 10**10
        self.assertIn("restored-init-lifecycle-outside-startup", assess()[1])

    def assess(self):
        return evidence.assess(
            self.target,
            self.history,
            self.cluster.workloads,
            self.window,
            self.samples,
            self.result,
            self.tooling,
        )

    def test_pressure_missing_nodes_and_bad_tooling_are_independent_reasons(self):
        self.result["nodes"] = {}
        self.result["collectorToolingCharge"] = {}
        self.result["sampledPressure"]["memoryFloorBreached"] = True
        self.assertCountEqual(
            self.assess()["reasons"],
            [
                "native-node-coverage-incomplete",
                "native-tooling-coverage-incomplete",
                "host-or-store-pressure",
            ],
        )

    def test_replacement_and_sampling_bounds_are_mandatory(self):
        self.history["previousPods"] = self.history["restoredPods"]
        with self.assertRaisesRegex(ValueError, "all nine"):
            self.assess()
        self.history["suspendStartedAtUnixNs"] = 0
        with self.assertRaisesRegex(ValueError, "bracket"):
            self.assess()

    def test_missing_and_misattributed_application_attempts_are_incomplete(self):
        for frame in self.samples:
            frame["containers"] = []
        self.result["containers"] = {}
        self.assertIn("controller-window-sample-missing", self.assess()["reasons"])
        self.assertIn("restored-app-coverage-incomplete", self.assess()["reasons"])
        self.result["containers"]["app"] = {
            "kind": "app",
            "podUid": self.history["restoredPods"]["argocd-redis"][0],
            "containerName": "argocd-redis",
            "namespace": "wrong",
        }
        self.assertEqual(self.assess()["coveredRestoredContainers"], 0)
