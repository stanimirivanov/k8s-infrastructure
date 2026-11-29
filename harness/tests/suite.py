"""Load provider and harness tests into a single unittest run."""

from pathlib import Path
from unittest import TestLoader, TestSuite


def load_tests(loader: TestLoader, tests: TestSuite, pattern: str | None) -> TestSuite:
    """Preserve provider test imports and use qualified names for harness tests."""
    root = Path(__file__).resolve().parents[2]
    provider_tests = str(root / "tests")
    harness_tests = str(root / "harness" / "tests")
    pattern = pattern or "test*.py"
    tests.addTests(loader.discover(provider_tests, pattern, top_level_dir=provider_tests))
    tests.addTests(loader.discover(harness_tests, pattern, top_level_dir=str(root)))
    return tests
