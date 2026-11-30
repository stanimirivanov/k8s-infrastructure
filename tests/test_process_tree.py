"""Verify deadlines and bounded cleanup of owned subprocess groups."""

import signal
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock, patch

from scripts import process_tree
from scripts.local_kind import CommandFailure, run
from scripts.runtime import diagnostics, processes


class ProcessTreeTests(unittest.TestCase):
    def test_timeout_stops_owned_descendant_holding_inherited_pipes(self):
        # No external process, target, credentials or infrastructure is involved.
        script = "import subprocess,sys,time; subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); time.sleep(60)"
        started = time.monotonic()
        with self.assertRaisesRegex(CommandFailure, "timed out") as caught:
            run([sys.executable, "-c", script], timeout=1)
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(
            diagnostics.evidence(caught.exception, "launch"),
            {"category": "timeout", "phase": "launch", "timedOut": True},
        )

    def test_cleanup_targets_only_the_owned_group_and_bounds_output_drain(self):
        self.assertIs(process_tree, processes)
        process = Mock(spec=subprocess.Popen, pid=42)
        process.poll.return_value = -signal.SIGKILL
        process.communicate.side_effect = subprocess.TimeoutExpired(
            ["command", "private-argument"], 5, output=b"private-output", stderr=b"private-error"
        )
        with (
            patch("os.killpg") as kill_group,
            self.assertRaisesRegex(
                ValueError,
                "^Owned subprocess output drain timed out; inspect retained child state$",
            ),
        ):
            processes.terminate(process)

        kill_group.assert_called_once_with(process.pid, signal.SIGKILL)
        process.communicate.assert_called_once_with(timeout=5)
        self.assertEqual((process.stdin, process.stdout, process.stderr), (None, None, None))
