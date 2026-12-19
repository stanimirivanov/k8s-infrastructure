"""Expose storage admission through the selected database provider."""

from src.k8s_infrastructure_provider.database import Policy

from .runtime import operations as database

operations = Policy(database)
objects = operations.objects
inspect_namespaces = operations.inspect_namespaces
health = operations.health
configure = operations.configure
