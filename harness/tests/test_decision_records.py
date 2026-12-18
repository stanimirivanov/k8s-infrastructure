"""Protect current decision metadata and the registered planning interface."""

from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from unittest import TestCase

from harness.repository_policy import check_adrs

ROOT = Path(__file__).resolve().parents[2]


class DecisionRecords(TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.records = copytree(ROOT / "docs/decisions", self.root / "docs/decisions")

    def test_index_tracks_header_and_rejects_duplicate_rows(self) -> None:
        index = self.records / "README.md"
        text = index.read_text()
        row = next(line for line in text.splitlines() if line.startswith("| [0002]"))
        for replacement in (row.replace("Proposed", "Accepted"), row + "\n" + row):
            with self.subTest(replacement=replacement):
                index.write_text(text.replace(row, replacement))
                self.assertTrue(any("0002" in error for error in check_adrs(self.root)))

    def test_archived_signature_cannot_return_to_current_proposal(self) -> None:
        proposal = next(self.records.glob("0014-*.md"))
        current = proposal.read_text()
        self.assertIn("`just kind plan TARGET ENVIRONMENT`", current)
        self.assertEqual(check_adrs(self.root), [])
        for stale in ("just plan PROFILE INTENT", "just kind plan PROFILE INTENT"):
            with self.subTest(stale=stale):
                proposal.write_text(current + f"\nRun `{stale}`.\n")
                self.assertTrue(any("0014" in error for error in check_adrs(self.root)))
