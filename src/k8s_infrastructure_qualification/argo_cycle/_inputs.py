"""Bind the coordinator to the selected provider without importing another installation."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    import subprocess

    from k8s_infrastructure_provider.image_staging import Staging, compat
    from k8s_infrastructure_provider.isolated import Target

type Document = dict[str, Any]
type Progress = Callable[[], None]


class Runtime(Protocol):
    """Preserve exception identities and process supervision from the selected tree."""

    @property
    def IdentityMismatch(self) -> type[ValueError]:
        """Return the selected provider's identity error."""

    @property
    def Failure(self) -> Callable[[Document], ValueError]:
        """Construct sanitized failure evidence."""

    def evidence(self, error: BaseException, phase: str, category: str) -> Document:
        """Classify the failure without copying child output."""

    def terminate(self, process: subprocess.Popen[bytes]) -> None:
        """Reap an owned process group within its deadline."""

    def checked_output(
        self, command: list[str], cwd: Path, *, env: dict[str, str], timeout: int, limit: int
    ) -> bytes:
        """Run the bounded artifact probe."""


class Preparation(Protocol):
    DIGEST: re.Pattern[str]

    def git_output(self, checkout: Path, args: list[str], *, limit: int = ...) -> bytes:
        """Read the selected Git tree without ambient Git configuration."""

    def reviewed_checkout(self, checkout: Path, selection: Document) -> None:
        """Verify the detached revision before invoking its commands."""

    def private_json(self, path: Path, *, limit: int = ...) -> Document:
        """Decode a bounded private receipt."""

    def verify_directory(self, path: Path, expected: os.stat_result) -> None:
        """Check the original directory identity."""


class Images(Protocol):
    UID: re.Pattern[str]

    def receipt_object(self, value: object) -> Document:
        """Require a JSON object."""

    def private_directory(self, path: Path) -> os.stat_result:
        """Open a verified private directory."""

    def prepared_attempt(self, path: Path) -> compat.Attempt:
        """Recover the target from its original preparation."""

    def stage_binding(
        self,
        selected: compat.Attempt,
        phase: str,
        images: dict[str, list[str]],
        staging_artifact: str,
    ) -> Document:
        """Reconstruct the original staging identity."""

    def verify_live(self, attempt: compat.Attempt, expected_uids: Document) -> dict[str, str]:
        """Compare current node UIDs with the staged set."""


class Peaks(Protocol):
    SCHEMA: str
    SECOND: int
    MAX_RECEIPT_BYTES: int
    RECEIPT_SETUP_TIMEOUT: int

    @property
    def RECEIPT_FINAL_TIMEOUT(self) -> int:
        """Return the collector's final receipt budget."""

    IDENTITY_TIMEOUT: int
    SAMPLING_GRACE: int

    def check_window(self, duration: int, interval: int) -> None:
        """Enforce the producer's cadence and sample count limits."""

    def preparation_account(  # noqa: PLR0913  Mirror the shared peak storage contract.
        self,
        directory: Path,
        parent: int,
        request: Document,
        host_id: str,
        cold: Document,
        *,
        additional_bytes: int,
    ) -> Document:
        """Reserve space for both producer and coordinator files."""


@dataclass(frozen=True)
class Inputs:
    """Use one checkout's callbacks for preview, execution and recovery."""

    staging: Staging
    preparation: Preparation
    images: Images
    peaks: Peaks
    runtime: Runtime
    digest: Callable[[object], str]
    target: Callable[[str, str, Path, str, int], Target]
    profile: str
    delegation_digest: Callable[[Path, Target], str]
    receipt_path: Callable[[Target], Path]
    schema: str
    deadline: Callable[[int], AbstractContextManager[None]]

    @property
    def opening_limit(self) -> int:
        return 2 * self.peaks.RECEIPT_SETUP_TIMEOUT + self.peaks.IDENTITY_TIMEOUT

    @property
    def closing_limit(self) -> int:
        return (
            self.peaks.SAMPLING_GRACE
            + self.peaks.IDENTITY_TIMEOUT
            + 2 * self.peaks.RECEIPT_FINAL_TIMEOUT
        )
