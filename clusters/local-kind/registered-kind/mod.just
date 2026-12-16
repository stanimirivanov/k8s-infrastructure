set default-list

import 'adapter.just'

# Reserve a reviewed local kind target
[group: 'Registration and planning']
register TARGET ENVIRONMENT CANDIDATE: (_kind launcher "register" TARGET ENVIRONMENT CANDIDATE)

# Save a private baseline plan for a registered kind target
[group: 'Registration and planning']
plan TARGET ENVIRONMENT: (_kind launcher "plan" TARGET ENVIRONMENT)

# Apply an exact separately approved plan and verify the registered target
[group: 'Provisioning and recovery']
apply TARGET ABSOLUTE_PLAN_PATH SHA256 APPROVER APPROVAL_UTC: (_kind launcher "apply" TARGET ABSOLUTE_PLAN_PATH SHA256 APPROVER APPROVAL_UTC)

# Resume identity registration and verification for a confirmed apply
[group: 'Provisioning and recovery']
verify TARGET ABSOLUTE_PLAN_PATH: (_kind launcher "verify" TARGET ABSOLUTE_PLAN_PATH)

# Install or reconcile the pinned Argo CD overlay on a registered kind target
[group: 'Argo CD']
bootstrap TARGET ENVIRONMENT: (_kind launcher "bootstrap" TARGET ENVIRONMENT)

# Qualify DNS and standard PVC on a verified disposable baseline
[group: 'Qualification evidence']
qualify-baseline TARGET ABSOLUTE_VERIFIED_JSON: (_kind launcher "qualify-baseline" TARGET ABSOLUTE_VERIFIED_JSON)

# Copy bounded native audit evidence for the exact registered qualification
[group: 'Qualification evidence']
collect-audit TARGET ENVIRONMENT: (_kind launcher "collect-audit" TARGET ENVIRONMENT)

# Delegation TARGET ENVIRONMENT ACTION CONSUMER [OPERATION] or TARGET refresh ATTEMPT_SHA256
[group: 'Delegation']
delegation TARGET ENVIRONMENT_OR_REFRESH ACTION_OR_DIGEST="" CONSUMER="" OPERATION="": (_kind launcher "delegation" TARGET ENVIRONMENT_OR_REFRESH ACTION_OR_DIGEST CONSUMER OPERATION)

# Save a distinct encrypted destroy plan for a disposable registered target
[group: 'Teardown']
plan-destroy TARGET ENVIRONMENT: (_kind launcher "plan-destroy" TARGET ENVIRONMENT)

# Apply a separately approved destroy plan and retire the verified reservation
[group: 'Teardown']
destroy TARGET ABSOLUTE_PLAN_PATH SHA256 APPROVER APPROVAL_UTC: (_kind launcher "destroy" TARGET ABSOLUTE_PLAN_PATH SHA256 APPROVER APPROVAL_UTC)
