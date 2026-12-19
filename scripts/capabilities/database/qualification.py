"""Bind neutral persistence checks to the selected, target-scoped provider."""

from src.k8s_infrastructure_qualification.database import POD_UID_ENV as POD_UID_ENV
from src.k8s_infrastructure_qualification.database import Probes, Qualification

from ...providers.local_kind.kubernetes import create_identified, kube
from ..network.assets import selection as network_selection
from .assets import STORAGE_CLASS, selection
from .policy import configure
from .runtime import apply_objects, health
from .runtime import operations as database

probes = Probes(
    lambda *a, **kw: kube(*a, **kw),
    lambda *a: create_identified(*a),
    lambda: selection()["images"]["postgres"],
    lambda: network_selection()["probes"]["client"],
    STORAGE_CLASS,
)
operations = Qualification(
    probes, lambda target: health(target), configure, database.operator, apply_objects
)
pvc = probes.pvc
probe_pod = probes.probe_pod
cluster = probes.cluster
uid_delete = probes.uid_delete
get = probes.get
get_identified = probes.get_identified
primary = probes.primary
sql = probes.sql
admission = probes.admission
bound_volume = probes.bound_volume
checkout_retention = operations.checkout_retention
retention = operations.retention
qualify = operations.qualify
