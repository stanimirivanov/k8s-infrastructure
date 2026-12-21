"""Bind the historical module and measured-cycle guards to the selected packages."""

import time
from importlib import import_module

from src.k8s_infrastructure_provider import minimal_argo as provider

from .....capabilities.delegated_argo import config as delegated_argo_config
from .....capabilities.delegated_argo import runtime as delegated_argo_runtime
from .....capabilities.delegated_argo.config import Delegation
from .....capabilities.delegated_argo.render import render
from .....capabilities.host_admission.policy import digest
from ... import lifecycle as consumer_lifecycle
from ... import runtime
from ...kubernetes import kube
from ...profile import Target, identity
from ...state import read_bounded
from .. import bootstrap, resource_peaks
from ..network import check_failure_events, save_receipt, staged_images
from . import assets
from . import fence as minimal_argo_fence
from . import qualification as minimal_argo_qualification

# Resolve load_receipt and operate at call time for the measured child’s locked checks.
operations = provider.Lifecycle(
    kube=lambda *a, **kw: kube(*a, **kw),
    runtime=runtime,
    authority=delegated_argo_runtime,
    fence=minimal_argo_fence,
    sleep=lambda seconds: time.sleep(seconds),
    identity=identity,
    source_digest=bootstrap.source_digest,
    assets=delegated_argo_config,
    render=lambda *a, **kw: render(*a, **kw),
    now=lambda: time.time_ns(),
    staged_images=lambda *a: staged_images(*a),
    network_operation=lambda target: bootstrap.network_operation(target),
    owned=lambda *a, **kw: consumer_lifecycle.owned(*a, **kw),
    load_receipt=lambda *a: load_receipt(*a),
    qualify=lambda *a: qualify(*a),
)
binding = operations.binding
suspend = operations.suspend
resume = operations.resume
check_restore_preconditions = operations.check_restore_preconditions
restore_controllers = operations.restore_controllers
prepare = operations.prepare
status = operations.status
operate = operations.operate
resources = operations.resources
controller_workloads = operations.controller_workloads
inventory = operations.inventory
controller_pods = operations.controller_pods
admit_pod = operations.admit_pod
terminal_workflows = operations.terminal_workflows
scale = operations.scale
wait = operations.wait
reviewed_applications = operations.reviewed_applications
live_worker_pods = operations.live_worker_pods
check_worker_fit = operations.check_worker_fit
create_missing = operations.create_missing
refuse_legacy_grants = operations.refuse_legacy_grants
governing_anchors = operations.governing_anchors
verify_governing_support = operations.verify_governing_support
controller_owner = provider.compat.pods.controller_owner
spec_digest = provider.compat.pods.spec_digest
observation = provider.compat.pods.observation
pod_ready = provider.compat.pods.pod_ready
restored_initializers = provider.compat.pods.restored_initializers
checked_pod = provider.compat.pods.checked_pod
converged = provider.compat.pods.converged
SCHEMA = provider.compat.receipts.SCHEMA
ACTIONS = provider.compat.receipts.ACTIONS
GOVERNING_KINDS = provider.compat.receipts.GOVERNING_KINDS
INSTALLATION = provider.compat.receipts.INSTALLATION
receipt_path = provider.compat.receipts.receipt_path
private = provider.compat.receipts.private
load_receipt = provider.compat.receipts.load_receipt
summary = provider.compat.receipts.summary
check_installed_document = provider.compat.receipts.check_installed_document
governing_digest = provider.compat.receipts.governing_digest
check_dormant_workload = provider.compat.receipts.check_dormant_workload
check_replica_checkpoint = provider.compat.receipts.check_replica_checkpoint

qualification = minimal_argo_qualification.Qualification[Target, Delegation](
    minimal_argo_qualification.evidence,
    inventory,
    controller_pods,
    observation,
    restored_initializers,
    summary,
    private,
    lambda target: check_failure_events(target),
    read_bounded,
    save_receipt,
    digest,
    lambda *a: resource_peaks.bind(*a),
)
qualify = qualification.qualify
main = provider.Command(
    identity,
    delegated_argo_config.selection,
    lambda *a, **kw: operate(*a, **kw),
    lambda args: import_module(".cycle", __package__).main(args),
).main
minimal_argo_assets = assets
