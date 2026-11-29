"""Exercise the local pilot output boundary without a model download."""

import json
from unittest import TestCase

from harness.model_review import _finding


class LocalModelOutputTests(TestCase):
    def test_returns_only_evidence_from_the_reported_fixture_line(self) -> None:
        response = b'{"severity":"medium","line":2,"message":"Bound the command."} [end of text]'
        self.assertEqual(
            _finding(response, ["def run():", "    subprocess.run(command)"]),
            {
                "outcome": "finding",
                "severity": "medium",
                "line": 2,
                "message": "Bound the command.",
                "evidence": "    subprocess.run(command)",
            },
        )

    def test_requires_an_explicit_empty_finding(self) -> None:
        self.assertEqual(
            _finding(b'{"severity":"none","line":0,"message":""}', ["pass"]),
            {"outcome": "no-finding"},
        )

    def test_rejects_incomplete_or_unstructured_results(self) -> None:
        for line, severity, message in (
            (True, "low", "Example"),
            (3, "low", "Example"),
            (1, "unknown", "Example"),
            (1, "low", " "),
            (0, "none", "Unexpected message"),
        ):
            with self.subTest(line=line, severity=severity, message=message):
                record = json.dumps({"severity": severity, "line": line, "message": message})
                with self.assertRaises(ValueError):
                    _finding(record.encode(), ["pass"])
        with self.assertRaises(ValueError):
            _finding(b"x" * 4097, ["pass"])
