if __name__ == "__main__":
    import importlib
    import json
    import sys
    from pathlib import Path

    from k8s_infrastructure_provider import assets
    from k8s_infrastructure_provider.assets import DownloadError, Failure
    from k8s_infrastructure_provider.declarations import DeclarationError, validate_declaration

    try:
        validate_declaration(b"{}", schema=Path("schema.json"))
    except DeclarationError as exc:
        assert (
            str(exc)
            == "Declaration validator unavailable. Run make bootstrap in the provider checkout."
        )
    else:
        raise AssertionError("core wheel unexpectedly validated without its optional dependencies")

    from k8s_infrastructure_provider import host_admission

    try:
        host_admission.validate({})
    except host_admission.Refusal as error:
        assert error.code == "missing-prerequisite"
    else:
        raise AssertionError("Admission without its local validator was accepted")
    from unittest.mock import Mock

    from k8s_infrastructure_provider.resource_metrics import Metrics

    kind = Mock(NAME="perfeng-local", CONTEXT="kind-perfeng-local")
    metrics = Metrics(Path.cwd(), kind)
    assert metrics.main(["health"]) == 0
    assert metrics.main(["health", "--execute"]) == 1
    assert not kind.method_calls

    for package in sys.argv[1:]:
        module = importlib.import_module(package)
        assert module.__all__, package
        for name in module.__all__:
            assert not name.startswith("_") and hasattr(module, name), (package, name)

    from k8s_infrastructure_qualification.network import tls

    try:
        tls.fixture_certificate("neutral", "neutral.localhost")
    except ValueError as exc:
        assert "make bootstrap" in str(exc)
    else:
        raise AssertionError("Unexpected TLS dependency in core wheel")
    cases = json.loads(Path("assets.json").read_text())
    network, database, argo, workflows = cases["inputs"]
    cnpg = json.loads(Path("database.json").read_text())["assets"]["cnpg"]
    try:
        assets.verify_publisher_pin(cnpg)
    except DownloadError as error:
        assert error.failure is Failure.VERIFIER
    else:
        raise AssertionError("Minimal wheel silently accepted a missing verifier")
    from unittest.mock import patch

    pins = network["cilium"], network["gateway"], network["ciliumCRDs"]
    with patch("subprocess.Popen", side_effect=AssertionError("premature worker launch")):
        assets.validate_network_pins(*pins)
        for pin in (pins[0], pins[1], pins[2][-1]):
            pin["signature"] = "undeclared.sig"
            for operation in (assets.validate_network_pins, assets.network_assets):
                try:
                    operation(*pins)
                except DownloadError as error:
                    assert error.failure is Failure.PIN
                else:
                    raise AssertionError("Installed API accepted unsupported network pin fields")
            del pin["signature"]
    invalid = cases["invalidDatabase"]
    for operation in (
        lambda: assets.parse_database_asset(b"---", invalid),
        lambda: assets.database_assets({"barman": invalid}, database["images"], quiet=True),
    ):
        try:
            operation()
        except DownloadError as error:
            assert error.failure is Failure.DATABASE_DOCUMENT
        else:
            raise AssertionError("Installed database API accepted an empty document")
    chart, crds, documents = cases["expected"]
    assert assets.workflow_crd_names() == tuple(sorted(assets.compat.CRDS))
    assert assets.validate_selection(workflows) == workflows
    assets.validate_manifest(Path("workflows.yaml").read_bytes(), workflows)
    assert assets.shared_argo_apis(cases["shared"], workflows=False) == cases["shared"][:-1]
    for pin, expected, parse in (
        (database["assets"]["barman"], documents["barman"], assets.parse_database_asset),
        (argo["argocd"], cases["argo"]["argocd"], assets.parse_delegated_asset),
    ):
        (data,) = assets.fetch_assets([(pin["url"], pin["sha256"])], limit=65536)
        assert parse(data, pin) == expected

    for call, expected, pin in (
        (
            lambda: assets.network_assets(
                network["cilium"], network["gateway"], network["ciliumCRDs"]
            ),
            (bytes.fromhex(chart), crds),
            network["cilium"],
        ),
        (
            lambda: assets.database_assets(database["assets"], database["images"]),
            documents,
            database["assets"]["cnpg"],
        ),
        (lambda: assets.delegated_argo_assets(argo), cases["argo"], argo["argocd"]),
        (
            lambda: assets.download_manifest(workflows),
            Path("workflows.yaml").read_bytes(),
            workflows,
        ),
    ):
        assert call() == expected
        pin["sha256"] = "0" * 64
        try:
            call()
        except DownloadError as error:
            assert error.failure is Failure.DIGEST
        else:
            raise AssertionError("Installed asset API accepted a changed digest")
    assert not {"scripts", "harness", "src", "tests"}.intersection(sys.modules)
