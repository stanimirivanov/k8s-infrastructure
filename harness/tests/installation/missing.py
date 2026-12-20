"""Refuse fallback to installed code when reviewed sources are incomplete."""

import shutil
from pathlib import Path

from .environment import ROOT, InstallationCase

MISSING_REVIEWED_PROBE = """
import sys

from k8s_infrastructure_provider.assets import fetch_assets

assert fetch_assets([], limit=24) == []
sys.path.insert(0, sys.argv[1])
from importlib import import_module

modules = ("scripts.capabilities.network.runtime", "scripts.capabilities.delegated_argo.qualification")
if ".transition." in sys.argv[2]:
    from k8s_infrastructure_provider import transition
    from k8s_infrastructure_qualification import transition as drill
    modules = ("scripts.consumer_transition_drill",) if "qualification" in sys.argv[2] else ("scripts.consumer_transition",)
if ".capacity." in sys.argv[2]:
    from k8s_infrastructure_provider import capacity
    from k8s_infrastructure_qualification import capacity as scheduler
    modules = ("scripts.capacity_qualification",) if "qualification" in sys.argv[2] else ("scripts.consumer_capacity",)
if ".configuration." in sys.argv[2]:
    from k8s_infrastructure_provider import configuration
    modules = ("scripts.configuration_check",)
if sys.argv[2].endswith("._jobs"):
    from k8s_infrastructure_qualification import assert_job_completed
    modules = ("scripts.providers.local_kind.registered_qualification",)
if ".delegated_argo." in sys.argv[2]:
    from k8s_infrastructure_provider import delegated_argo
    from k8s_infrastructure_qualification import delegated_argo as workflow
    modules = ("scripts.delegated_argo",)
if ".database." in sys.argv[2]:
    from k8s_infrastructure_provider import database
    from k8s_infrastructure_qualification import database as persistence
    modules = ("scripts.providers.local_kind.registered_database",) if sys.argv[2].endswith("._checkout") else ("scripts.database",)
if ".network." in sys.argv[2]:
    from k8s_infrastructure_provider import network
    from k8s_infrastructure_qualification import network as probes
    modules = ("scripts.network",)
if ".isolated." in sys.argv[2]:
    from k8s_infrastructure_provider import isolated
    modules = ("scripts.consumer_kind",)
if ".resource_peaks." in sys.argv[2]:
    from k8s_infrastructure_provider import resource_peaks
    modules = ("scripts.resource_peaks","scripts.peak_observation")
if ".image_staging." in sys.argv[2]:
    from k8s_infrastructure_provider import image_staging
    modules = ("scripts.providers.local_kind.minimal_demo.image_staging",
               "scripts.providers.local_kind.minimal_demo.image_catalog")
if ".cold_start." in sys.argv[2]:
    from k8s_infrastructure_provider import cold_start
    modules = ("scripts.minimal_bootstrap", "scripts.bounded_docker")
if ".bounded_docker." in sys.argv[2]:
    from k8s_infrastructure_provider import bounded_docker
    modules = ("scripts.bounded_docker",)
if ".registered_audit." in sys.argv[2]:
    from k8s_infrastructure_qualification import registered_audit
    modules = ("scripts.providers.local_kind.registered_audit",)
if ".rollout." in sys.argv[2]:
    modules = ("scripts.argocd", "scripts.argocd_status")
if ".perfeng." in sys.argv[2] or sys.argv[2].endswith("._runner"):
    modules = ("scripts.providers.local_kind.perfeng",)
if ".host_admission." in sys.argv[2]:
    modules = ("scripts.host_admission", "scripts.host_admission_cli", "scripts.host_observation")
if sys.argv[2].endswith("._processes"):
    modules += ("scripts.host_observation",)
if ".argo_workflows." in sys.argv[2]:
    modules = ("scripts.workflows",)
elif sys.argv[2].endswith(("._workflows", "._argo", "._transport")):
    modules += ("scripts.workflows",)
if ".resource_metrics." in sys.argv[2]:
    modules = ("scripts.resource_metrics", "scripts.metrics_chart")
if ".argo_cd." in sys.argv[2]:
    modules = ("scripts.argocd", "scripts.argocd_status")
if ".pilot." in sys.argv[2]:
    modules = ("scripts.iac_pilot",)
for module in modules:
    try:
        import_module(module)
    except ModuleNotFoundError as error:
        assert error.name == sys.argv[2], error
    except ImportError as error:
        # A missing package-relative "from . import _compat" reports its parent.
        parent, name = sys.argv[2].rsplit(".", 1)
        assert sys.argv[2] in {"src.k8s_infrastructure_provider.capacity._policy", "src.k8s_infrastructure_provider.isolated._compat",
            "src.k8s_infrastructure_provider.delegated_argo._compat",
            "src.k8s_infrastructure_provider.database._compat",
            "src.k8s_infrastructure_provider.network._compat",
            "src.k8s_infrastructure_provider.network._resources",
            "src.k8s_infrastructure_qualification.network._fixtures",
            "src.k8s_infrastructure_qualification.network._tls",
            "src.k8s_infrastructure_provider.resource_peaks._cli",
            "src.k8s_infrastructure_provider.resource_peaks._compat",
            "src.k8s_infrastructure_provider.resource_peaks._native",
            "src.k8s_infrastructure_provider.image_staging._attempt",
            "src.k8s_infrastructure_provider.cold_start._compat",
            "src.k8s_infrastructure_provider.cold_start._checks",
            "src.k8s_infrastructure_provider.cold_start._docker",
            "src.k8s_infrastructure_provider.cold_start._bootstrap",
            "src.k8s_infrastructure_provider.cold_start._preparation",
            "src.k8s_infrastructure_provider.bounded_docker._compat",
            "src.k8s_infrastructure_provider.resource_metrics._compat",
                                "src.k8s_infrastructure_qualification.registered_audit._compat"} or (
            parent == "src.k8s_infrastructure_provider.host_admission" and name in {"_compat", "_policy", "_observation"}
        ), error
        assert error.name == parent and repr(name) in str(error), error
    else:
        raise AssertionError("Missing reviewed source was accepted")
"""


