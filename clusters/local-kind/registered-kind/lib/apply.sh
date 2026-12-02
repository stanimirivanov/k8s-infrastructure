#!/usr/bin/env bash
#
# Purpose: Source from run.sh to execute an exact approved create plan, bind
# the observed UID, and finish verification from a confirmed apply receipt.
# Dependencies: Bash, OpenTofu, kind, kubectl, jq, Git, flock, GNU coreutils.
# Author: k8s-infrastructure contributors
# Version: Git revision of this checkout

# Bind the apply receipt to the independently observed live UID.
# Globals: Reads KUBECONFIG_PATH, EXPECTED_UID, PLAN_DIR, PATH, RUNTIME, DOCKER_HOST, CLUSTER,
#   APPLIED, REGISTRATION, TARGET, and INPUT. Updates EXPORTED_CONFIG and EXPECTED_UID.
# Arguments: None. The caller holds the target lock.
# Outputs: Diagnostics on STDERR. Writes private identity evidence and updates the registration.
# Returns: 0 after recording or confirming the UID. Exits nonzero on refusal or I/O failure.
record_identity() {
  local attributes uid observation recorded
  check_daemon
  attributes=$(state_attributes)
  if ! path_exists "$KUBECONFIG_PATH"; then
    [[ -z "$EXPECTED_UID" && ! -e "$PLAN_DIR/identity-observed.json" ]] ||
      refuse 'The registered kubeconfig is missing.'
    EXPORTED_CONFIG=$(mktemp "${KUBECONFIG_PATH%/*}/.kind-config.XXXXXX")
    timeout --kill-after=5s 30s env -i PATH="$PATH" HOME="$RUNTIME" DOCKER_HOST="$DOCKER_HOST" \
      KIND_EXPERIMENTAL_PROVIDER=docker kind get kubeconfig --name "$CLUSTER" > "$EXPORTED_CONFIG"
    check_config "$attributes" "$EXPORTED_CONFIG"
    mv -T -- "$EXPORTED_CONFIG" "$KUBECONFIG_PATH"
    EXPORTED_CONFIG=''
    sync -f -- "$KUBECONFIG_PATH"
  fi
  private_file "$KUBECONFIG_PATH"
  check_config "$attributes" "$KUBECONFIG_PATH"
  uid=$(live_uid)
  [[ -z "$EXPECTED_UID" || "$EXPECTED_UID" == "$uid" ]] ||
    refuse 'The live kube-system UID differs from the registration.'
  observation=$(jq -cS --arg uid "$uid" '. + {kubeSystemUid: $uid}' <<< "$APPLIED")
  if path_exists "$PLAN_DIR/identity-observed.json"; then
    recorded=$(evidence "$PLAN_DIR/identity-observed.json")
    [[ "$(jq -cS . <<< "$recorded")" == "$observation" ]] ||
      refuse 'The observed live identity differs from the original apply evidence.'
  else
    [[ -z "$EXPECTED_UID" ]] || refuse 'The original UID observation is missing.'
    write_record "$PLAN_DIR/identity-observed.json" "$observation"
  fi
  if [[ -z "$EXPECTED_UID" ]]; then
    (
      lock_registry
      [[ "$(load_registration "$REGISTRATION" "$TARGET")" == "$INPUT" ]] ||
        refuse 'The registration changed before the live UID could be recorded.'
      write_record "$REGISTRATION" "$(jq -cS --arg uid "$uid" '. + {kubeSystemUid: $uid}' <<< "$INPUT")"
    )
  fi
  EXPECTED_UID=$uid
}

