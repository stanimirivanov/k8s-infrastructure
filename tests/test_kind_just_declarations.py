"""Validate registered declarations without Just or a running cluster."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from jsonschema import Draft202012Validator
from markdown_it import MarkdownIt

REPO = Path(__file__).resolve().parents[1]
REGISTERED_LIFECYCLE = Path("clusters/local-kind/registered-kind")


SCHEMA = REPO / REGISTERED_LIFECYCLE / "declaration-v1.schema.json"


def declaration_examples():
    runbook = (REPO / "docs/registered-kind-targets.md").read_text(encoding="utf-8")
    examples = {}
    for token in MarkdownIt().parse(runbook):
        if token.type == "fence" and token.info == "json":
            value = json.loads(token.content)
            if "profile" in value:
                examples[value["profile"]] = value
    return examples


def invalid_declarations(examples):
    baseline = examples["kind-baseline"]
    checkout = examples["kind-perfeng-checkout"]
    recovery = examples["kind-recovery-qualification"]
    audit = recovery["audit"]
    for declaration, changes in (
        (
            baseline,
            (
                ({"profile": "unknown"}, "profile"),
                ({"schemaVersion": 2}, "$"),
                ({"$schema": "https://example.invalid/declaration"}, "$"),
                ({"disposable": "true"}, "disposable"),
                ({"clusterName": "Uppercase"}, "clusterName"),
                ({"clusterName": "a" * 50}, "clusterName"),
                ({"clusterName": "ends-with-"}, "clusterName"),
                ({"providerPin": "../outside.json"}, "providerPin"),
                ({"providerPin": 12}, "providerPin"),
                ({"httpsPort": 18455}, "$"),
            ),
        ),
        (
            checkout,
            (
                ({"disposable": False}, "disposable"),
                ({"clusterName": "perfeng-local"}, "clusterName"),
                ({"httpsPort": True}, "httpsPort"),
                ({"httpsPort": 18455.5}, "httpsPort"),
                ({"httpsPort": 10999}, "httpsPort"),
                ({"httpsPort": 30000}, "httpsPort"),
                ({"databaseCapability": 1}, "databaseCapability"),
                ({"metadataAudit": "true"}, "metadataAudit"),
                ({"clusterName": "wrong-audit-name", "metadataAudit": True}, "clusterName"),
                (
                    {"clusterName": "perfeng-checkout-439", "databaseCapability": True},
                    "clusterName",
                ),
            ),
        ),
        (
            recovery,
            (
                ({"consumer": "a"}, "consumer"),
                ({"consumer": "perfeng"}, "consumer"),
                ({"httpsPort": 65536}, "httpsPort"),
                ({"approvedTemplates": []}, "approvedTemplates"),
                ({"approvedTemplates": ["example-a"] * 2}, "approvedTemplates"),
                ({"approvedTemplates": ["provider-qualification-v1"]}, "approvedTemplates.0"),
                ({"audit": audit | {"metadataUsers": []}}, "audit.metadataUsers"),
                ({"audit": audit | {"metadataUsers": ["*"]}}, "audit.metadataUsers.0"),
                (
                    {"audit": audit | {"metadataUsers": ["system:anonymous"]}},
                    "audit.metadataUsers.0",
                ),
                (
                    {"audit": audit | {"metadataUsers": ["reviewed-owner"]}},
                    "audit.metadataUsers",
                ),
                ({"audit": audit | {"namespace": "kube-public"}}, "audit.namespace"),
                ({"audit": audit | {"additionalField": True}}, "audit"),
                (
                    {
                        "audit": audit
                        | {
                            "delegationClosure": True,
                            "namespace": recovery["consumer"] + "-apps",
                        }
                    },
                    "audit.namespace",
                ),
                (
                    {
                        "audit": audit
                        | {
                            "metadataUsers": [
                                *audit["metadataUsers"],
                                f"system:serviceaccount:{audit['jobCreatorNamespace']}:neutral-creator",
                            ]
                        }
                    },
                    "audit.metadataUsers",
                ),
            ),
        ),
    ):
        for change, field in changes:
            yield json.dumps(declaration | change), field
    yield (
        json.dumps({key: value for key, value in baseline.items() if key != "providerPin"}),
        "providerPin",
    )
    yield json.dumps(baseline) + "\n" + json.dumps(baseline), "$"
    yield "[ ]", "$"
    yield "", "$"
    yield '{"not-closed":', "$"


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