MISSING_SOURCES = (
    "src/k8s_infrastructure_qualification/_jobs.py",
    "src/k8s_infrastructure_qualification/registered_audit/_scope.py",
    "src/k8s_infrastructure_qualification/registered_audit/_projection.py",
    "src/k8s_infrastructure_qualification/registered_audit/_source.py",
    "src/k8s_infrastructure_qualification/registered_audit/_evidence.py",
    "src/k8s_infrastructure_qualification/registered_audit/_witness.py",
    "src/k8s_infrastructure_qualification/registered_audit/_compat.py",
    "src/k8s_infrastructure_provider/network/_assets.py",
    "src/k8s_infrastructure_provider/network/_cli.py",
    "src/k8s_infrastructure_provider/transition/_cli.py",
    "src/k8s_infrastructure_provider/transition/_files.py",
    "src/k8s_infrastructure_provider/transition/_journal.py",
    "src/k8s_infrastructure_provider/transition/_operations.py",
    "src/k8s_infrastructure_provider/transition/_review.py",
    "src/k8s_infrastructure_qualification/transition/_drill.py",
    "src/k8s_infrastructure_provider/capacity/_policy.py",
    "src/k8s_infrastructure_provider/capacity/_repair.py",
    "src/k8s_infrastructure_provider/capacity/_cli.py",
    "src/k8s_infrastructure_qualification/capacity/_scheduler.py",
    "src/k8s_infrastructure_provider/capacity/_foundation.py",
    "src/k8s_infrastructure_provider/configuration/_validation.py",
    "src/k8s_infrastructure_provider/network/_compat.py",
    "src/k8s_infrastructure_provider/network/_operations.py",
    "src/k8s_infrastructure_provider/network/_resources.py",
    "src/k8s_infrastructure_qualification/network/_checks.py",
    "src/k8s_infrastructure_qualification/network/_fixtures.py",
    "src/k8s_infrastructure_qualification/network/_tls.py",
    "src/k8s_infrastructure_provider/delegated_argo/_assets.py",
    "src/k8s_infrastructure_provider/delegated_argo/_cli.py",
    "src/k8s_infrastructure_provider/delegated_argo/_compat.py",
    "src/k8s_infrastructure_provider/delegated_argo/_delegation.py",
    "src/k8s_infrastructure_provider/delegated_argo/_operations.py",
    "src/k8s_infrastructure_provider/delegated_argo/_policy.py",
    "src/k8s_infrastructure_provider/delegated_argo/_render.py",
    "src/k8s_infrastructure_provider/delegated_argo/_schema.py",
    "src/k8s_infrastructure_provider/delegated_argo/_security.py",
    "src/k8s_infrastructure_qualification/delegated_argo/_checks.py",
    "src/k8s_infrastructure_provider/database/_assets.py",
    "src/k8s_infrastructure_provider/database/_checkout.py",
    "src/k8s_infrastructure_provider/database/_cli.py",
    "src/k8s_infrastructure_provider/database/_compat.py",
    "src/k8s_infrastructure_provider/database/_operations.py",
    "src/k8s_infrastructure_provider/database/_pins.py",
    "src/k8s_infrastructure_provider/database/_policy.py",
    "src/k8s_infrastructure_qualification/database/_probes.py",
    "src/k8s_infrastructure_qualification/database/_checkout.py",
    "src/k8s_infrastructure_qualification/database/_qualification.py",
    "src/k8s_infrastructure_qualification/database/_retention.py",
    "src/k8s_infrastructure_provider/isolated/_cli.py",
    "src/k8s_infrastructure_provider/isolated/_compat.py",
    "src/k8s_infrastructure_provider/isolated/_lifecycle.py",
    "src/k8s_infrastructure_provider/isolated/_profile.py",
    "src/k8s_infrastructure_provider/isolated/_runtime.py",
    "src/k8s_infrastructure_provider/isolated/_state.py",
    "src/k8s_infrastructure_provider/isolated/_owner.py",
    "src/k8s_infrastructure_provider/isolated/_removal.py",
    "src/k8s_infrastructure_provider/resource_peaks/_cli.py",
    "src/k8s_infrastructure_provider/resource_peaks/_compat.py",
    "src/k8s_infrastructure_provider/resource_peaks/_inventory.py",
    "src/k8s_infrastructure_provider/resource_peaks/_model.py",
    "src/k8s_infrastructure_provider/resource_peaks/_native.py",
    "src/k8s_infrastructure_provider/resource_peaks/_sampling.py",
    "src/k8s_infrastructure_provider/resource_peaks/_summary.py",
    "src/k8s_infrastructure_provider/image_staging/_attempt.py",
    "src/k8s_infrastructure_provider/image_staging/_catalog.py",
    "src/k8s_infrastructure_provider/image_staging/_native.py",
    "src/k8s_infrastructure_provider/image_staging/_policy.py",
    "src/k8s_infrastructure_provider/image_staging/_stage.py",
    "src/k8s_infrastructure_provider/cold_start/_bootstrap.py",
    "src/k8s_infrastructure_provider/cold_start/_checks.py",
    "src/k8s_infrastructure_provider/cold_start/_cli.py",
    "src/k8s_infrastructure_provider/cold_start/_compat.py",
    "src/k8s_infrastructure_provider/cold_start/_docker.py",
    "src/k8s_infrastructure_provider/cold_start/_foundation.py",
    "src/k8s_infrastructure_provider/cold_start/_preparation.py",
    "src/k8s_infrastructure_provider/cold_start/_types.py",
    "src/k8s_infrastructure_provider/bounded_docker/_compat.py",
    "src/k8s_infrastructure_provider/bounded_docker/_creation.py",
    "src/k8s_infrastructure_provider/bounded_docker/_protocol.py",
    "src/k8s_infrastructure_provider/host_admission/_policy.py",
    "src/k8s_infrastructure_provider/host_admission/_request.py",
    "src/k8s_infrastructure_provider/host_admission/_observation.py",
    "src/k8s_infrastructure_provider/host_admission/_cli.py",
    "src/k8s_infrastructure_provider/host_admission/_compat.py",
    "src/k8s_infrastructure_provider/argo_workflows/_namespace.py",
    "src/k8s_infrastructure_provider/argo_workflows/_operator.py",
    "src/k8s_infrastructure_provider/argo_workflows/_plan.py",
    "src/k8s_infrastructure_provider/assets/_workflows.py",
    "src/k8s_infrastructure_provider/assets/_argo.py",
    "src/k8s_infrastructure_provider/resource_metrics/_certificates.py",
    "src/k8s_infrastructure_provider/resource_metrics/_chart.py",
    "src/k8s_infrastructure_provider/resource_metrics/_compat.py",
    "src/k8s_infrastructure_provider/resource_metrics/_operations.py",
    "src/k8s_infrastructure_provider/resource_metrics/_serving.py",
    "src/k8s_infrastructure_provider/argo_cd/_selection.py",
    "src/k8s_infrastructure_provider/argo_cd/_bootstrap.py",
    "src/k8s_infrastructure_provider/argo_cd/_controllers.py",
    "src/k8s_infrastructure_provider/rollout/_summary.py",
    "src/k8s_infrastructure_provider/perfeng/_lifecycle.py",
    "src/k8s_infrastructure_provider/perfeng/_policy.py",
    "src/k8s_infrastructure_provider/runtime/_runner.py",
    "src/k8s_infrastructure_provider/pilot/_plan.py",
    "src/k8s_infrastructure_provider/pilot/_state.py",
    "src/k8s_infrastructure_provider/pilot/_identity.py",
    "src/k8s_infrastructure_provider/pilot/_runtime.py",
    "src/k8s_infrastructure_provider/pilot/_lifecycle.py",
    "src/k8s_infrastructure_provider/_local_kind.py",
    "src/k8s_infrastructure_provider/_objects.py",
    "src/k8s_infrastructure_provider/_kubectl.py",
    "src/k8s_infrastructure_provider/records/_codec.py",
    "src/k8s_infrastructure_provider/_quantities.py",
    "src/k8s_infrastructure_provider/runtime/_diagnostics.py",
    "src/k8s_infrastructure_provider/runtime/_processes.py",
    "src/k8s_infrastructure_provider/_readiness.py",
    "src/k8s_infrastructure_provider/assets/_transport.py",
    "src/k8s_infrastructure_provider/assets/_workers.py",
)


