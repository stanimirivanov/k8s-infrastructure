"""Preserve the accounting imports used by profile, network and transition adapters."""

from src.k8s_infrastructure_provider.capacity import policy

CPU_HEADROOM_M = policy.CPU_HEADROOM_M
EVICTION_MEMORY = policy.EVICTION_MEMORY
MEMORY_HEADROOM = policy.MEMORY_HEADROOM
POLICY = policy.POLICY
AllocatableMismatch = policy.AllocatableMismatch
envelope = policy.envelope
kubelet_configuration = policy.kubelet_configuration
pod_requests = policy.pod_requests
quantity = policy.quantity
reservations = policy.reservations
verify_allocatable = policy.verify_allocatable
