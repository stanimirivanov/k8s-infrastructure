"""Exercise the refresh wire protocol and CLI verdicts without Linux identities."""

import io
import json
import socket
import unittest
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts.providers.local_kind.minimal_demo.delegation import refresh


class RefreshProtocolTests(unittest.TestCase):
    target = "neutral/sandbox"
    digest = "a" * 64
    current = {"version": 1, "target": target, "kubeSystemUid": "fixture-cluster-uid"}
    binding = {**current, "attemptDigest": digest}
    execution = {
        "verdict": "exited-nonzero",
        "reason": "job-terminal",
        "observedAt": "2026-12-01T22:00:00Z",
    }
    projection = {
        "verdict": "verified",
        "reason": "projection-verified",
        "observedAt": "2026-12-01T22:00:01Z",
    }
    running_execution = {
        "verdict": "in-progress",
        "reason": "job-running",
        "observedAt": "2026-12-01T22:00:00Z",
    }
    pending_projection = {
        "verdict": "unresolved",
        "reason": "projection-pending",
        "observedAt": None,
    }
    root = Path("/fixture")
    attempt_path = root / target / f"{digest}.json"
    current_path = root / target / "current.json"
    receipt_path = root / "receipt.json"

    def setUp(self):
        self.records = {
            self.current_path: json.dumps(self.current).encode(),
            self.attempt_path: json.dumps(
                {
                    **self.binding,
                    "operatorUid": 601,
                    "serviceUid": 602,
                    "socket": "/fixture/socket",
                    "receipt": "/fixture/receipt.json",
                }
            ).encode(),
        }

    def invoke(self, peer=None):
        stdout, stderr = io.StringIO(), io.StringIO()

        def read_published_bytes(path, _):
            try:
                return self.records[path]
            except KeyError as error:
                raise FileNotFoundError(path) from error

        # Substitute the protected file and connected-peer boundaries.
        # The distinct-UID fixture separately proves Linux enforcement.
        if peer is None:
            connect = patch.object(refresh, "_connect", side_effect=FileNotFoundError)
        else:
            connect = patch.object(refresh, "_connect", return_value=nullcontext(peer))
        with (
            patch.object(refresh, "HANDOFF_ROOT", self.root),
            patch.object(refresh.os, "getuid", return_value=601, create=True),
            patch.object(refresh.os, "geteuid", return_value=601, create=True),
            patch.object(refresh, "_read_protected", read_published_bytes),
            connect,
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            status = refresh.main([self.target, self.digest])
        return status, stdout.getvalue(), stderr.getvalue()

    def reply(self, **changes):
        return {
            **self.binding,
            "execution": self.execution,
            "projection": self.projection,
            "custody": "write-failed",
            **changes,
        }

    def publish_receipt(self, **changes):
        self.records[self.receipt_path] = json.dumps(
            {
                **self.binding,
                "execution": self.execution,
                "projection": self.projection,
                "withdrawnAt": None,
                **changes,
            }
        ).encode()

    def test_round_trip_binds_request_and_preserves_independent_verdicts(self):
        reply = self.reply()
        client, server = socket.socketpair()
        with client, server:
            server.settimeout(1)
            server.sendall(json.dumps(reply).encode() + b"\n")
            status, stdout, stderr = self.invoke(client)
            with server.makefile("rb") as stream:
                request = json.loads(stream.readline())
        self.assertEqual((status, stderr), (0, ""))
        self.assertEqual(json.loads(stdout), {**reply, "observation": "live"})
        budget = request.pop("budgetMs")
        self.assertIs(type(budget), int)
        self.assertGreater(budget, 0)
        self.assertLessEqual(budget, 14_000)
        self.assertEqual(request, self.binding)

    def test_live_reply_preserves_pending_projection_and_post_terminal_timeout(self):
        for execution, projection in (
            (self.running_execution, self.pending_projection),
            (
                self.execution,
                {
                    "verdict": "unresolved",
                    "reason": "projection-timeout",
                    "observedAt": "2026-12-01T22:00:01Z",
                },
            ),
        ):
            with self.subTest(reason=projection["reason"]):
                reply = self.reply(execution=execution, projection=projection, custody="recorded")
                client, server = socket.socketpair()
                with client, server:
                    server.sendall(json.dumps(reply).encode() + b"\n")
                    status, stdout, stderr = self.invoke(client)
                self.assertEqual((status, stderr), (0, ""))
                self.assertEqual(json.loads(stdout), {**reply, "observation": "live"})

    def test_refuses_invalid_or_mismatched_complete_reply_with_matching_receipt(self):
        self.publish_receipt()
        duplicate_field = json.dumps(self.reply())[:-1] + f', "attemptDigest": "{self.digest}"}}'
        invalid_replies = {
            "endpoint refusal": b'{"version":1,"refusal":"binding-mismatch"}',
            "different target": json.dumps(self.reply(target="other/sandbox")).encode(),
            "different cluster": json.dumps(self.reply(kubeSystemUid="replacement")).encode(),
            "different attempt": json.dumps(self.reply(attemptDigest="b" * 64)).encode(),
            "invalid verdict reason": json.dumps(
                self.reply(projection={**self.projection, "reason": "job-terminal"})
            ).encode(),
            "running reason with terminal verdict": json.dumps(
                self.reply(execution={**self.execution, "reason": "job-running"})
            ).encode(),
            "terminal reason with running verdict": json.dumps(
                self.reply(execution={**self.running_execution, "reason": "job-terminal"})
            ).encode(),
            "running without verified time": json.dumps(
                self.reply(execution={**self.running_execution, "observedAt": None})
            ).encode(),
            "pending reason with verified projection": json.dumps(
                self.reply(projection={**self.projection, "reason": "projection-pending"})
            ).encode(),
            "invalid custody": json.dumps(self.reply(custody="unverified")).encode(),
            "invalid observation time": json.dumps(
                self.reply(execution={**self.execution, "observedAt": "2026-02-31T22:00:00Z"})
            ).encode(),
            "duplicate field": duplicate_field.encode(),
            "invalid UTF-8": b"\xff",
            "oversized": b" " * 8193,
        }
        for label, reply in invalid_replies.items():
            with self.subTest(label=label):
                client, server = socket.socketpair()
                with client, server:
                    server.settimeout(1)
                    server.sendall(reply + b"\n")
                    status, stdout, stderr = self.invoke(client)
                self.assertEqual((status, stdout), (1, ""))
                self.assertIn("returned mismatched evidence", stderr)

    def test_unavailable_endpoint_leaves_only_matching_retained_execution_resolved(self):
        self.publish_receipt()
        status, stdout, stderr = self.invoke()
        self.assertEqual((status, stderr), (0, ""))
        unresolved = {
            "verdict": "unresolved",
            "reason": "endpoint-unavailable",
            "observedAt": None,
        }
        self.assertEqual(
            json.loads(stdout),
            {
                **self.binding,
                "execution": self.execution,
                "projection": unresolved,
                "observation": "unavailable",
            },
        )

        self.publish_receipt(attemptDigest="b" * 64)
        status, stdout, stderr = self.invoke()
        self.assertEqual((status, stderr), (0, ""))
        self.assertEqual(
            json.loads(stdout),
            {
                **self.binding,
                "execution": {**unresolved, "reason": "execution-evidence-unavailable"},
                "projection": unresolved,
                "observation": "unavailable",
            },
        )

    def test_withdrawal_ends_live_projection(self):
        withdrawn = "2026-12-01T22:02:00Z"
        self.publish_receipt(withdrawnAt=withdrawn)
        status, stdout, stderr = self.invoke()
        self.assertEqual((status, stderr), (0, ""))
        self.assertEqual(
            json.loads(stdout),
            {
                **self.binding,
                "execution": self.execution,
                "projection": {
                    "verdict": "unresolved",
                    "reason": "observation-withdrawn",
                    "observedAt": None,
                },
                "observation": "withdrawn",
                "withdrawnAt": withdrawn,
            },
        )

    def test_retained_running_execution_preserves_last_verified_time(self):
        self.publish_receipt(execution=self.running_execution, projection=self.pending_projection)
        status, stdout, stderr = self.invoke()
        self.assertEqual((status, stderr), (0, ""))
        self.assertEqual(
            json.loads(stdout),
            {
                **self.binding,
                "execution": self.running_execution,
                "projection": {
                    "verdict": "unresolved",
                    "reason": "endpoint-unavailable",
                    "observedAt": None,
                },
                "observation": "unavailable",
            },
        )

        self.publish_receipt(
            execution={**self.running_execution, "observedAt": None},
            projection=self.pending_projection,
        )
        status, stdout, stderr = self.invoke()
        self.assertEqual((status, stderr), (0, ""))
        self.assertEqual(
            json.loads(stdout)["execution"],
            {
                "verdict": "unresolved",
                "reason": "execution-evidence-unavailable",
                "observedAt": None,
            },
        )

    def test_missing_current_publication_refuses_matching_retained_execution(self):
        self.publish_receipt()
        self.records.pop(self.current_path)
        status, stdout, stderr = self.invoke()
        self.assertEqual((status, stdout), (1, ""))
        self.assertIn("Operations refresh handoff", stderr)
