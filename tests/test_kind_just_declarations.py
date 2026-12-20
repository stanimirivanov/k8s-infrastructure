"""Validate registered declarations without Just or a running cluster."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from jsonschema import Draft202012Validator

from tests.fixtures.kind_just_declarations import (
    REPO,
    SCHEMA,
    declaration_examples,
    invalid_declarations,
)


class RegisteredDeclarationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.examples = declaration_examples()

    def validate(self, source: str):
        return subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                "import sys,runpy; sys.path.insert(0,sys.argv[1]); runpy.run_module('src.k8s_infrastructure_provider.registered',run_name='__main__')",
                str(REPO),
                "validate",
                str(SCHEMA),
            ],
            input=source,
            capture_output=True,
            encoding="utf-8",
            timeout=10,
            check=False,
        )

    def test_api_returns_original_bytes_including_bom_and_whitespace(self):
        from src.k8s_infrastructure_provider.declarations import validate_declaration

        for declaration in self.examples.values():
            source = b"\xef\xbb\xbf \n" + json.dumps(declaration, indent=2).encode() + b"\r\n"
            self.assertEqual(validate_declaration(source, schema=SCHEMA), source)

    def test_external_reference_is_refused_without_network_access(self):
        from src.k8s_infrastructure_provider.declarations import (
            DeclarationError,
            validate_declaration,
        )

        with TemporaryDirectory() as directory:
            schema = Path(directory) / "schema.json"
            schema.write_text('{"$ref":"https://example.invalid/schema"}')
            with (
                patch("socket.getaddrinfo", side_effect=AssertionError("unexpected DNS")),
                self.assertRaisesRegex(DeclarationError, "invalid reference"),
            ):
                validate_declaration(b"{}", schema=schema)

    def test_examples_conform_to_the_published_schema_and_launcher_worker(self):
        schema = json.loads(SCHEMA.read_bytes())
        Draft202012Validator.check_schema(schema)
        self.assertEqual(
            self.examples.keys(),
            {"kind-baseline", "kind-perfeng-checkout", "kind-recovery-qualification"},
        )
        for profile, declaration in self.examples.items():
            with self.subTest(profile=profile):
                source = json.dumps(declaration)
                result = self.validate(source)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, source, ""))

    def test_declaration_refusals_identify_the_field(self):
        for source, field in invalid_declarations(self.examples):
            with self.subTest(source=source):
                result = self.validate(source)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "")
                self.assertIn(f"Invalid declaration at {field}:", result.stderr)