def check_missing(case: InstallationCase, environment: Path, reviewed: Path) -> None:
    schema = reviewed / "src/k8s_infrastructure_provider/host_admission/request.schema.json"
    schema.unlink()
    case.command(
        environment / "bin/python",
        "-I",
        "-B",
        "-c",
        """
import contextlib, io, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from scripts import host_admission_cli as cli
from tests.test_host_admission import request
Path("valid-request.json").write_text(json.dumps(request()))
with contextlib.redirect_stdout(io.StringIO()) as output:
    assert cli.main(["preview", "--request", "valid-request.json"]) == 1
assert json.loads(output.getvalue())["reason"] == "missing-prerequisite"
""",
        reviewed,
        cwd=case.caller,
        environment=environment,
    )
    shutil.copyfile(ROOT / schema.relative_to(reviewed), schema)
    for name in MISSING_SOURCES:
        missing = reviewed / name
        missing.unlink()
        case.command(
            environment / "bin/python",
            "-I",
            "-B",
            "-c",
            MISSING_REVIEWED_PROBE,
            reviewed,
            ".".join(missing.relative_to(reviewed).with_suffix("").parts),
            cwd=case.caller,
            environment=environment,
        )
        shutil.copyfile(ROOT / missing.relative_to(reviewed), missing)
