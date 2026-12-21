"""Retain the image catalog and controller imports for staged checkouts."""

from src.k8s_infrastructure_provider import minimal_argo

inventory = minimal_argo.compat.inventory

ARGO = inventory.ARGO
DEX = inventory.DEX
REDIS = inventory.REDIS
CLI = inventory.CLI
WORKFLOW = inventory.WORKFLOW
EXECUTOR = inventory.EXECUTOR
IMAGES = inventory.IMAGES
CONTROLLERS = inventory.CONTROLLERS
selection = inventory.selection
required_images = inventory.required_images
controller_names = inventory.controller_names
controller_documents = inventory.controller_documents
