"""Load provider tests, harness tests, and docstring examples."""

from doctest import DocTestSuite
from pathlib import Path
from unittest import TestLoader, TestSuite

from harness import check_docs


def load_tests(loader: TestLoader, tests: TestSuite, pattern: str | None) -> TestSuite:
    """Combine native test discovery and explicit doctests.

    Keep provider test imports relative to their test directory and
    qualify harness test imports from the checkout root.
    """
    root = Path(__file__).resolve().parents[2]
    provider_tests = str(root / "tests")
    harness_tests = str(root / "harness" / "tests")
    pattern = pattern or "test*.py"
    tests.addTests(loader.discover(provider_tests, pattern, top_level_dir=provider_tests))
    tests.addTests(loader.discover(harness_tests, pattern, top_level_dir=str(root)))
    tests.addTests(DocTestSuite(check_docs))
    return tests
