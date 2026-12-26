"""Review public action effects without authorizing or touching managed resources."""

import json
from unittest.mock import patch

import pytest

from scripts import consumer_kind, database, network

COMMANDS = {"isolated": consumer_kind.main, "network": network.main, "database": database.main}


def arguments(root, profile="isolated-network-local", consumer="sandbox"):
    return [
        "--profile",
        profile,
        "--consumer",
        consumer,
        "--docker-context",
        "default",
        "--state-root",
        str(root),
        "--https-port",
        "18443",
    ]


@pytest.mark.parametrize(
    ("command", "action", "expected"),
    [
        (
            "isolated",
            "up",
            ("owner.json", "kind.yaml", "kubeconfig", "kubelet", "Cilium", "Gateway"),
        ),
        ("isolated", "ensure", ("absent", "Cilium", "Gateway", "verify")),
        ("isolated", "health", ("readiness", "no desired-state mutation")),
        ("isolated", "handoff", ("readiness", "no desired-state mutation")),
        ("isolated", "down", ("delete", "node-local data")),
        ("network", "apply", ("partial", "Cilium", "Gateway", "owner")),
        ("network", "health", ("read", "readiness", "no desired-state mutation")),
        ("network", "handoff", ("read", "readiness", "no desired-state mutation")),
        ("network", "qualify", ("neutral", "policies", "TLS", "retained")),
        ("network", "remove", ("delete", "node-local data")),
        ("database", "apply", ("cert-manager", "CloudNativePG", "Barman", "local-retained")),
        ("database", "health", ("read", "readiness", "no desired-state mutation")),
        ("database", "handoff", ("read", "readiness", "no desired-state mutation")),
        ("database", "qualify", ("neutral", "Pod", "Deployment", "PVC", "disruptive")),
    ],
)
def test_action_effects(tmp_path, capsys, command, action, expected):
    with patch("subprocess.Popen", side_effect=AssertionError("preview native access")):
        assert COMMANDS[command]([action, *arguments(tmp_path)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["cluster"] == "sandbox-local"
    assert report["profile"] == "isolated-network-local"
    assert report["action"] == action
    assert report["execution"] == "not-performed"
    assert all(term in report["mutations"] for term in expected)
    assert "--execute" in report["approval"]
    if command == "isolated":
        assert f"scripts.consumer_kind {action}" in report["approval"]
        if action in {"up", "ensure"}:
            assert "download" in report["mutations"]
            assert "staged release" in report["mutations"]
    if action in {"down", "remove"}:
        assert "--confirm-delete sandbox-local" in report["approval"]
    details = "kindConfiguration" if command == "isolated" else "assets"
    assert list(report).index("approval") < list(report).index(details)
    assert list(tmp_path.iterdir()) == []


def test_database_delegation_effects_and_neutral_refusal(tmp_path, capsys):
    delegation = tmp_path / "delegation.json"
    delegation.write_text(
        json.dumps(
            {
                "consumer": "sandbox",
                "workloadNamespaces": ["sandbox-db"],
                "approvedTemplates": ["release"],
                "databaseNamespaces": ["sandbox-db"],
            }
        )
    )
    args = [*arguments(tmp_path), "--delegation", str(delegation)]
    with patch("subprocess.Popen", side_effect=AssertionError("preview native access")):
        assert database.main(["apply", *args]) == 0
        report = json.loads(capsys.readouterr().out)
        assert report["databaseNamespaces"] == ["sandbox-db"]
        assert "Configure quotas and native admission" in report["mutations"]
        assert database.main(["health", *args]) == 0
        report = json.loads(capsys.readouterr().out)
        assert "Observe quotas and native admission" in report["mutations"]
        assert database.main(["qualify", *args]) == 1
    assert "Neutral qualification" in capsys.readouterr().out
    assert list(tmp_path.iterdir()) == [delegation]


@pytest.mark.parametrize("command", ["network", "database"])
def test_minimal_preview_requires_original_admission(tmp_path, capsys, command):
    with patch("subprocess.Popen", side_effect=AssertionError("preview native access")):
        assert (
            COMMANDS[command](["qualify", *arguments(tmp_path, "minimal-demo", "qual-sandbox")])
            == 0
        )
    report = json.loads(capsys.readouterr().out)
    assert report["execution"] == "not-performed"
    assert "receipt" in report["mutations"]
    assert all(flag in report["approval"] for flag in ("--execute", "--request", "--host-id"))
    if command == "network":
        assert all(
            host in report["mutations"]
            for host in ("raw.githubusercontent.com", "registry-1.docker.io")
        )
        assert "host-side HTTPS" in report["mutations"]
        assert "pre-staged images" in report["mutations"]
    else:
        for field in ("mutations", "qualification"):
            assert all(
                term in report[field]
                for term in (
                    "host-side HTTPS",
                    "networking assets",
                    "pre-staged images",
                    "recovery Certificate",
                    "ValidatingWebhookConfiguration",
                    "cluster-scoped",
                )
            )
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(("command", "action"), [("isolated", "down"), ("network", "remove")])
def test_removal_requires_exact_confirmation(tmp_path, command, action):
    with patch("subprocess.Popen", side_effect=AssertionError("unapproved native access")):
        for options in ([], ["--confirm-delete", "other-local"]):
            with pytest.raises(SystemExit) as refused:
                COMMANDS[command]([action, *arguments(tmp_path), "--execute", *options])
            assert refused.value.code == 2
    assert list(tmp_path.iterdir()) == []
