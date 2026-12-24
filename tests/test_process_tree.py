"""Verify deadlines and bounded cleanup of owned subprocess groups."""

import fcntl
import os
import select
import signal
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock, patch

import pytest

from scripts import process_tree
from scripts.local_kind import CommandFailure, run
from scripts.runtime import diagnostics, processes
from tests.fixtures.command_io import child as io_child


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
        process = Mock(spec=subprocess.Popen, pid=42, stdout=Mock(), stderr=Mock(), stdin=Mock())
        process.poll.return_value = -signal.SIGKILL
        process.wait.side_effect = subprocess.TimeoutExpired(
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
        process.wait.assert_called_once_with(timeout=5)
        process.communicate.assert_not_called()
        for pipe in (process.stdout, process.stderr, process.stdin):
            pipe.close.assert_called_once_with()


def test_output_budgets_are_independent_and_inclusive(capsys):
    for fd, limit, stream in ((1, 16 * 1024**2, "stdout"), (2, 256 * 1024, "stderr")):

        def emit(size, fd=fd):
            script = f"import os; os.write({fd}, b'X'*{size})"
            return run([sys.executable, "-I", "-c", script], isolated_environment={}, timeout=5)

        assert emit(0) == ""
        assert emit(limit) == ("X" * limit if fd == 1 else "")
        capsys.readouterr()
        with pytest.raises(CommandFailure, match=f"{stream}.*inspect") as caught:
            emit(limit + 1)
        captured = capsys.readouterr()
        assert not captured.err
        assert "Completed" not in captured.out
        assert "XXX" not in captured.out + str(caught.value)
        assert diagnostics.evidence(caught.value, "read") == {
            "category": "dependency-failure",
            "phase": "read",
            "exitCode": None,
        }


@pytest.mark.parametrize("mode", ["busy", "idle", "closed", "orphan"])
def test_cancellation_releases_only_the_inherited_lock(mode, tmp_path, capsys):
    marker = tmp_path / "ready"
    lock = tmp_path / "lock"
    stop = Event()
    with (
        lock.open("w") as owner,
        lock.open() as contender,
        subprocess.Popen(
            [sys.executable, "-I", "-c", "import time; time.sleep(12)"], env={}
        ) as other,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        fcntl.flock(owner, fcntl.LOCK_EX)
        result = pool.submit(
            run,
            io_child(mode, str(marker)),
            timeout=6,
            hold_lock=owner.fileno(),
            cancelled=stop,
            isolated_environment={},
        )
        try:
            _cancel_after_lock_transfer(result, marker, owner, contender, stop)
            assert other.poll() is None
            captured = capsys.readouterr()
            assert not captured.err
            assert "private-" not in captured.out and "Completed" not in captured.out
        finally:
            stop.set()
            other.kill()


def _cancel_after_lock_transfer(result, marker, owner, contender, stop):
    until = time.monotonic() + 3
    while not marker.exists() or not marker.read_text():
        assert time.monotonic() < until and not result.done()
        time.sleep(0.01)
    owner.close()
    with pytest.raises(BlockingIOError):
        fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
    pid = os.pidfd_open(int(marker.read_text()))
    try:
        stop.set()
        with pytest.raises(KeyboardInterrupt):
            result.result(timeout=3)
        assert select.select([pid], [], [], 1)[0]
    finally:
        os.close(pid)
    until = time.monotonic() + 1
    while True:
        try:
            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            assert time.monotonic() < until
            time.sleep(0.01)


def test_termination_closes_pipes_before_context_exit():
    with subprocess.Popen(
        [sys.executable, "-I", "-c", "import time; time.sleep(5)"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={},
        start_new_session=True,
    ) as process:
        processes.terminate(process)
        assert all(
            pipe is not None and pipe.closed
            for pipe in (process.stdin, process.stdout, process.stderr)
        )
