"""Replay fixed operator inputs against production entry points without live authority."""

import argparse
from importlib import import_module
from pathlib import Path
from unittest.mock import patch

import pytest

from harness.tests.operator_parsers import MODULES, parser_for

TARGET = "--consumer fixture --docker-context default --state-root /fixture --https-port 18443"
CASES = {
    "argocd": "bootstrap",
    "consumer_capacity": f"apply {TARGET} --profile isolated-local",
    "consumer_transition": f"apply {TARGET} --confirm-quiesced fixture-local",
    "consumer_transition_drill": f"interrupt {TARGET} --checkpoint control-plane-cap --confirm-quiesced fixture-local",
    "delegated_argo": f"remove {TARGET} --profile isolated-local --delegation policy --confirm-remove fixture-local/argo",
    "host_admission_cli": "observe --request request",
    "iac_pilot": "preflight --profile pilot",
    "local_kind": "down --confirm-delete perfeng-local",
    "minimal_argo": f"install {TARGET} --delegation policy --confirm-target fixture-local",
    "minimal_bootstrap": f"down {TARGET} --confirm-delete fixture-local",
    "minimal_delegation": f"configure {TARGET} --confirm-target fixture-local",
    "resource_metrics": "enable-serving --confirm perfeng-local",
    "resource_peaks": f"collect {TARGET} --confirm-target fixture-local",
    "workflows": "bootstrap",
}


@pytest.mark.parametrize("name", CASES)
def test_checkout_execution_requires_one_full_flag(name: str) -> None:
    parser = parser_for(f"scripts.{name}")
    argv = CASES[name].split()
    assert parser.parse_args(argv).execute is False
    assert parser.parse_args([*argv, "--execute"]).execute is True
    for extra in (["--exe"], ["--execute", "--execute"], ["--execute=yes"]):
        with pytest.raises(SystemExit) as refusal:
            parser.parse_args([*argv, *extra])
        assert refusal.value.code == 2


def test_checkout_matrix_covers_the_remaining_operators() -> None:
    assert {f"scripts.{name}" for name in CASES} == MODULES - {
        "scripts.consumer_kind",
        "scripts.database",
        "scripts.network",
    }


@pytest.mark.parametrize("name", CASES)
def test_invalid_checkout_requests_stop_before_effects(name: str) -> None:
    entry = import_module(f"scripts.{name}").main
    argv = CASES[name].split()
    selector = argv[1:3] or ["--state-root", "/fixture"]
    repeated = [*selector, f"{selector[0]}={selector[1]}"]
    trap = AssertionError("unexpected tool, lock or state access")
    with (
        patch("subprocess.Popen", side_effect=trap),
        patch("fcntl.flock", side_effect=trap),
        patch("os.open", side_effect=trap),
        patch.object(Path, "open", side_effect=trap),
        patch.object(Path, "mkdir", side_effect=trap),
    ):
        for suffix in (["--exec"], ["--execute", "--execute"], ["--execute=1"], repeated):
            with pytest.raises(SystemExit) as refusal:
                entry([*argv, *suffix])
            assert refusal.value.code == 2


def test_rehearsal_selection_preserves_the_execution_namespace() -> None:
    from src.k8s_infrastructure_provider.cli import rehearsal

    assert rehearsal.parse_legacy(
        ["bootstrap", "--execute", "--expected-cluster-uid=saved"]
    ) == argparse.Namespace(
        action="bootstrap",
        execute=True,
        profile="pilot",
        plan_sha256=None,
        expected_cluster_uid="saved",
    )


def test_append_fields_keep_input_order_before_preparation_checks() -> None:
    parser = parser_for("scripts.minimal_bootstrap")
    args = parser.parse_args(
        [
            "prepare",
            "--selection=a",
            "--selection",
            "b",
            "--provider-checkout",
            "c",
            "--provider-checkout=d",
        ]
    )
    assert args.selection == [Path("a"), Path("b")]
    assert args.provider_checkout == [Path("c"), Path("d")]


@pytest.mark.parametrize(
    ("name", "option", "first", "second"),
    [
        ("argocd", "--expected-cluster-uid", "saved", "different"),
        ("consumer_capacity", "--consumer", "fixture", "other"),
        ("consumer_transition", "--confirm-quiesced", "fixture-local", "foreign"),
        ("consumer_transition_drill", "--checkpoint", "control-plane-cap", "owner-commit"),
        ("delegated_argo", "--confirm-remove", "fixture-local/argo", "other/argo"),
        ("host_admission_cli", "--request", "request", "second"),
        ("iac_pilot", "--profile", "pilot", "pilot"),
        ("local_kind", "--confirm-delete", "perfeng-local", "other"),
        ("minimal_argo", "--confirm-target", "fixture-local", "other"),
        ("minimal_bootstrap", "--confirm-delete", "fixture-local", "other"),
        ("minimal_delegation", "--confirm-target", "fixture-local", "other"),
        ("resource_metrics", "--confirm", "perfeng-local", "other"),
        ("resource_peaks", "--interval-seconds", "3", "3"),
        ("workflows", "--state-root", "/fixture", "/another"),
    ],
)
def test_singleton_values_cannot_be_overridden(name, option, first, second) -> None:
    parser = parser_for(f"scripts.{name}")
    argv = CASES[name].split()
    if option not in argv:
        argv.extend([option, first])
    parser.parse_args(argv)
    with pytest.raises(SystemExit) as refusal:
        parser.parse_args([*argv, f"{option}={second}"])
    assert refusal.value.code == 2


@pytest.mark.parametrize(
    ("name", "action", "flag"),
    [
        ("local_kind", "ensure", "--confirm-delete"),
        ("consumer_transition", "inspect", "--confirm-quiesced"),
        ("consumer_transition_drill", "preview", "--confirm-quiesced"),
        ("delegated_argo", "apply", "--confirm-remove"),
        ("minimal_bootstrap", "create", "--confirm-delete"),
        ("minimal_delegation", "job", "--confirm-target"),
        ("resource_metrics", "inspect", "--confirm"),
    ],
)
def test_confirmation_is_bound_to_the_action(name, action, flag) -> None:
    parser = parser_for(f"scripts.{name}")
    argv = CASES[name].split()
    assert flag in argv
    with pytest.raises(SystemExit) as refusal:
        parser.parse_args([action, *argv[1:], "--execute"])
    assert refusal.value.code == 2


@pytest.mark.parametrize("option", ["--state-root=", "--consumer=", "--https-port="])
def test_empty_selection_is_refused(option: str) -> None:
    with pytest.raises(SystemExit) as refusal:
        parser_for("scripts.minimal_bootstrap").parse_args(["create", option])
    assert refusal.value.code == 2
