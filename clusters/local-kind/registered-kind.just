set default-list

import 'registered-kind-lifecycle.just'

# Reserve a reviewed local kind target
[group: 'Registration and planning']
register TARGET ENVIRONMENT CANDIDATE: (_kind provider_checkout "register" TARGET ENVIRONMENT CANDIDATE)

# Save a private baseline plan for a registered kind target
[group: 'Registration and planning']
plan TARGET ENVIRONMENT: (_kind provider_checkout "plan" TARGET ENVIRONMENT)

# Apply an exact separately approved plan and verify the registered target
[group: 'Provisioning and recovery']
apply TARGET ABSOLUTE_PLAN_PATH SHA256 APPROVER APPROVAL_UTC: (_kind provider_checkout "apply" TARGET ABSOLUTE_PLAN_PATH SHA256 APPROVER APPROVAL_UTC)

# Resume identity registration and verification for a confirmed apply
[group: 'Provisioning and recovery']
verify TARGET ABSOLUTE_PLAN_PATH: (_kind provider_checkout "verify" TARGET ABSOLUTE_PLAN_PATH)

# Install or reconcile the pinned Argo CD overlay on a registered kind target
[group: 'Argo CD']
bootstrap TARGET ENVIRONMENT: (_kind provider_checkout "bootstrap" TARGET ENVIRONMENT)

# Save a distinct encrypted destroy plan for a disposable registered target
[group: 'Teardown']
plan-destroy TARGET ENVIRONMENT: (_kind provider_checkout "plan-destroy" TARGET ENVIRONMENT)

# Apply a separately approved destroy plan and retire the verified reservation
[group: 'Teardown']
destroy TARGET ABSOLUTE_PLAN_PATH SHA256 APPROVER APPROVAL_UTC: (_kind provider_checkout "destroy" TARGET ABSOLUTE_PLAN_PATH SHA256 APPROVER APPROVAL_UTC)
