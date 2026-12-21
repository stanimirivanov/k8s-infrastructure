"""Simulate one peak collector and a journal-writing native provider."""

import contextlib
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from scripts import minimal_argo
from scripts.capabilities.host_admission.policy import digest
from scripts.providers.local_kind.minimal_demo import bootstrap


class CycleProvider:
    """Produce native-shaped evidence at the provider process boundary."""

    def __init__(self, case, staged, original):
        self.case = case
        self.staged = staged
        self.cold = json.loads(bootstrap.artifact_path(staged.target, "bootstrap.json").read_text())
        self.admission = json.loads((staged.attempt / "admission.json").read_text())
        self.target = staged.target
        self.original = original
        self.clock = 100000
        self.start = self.clock
        self.duration = 600
        self.interval = 10
        self.count = 0
        self.collection = "40000000-0000-0000-0000-000000000001"
        self.commands = []
        self.approvals = []
        self.mode = "qualified"
        self.stopped = False
        self.peak = None
        self.completed = False

    def time_ns(self):
        return self.clock * 10**9

    def monotonic(self):
        return self.clock

    def sleep(self, seconds):
        self.clock += max(1, int(seconds))

    def write(self, kind, **record):
        assert self.peak is not None
        with self.peak.open("a", encoding="utf-8") as handle:
            self.peak.chmod(0o600)
            handle.write(
                json.dumps(
                    {
                        "schema": "resource-peaks.v1",
                        "target": self.target.name,
                        "profile": self.target.profile,
                        "installedAcceptance": False,
                        "collectionId": self.collection,
                        "record": kind,
                        **record,
                    }
                )
                + "\n"
            )

    def poll(self):
        if self.mode == "no-samples":
            self.sleep(300)
            return None
        if self.mode == "early":
            return 1, {"failure": {"category": "timeout"}}
        if self.mode == "reordered":
            self.count = 1
            self.clock += self.interval
        while (
            self.count
            <= (self.clock - self.start) // self.interval
            <= self.duration // self.interval
        ):
            if self.mode == "incomplete" and self.count == self.duration // self.interval:
                break
            elapsed = self.count * self.interval * 10**9
            self.write(
                "sample", index=self.count, startedElapsedNs=elapsed, finishedElapsedNs=elapsed
            )
            self.count += 1
        if self.clock - self.start >= self.duration:
            state = "incomplete"
            if not self.completed:
                self.write(
                    "result",
                    state=state,
                    sampleCount=self.count,
                    windowEndElapsedNs=(self.count - 1) * self.interval * 10**9,
                )
                self.completed = True
            return 1, {"state": state, "collectionId": self.collection, "sampleCount": self.count}
        return None

    @contextlib.contextmanager
    def launch(self, worker, module, args, timeout, *, guard=None):
        self.case.assertEqual(worker.artifact, self.staged.selection["artifactDigest"])
        self.case.assertEqual(args[args.index("--confirm-target") + 1], self.target.name)
        action = args[0]
        self.commands.append(action)
        if module == "resource_peaks":
            self.case.assertEqual(action, "collect")
            self.case.assertEqual(
                args[args.index("--request") + 1],
                str(self.staged.attempt / "admission-request.json"),
            )
            self.peak = Path(args[args.index("--receipt") + 1])
            self.write("start", createdAtUnixNs=self.time_ns())
            self.write(
                "window",
                **{
                    "windowStartUnixNs": self.time_ns(),
                    "requestedDurationSeconds": self.duration,
                    "intervalSeconds": self.interval,
                    "artifactDigest": worker.artifact,
                    "provider": self.cold["sourceProvenance"],
                    "requestDigest": self.admission["requestDigest"],
                    "bootstrapReceiptDigest": digest(self.cold),
                    "hostId": self.staged.selection["hostId"],
                    "ownerNonce": self.staged.owner["nonce"],
                    "incarnation": self.staged.owner["incarnation"],
                    "nodes": self.cold["kernelEvidence"],
                },
            )
            try:
                yield self
            finally:
                self.stopped = True
            return

        yield from self.operation(action, guard)

    def operation(self, action, guard):
        path = minimal_argo.receipt_path(self.target)
        current = json.loads(path.read_text(encoding="utf-8"))
        assert guard is not None
        self.case.assertEqual(guard["lifecycleDigest"], digest(current))
        if action in {"suspend", "resume"}:
            self.case.assertGreater(self.count, 0)
            self.case.assertEqual(self.approvals[-1]["action"], action)
            self.sleep(1)
            started = self.time_ns()
            self.sleep(1)
            history = {} if action == "suspend" else current["history"]
            current["history"] = {**history, f"{action}StartedAtUnixNs": started}
            if self.mode == "interruption" and action == "suspend":
                current["phase"] = "suspending"
                self.staged.write(path, current)
                yield SimpleNamespace(poll=lambda: (1, {"failure": {"category": "timeout"}}))
                return
            current["history"][f"{action}CompletedAtUnixNs"] = self.time_ns()
            current["phase"] = "suspended" if action == "suspend" else "running"
            self.staged.write(path, current)
        running = current["phase"] == "running"
        outcome = {
            "target": self.target.name,
            "incarnation": current["incarnation"],
            "phase": current["phase"],
            "installedAcceptance": False,
            "workflowAdmission": "open" if running else "closed",
            "controllers": {
                "argo-server": {
                    "observed": True,
                    "replicas": int(running),
                    "pods": ["pod"] if running else [],
                }
            },
        }
        if action == "qualify":
            self.proof(current, outcome)
        yield SimpleNamespace(poll=lambda: self.response(action, outcome, path, current))

    def proof(self, current, outcome):
        self.case.assertTrue(self.completed)
        name = f"{self.target.name}.argo-qualification.{self.collection}.json"
        outcome.update(phase="qualified", reasons=[], qualificationEvidence=name)
        assert self.peak is not None
        peak = hashlib.sha256(self.peak.read_bytes()).hexdigest()
        if self.mode == "mismatched-qualification":
            peak = "0" * 64
        self.staged.write(
            self.target.directory / name,
            {
                **outcome,
                "lifecycleReceiptDigest": digest(current),
                "peakReceiptDigest": f"sha256:{peak}",
            },
        )

    def response(self, action, outcome, path, current):
        match action, self.mode:
            case "status", "wrong-target":
                outcome["target"] = "unrelated"
            case "status", "not-ready":
                outcome["controllers"] = {}
            case "suspend", "wrong-phase":
                outcome["phase"] = "running"
            case "suspend", "bad-history":
                self.staged.write(path, current | {"history": {}})
            case "qualify", _:
                return self.qualification_result(outcome, path, current)
            case "status", "lost-before":
                path.unlink()
                return 2, {}
        return 0, outcome

    def interrupt(self, document):
        match self.mode, document.get("step"):
            case "checkpoint-interruption", "suspend-status":
                raise KeyboardInterrupt
            case "slow-checkpoint", "suspend":
                self.sleep(450)
            case "replaced-peak", "qualify":
                peak = self.target.directory / document["peakReceipt"]
                replacement = peak.with_suffix(".copy")
                replacement.write_bytes(peak.read_bytes())
                replacement.chmod(0o600)
                replacement.replace(peak)
            case _:
                return False
        return True

    def approve(self, inputs, descriptor, prompt, timeout, progress):
        progress()
        self.approvals.append(prompt)
        if self.mode == "cancelled" and prompt["action"] == "resume":
            raise KeyboardInterrupt

    def qualification_result(self, outcome, path, current):
        match self.mode:
            case "failed-exit":
                return 1, outcome
            case "missing-proof":
                outcome.pop("qualificationEvidence")
            case "wrong-proof":
                outcome["qualificationEvidence"] = "unrelated"
            case "changed-after":
                self.staged.write(path, current | {"phase": "changed"})
            case "lost-after":
                self.staged.write(path, current | {"installation": "another"})
        return 0, outcome
