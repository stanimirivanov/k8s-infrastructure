"""Shared kind just declarations inputs for provider and installation checks."""

import json
from pathlib import Path

from markdown_it import MarkdownIt

REPO = Path(__file__).resolve().parents[2]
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
    yield '{"profile":"other",' + json.dumps(baseline)[1:], "$"
    yield json.dumps(recovery).replace('"audit": {', r'"audit": {"\u006eamespace":"other",'), "$"
