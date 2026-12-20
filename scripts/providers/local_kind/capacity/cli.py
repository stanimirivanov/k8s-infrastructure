"""Bind the isolated lifecycle and defer scheduler imports until qualification."""

from importlib import import_module

from src.k8s_infrastructure_provider.capacity import Command, Repair

from ..lifecycle import operations as lifecycle

operations = Repair(lifecycle)
command = Command(
    operations,
    lambda target: import_module(".qualification", __package__).preview(target),
    lambda target: import_module(".qualification", __package__).qualify(target),
)
main = command.main
READ = operations.READ
WRITE = operations.WRITE
configure = operations.configure
observations = operations.observations
preflight_workloads = operations.preflight_workloads
preview = operations.preview
read_configuration = operations.read_configuration
verify_owner = operations.verify_owner
wait_allocatable = operations.wait_allocatable