# Require the exact Ready node inventory and a zero-change repeat plan.
# Globals: Reads PLAN_DIR, TOPOLOGY, KUBECONFIG_PATH, STATE, APPLIED, EXPECTED_UID, PENDING, and
#   PLAN_ROOT.
# Arguments: None. The caller holds the target lock.
# Outputs: Zero-change result on STDOUT. Refusals on STDERR. Writes the verification receipt and
#   logs.
# Returns: 0 on success. Exits with the repeat plan status or a nonzero verification error.
verify_plan() {
  local file nodes observed attributes rc
  local -a expected=()
  for file in verify.log nodes.json repeat.log verified.json; do may_write_log "$PLAN_DIR/$file"; done
  mapfile -t expected < <(jq -r '.[] | "node/" + .name' <<< "$TOPOLOGY")
  run_kubectl 100s "$KUBECONFIG_PATH" --request-timeout=90s wait --for=condition=Ready --timeout=90s \
    "${expected[@]}" >> "$PLAN_DIR/verify.log" 2>&1 || refuse 'The required baseline nodes did not become Ready.'
  check_snapshot
  if run_tofu 180s plan -no-color -input=false -lock-timeout=30s -state="$STATE" -detailed-exitcode \
    >> "$PLAN_DIR/repeat.log" 2>&1; then
    check_daemon
    attributes=$(state_attributes)
    [[ "$(digest < "$STATE")" == "$(jq -r .stateSha256 <<< "$APPLIED")" ]] ||
      refuse 'The registered state changed after the completed apply.'
    check_config "$attributes" "$KUBECONFIG_PATH"
    check_uid
    observed=$(run_kubectl 15s "$KUBECONFIG_PATH" --request-timeout=10s get nodes -o json 2>> "$PLAN_DIR/verify.log")
    nodes=$(jq -ce --argjson expected "$TOPOLOGY" '
      [.items[] | {name: .metadata.name, labels: .metadata.labels,
        ready: any(.status.conditions[]?; .type == "Ready" and .status == "True")}]
      | select((map(.name) | sort) == ($expected | map(.name) | sort))
      | select(. as $nodes | all($expected[]; . as $node |
        any($nodes[]; .name == $node.name and .ready and
          (.labels as $labels | all($node.labels | to_entries[]; $labels[.key] == .value)) and
          ($node.role == "control-plane" or (.labels | has("node-role.kubernetes.io/control-plane") | not)))))
    ' <<< "$observed") || refuse 'Unexpected baseline node inventory, role placement, or readiness.'
    write_record "$PLAN_DIR/nodes.json" "$nodes"
    write_record "$PLAN_DIR/verified.json" "$(jq -cS --arg uid "$EXPECTED_UID" \
      '. + {kubeSystemUid: $uid, repeatPlanExit: 0}' <<< "$APPLIED")"
    if path_exists "$PENDING"; then rm -- "$PENDING"; sync -f -- "$PLAN_ROOT"; fi
    printf '%s\n' 'Repeat plan reports zero changes.' | tee -a "$PLAN_DIR/verify.log"
  else
    rc=$?
    printf 'Repeat plan exited %s (2 means changes, 1 means error). See repeat.log.\n' "$rc" >&2
    exit "$rc"
  fi
}

# Journal and apply once, or continue verification using a confirmed unchanged-state receipt.
# Globals: Reads PLAN_DIR, OPERATION, APPROVER, APPROVAL_UTC, PENDING, PLAN, PLAN_SHA256, and
#   STATE. Sets APPLIED from the verified receipt.
# Arguments: None. The caller holds the target lock.
# Outputs: Verification result on STDOUT and refusals on STDERR. Writes attempt and apply
#   receipts as needed.
# Returns: 0 when verified. Exits nonzero if execution is ambiguous or verification fails.
apply_or_resume() {
  local attempts applied state_sha
  local attempted_file="$PLAN_DIR/apply-attempted.json" applied_file="$PLAN_DIR/applied.json"
  if [[ "$OPERATION" == apply ]]; then
    check_approval "$APPROVER" "$APPROVAL_UTC"
    [[ ! -e "$attempted_file" && ! -L "$attempted_file" && ! -e "$applied_file" && ! -L "$applied_file" ]] &&
      ! path_exists "$PENDING" && ! path_exists "$PLAN_DIR/apply.log" ||
      refuse 'An apply was already attempted. Resume verification or use explicit Operations recovery.'
    check_backend
    check_daemon
    check_digest "$PLAN" "$PLAN_SHA256"
    check_vacancy
    if [[ "$PROFILE" == kind-recovery-qualification ]]; then
      if ! path_exists "$AUDIT_POLICY_PATH"; then write_record "$AUDIT_POLICY_PATH" "$AUDIT_POLICY"; fi
      check_audit_policy "$AUDIT_POLICY_PATH"
    fi
    attempts=$(approved_operation)
    # Publish both journals before starting OpenTofu so an ambiguous attempt blocks retries.
    write_record "$PENDING" "$attempts"
    write_record "$attempted_file" "$attempts"
    check_digest "$PLAN" "$PLAN_SHA256"
    run_tofu 300s apply -no-color -input=false -lock-timeout=30s \
      -state="$STATE" -state-out="$STATE" -backup="$STATE.backup" "$PLAN" \
      > "$PLAN_DIR/apply.log" 2>&1 || refuse 'OpenTofu apply did not confirm success. Use explicit Operations recovery.'
    private_file "$STATE"
    state_sha=$(digest < "$STATE")
    write_record "$applied_file" "$(jq -cS --arg state_sha "$state_sha" '. + {stateSha256: $state_sha}' <<< "$attempts")"
  fi
  # Only a confirmed receipt tied to unchanged state permits verification without replay.
  path_exists "$applied_file" || refuse 'There is no confirmed apply. Inspect the attempt and use explicit Operations recovery.'
  attempts=$(evidence "$attempted_file")
  applied=$(evidence "$applied_file")
  [[ "$(jq -cS 'del(.approver, .approvalUtc)' <<< "$attempts")" == "$(operation_record | jq -cS .)" &&
     "$(jq -cS 'del(.stateSha256)' <<< "$applied")" == "$(jq -cS . <<< "$attempts")" ]] ||
    refuse 'The apply evidence differs from the exact saved plan and target.'
  if path_exists "$PENDING"; then
    [[ "$(evidence "$PENDING" | jq -cS .)" == "$(jq -cS . <<< "$attempts")" ]] ||
      refuse 'Another apply is pending for this registered target.'
  elif requires_cni_bootstrap; then
    evidence "$PLAN_DIR/identity-observed.json" >/dev/null
  else
    evidence "$PLAN_DIR/verified.json" >/dev/null
  fi
  private_file "$STATE"
  [[ "$(digest < "$STATE")" == "$(jq -r .stateSha256 <<< "$applied")" ]] ||
    refuse 'The registered state changed after the completed apply.'
  APPLIED=$applied
  record_identity
  if requires_cni_bootstrap; then
    # The verified API identity allows separately authorized Cilium bootstrap
    # and retirement even while the nodes are waiting for network readiness.
    if path_exists "$PENDING"; then rm -- "$PENDING"; sync -f -- "$PLAN_ROOT"; fi
    if [[ "$PROFILE" == kind-recovery-qualification ]]; then check_audit_policy "$AUDIT_POLICY_PATH"; fi
    if [[ "$OPERATION" == apply ]]; then
      printf 'Registered live identity in %s. Run the reviewed bootstrap before verify.\n' \
        "$PLAN_DIR/identity-observed.json"
      return
    fi
  fi
  verify_plan
}

# Require bootstrap authority from the create plan that registered this live UID.
require_database_apply() (
  local attempt observed attempted applied declaration_sha pin_sha
  [[ -n "$EXPECTED_UID" ]] || refuse 'Database bootstrap requires a registered live kube-system UID.'
  declaration_sha=$(stage_blob "$ENVIRONMENT" "$ENV_REVISION" "$DECLARATION_PATH" | digest)
  pin_sha=$(stage_blob "$ENVIRONMENT" "$ENV_REVISION" "$PIN_PATH" | digest)
  shopt -s nullglob
  for attempt in "$PLAN_ROOT"/plan.*; do
    if ! path_exists "$attempt/identity-observed.json"; then continue; fi
    private_dir "$attempt"
    observed=$(evidence "$attempt/identity-observed.json")
    [[ "$(jq -r .kubeSystemUid <<< "$observed")" == "$EXPECTED_UID" ]] || continue
    OPERATION=verify
    load_saved_plan "$attempt/saved.tfplan"
    jq -e --arg revision "$PROVIDER_REVISION" --arg profile "$PROFILE" \
      --arg declaration "$declaration_sha" --arg pin "$pin_sha" '
      .providerRevision == $revision and .profile == $profile and
      .declarationSha256 == $declaration and .providerPinSha256 == $pin
    ' <<< "$BINDING" >/dev/null || refuse 'The reviewed database selection differs from the approved completed apply.'
    check_snapshot
    [[ "$(load_registration "$PLAN_DIR/registration.json" "$TARGET" | jq -cS .)" == \
       "$(jq -cS 'del(.kubeSystemUid)' <<< "$INPUT")" ]] ||
      refuse 'The database apply registration differs from the current target.'
    attempted=$(evidence "$PLAN_DIR/apply-attempted.json")
    applied=$(evidence "$PLAN_DIR/applied.json")
    check_approval "$(jq -r .approver <<< "$attempted")" "$(jq -r .approvalUtc <<< "$attempted")"
    private_file "$STATE"
    [[ "$(jq -cS 'del(.approver, .approvalUtc)' <<< "$attempted")" == "$(operation_record | jq -cS .)" &&
       "$(jq -cS 'del(.stateSha256)' <<< "$applied")" == "$(jq -cS . <<< "$attempted")" &&
       "$(jq -cS 'del(.kubeSystemUid)' <<< "$observed")" == "$(jq -cS . <<< "$applied")" &&
       "$(jq -r .stateSha256 <<< "$applied")" == "$(digest < "$STATE")" ]] ||
      refuse 'The completed database apply evidence differs from the registered state or approved plan.'
    return 0
  done
  refuse 'Database bootstrap requires the approved completed apply for the registered UID.'
)

# Recheck the embedded create plan and initialize a fresh runtime before apply or verify.
# Globals: Reads PLAN_DIR and STATE. Sets TOPOLOGY for verification.
# Arguments: None. The caller holds the target lock and has checked the approval digest.
# Outputs: Forwards the verification result and diagnostics. OpenTofu setup goes to a private
#   log.
# Returns: 0 when verified. Exits nonzero on setup, plan, or verification failure.
apply_or_verify_saved_plan() {
  check_plan_archive
  may_write_log "$PLAN_DIR/operation-init.log"
  # Reinstall using the reviewed lock and a fresh CLI data directory before using the plan.
  run_tofu 120s init -no-color -input=false -get=false -lockfile=readonly -backend-config="path=$STATE" \
    >> "$PLAN_DIR/operation-init.log" 2>&1
  TOPOLOGY=$(check_plan_shape) || refuse 'OpenTofu did not save the expected bound baseline create plan.'
  apply_or_resume
}
