#!/usr/bin/env bash
#
# Purpose: Source from run.sh for encrypted disposable teardown. The target
# stays reserved until OpenTofu confirms empty state and Docker reports node absence.
# Dependencies: Bash, OpenTofu, jq, Docker, kubectl, Git, flock, grep, GNU coreutils.
# Author: k8s-infrastructure contributors
# Version: Git revision of this checkout

# Require a private destroy key file in the expected single-line hex format.
# Globals: Reads DESTROY_KEY.
# Arguments: None.
# Outputs: Diagnostics on STDERR. Key contents stay in the private file.
# Returns: 0 for a private file containing the expected format. Exits 1 on refusal.
check_destroy_key() {
  private_file "$DESTROY_KEY"
  [[ "$(wc -c < "$DESTROY_KEY")" == 65 ]] && LC_ALL=C grep -aqxE '[a-f0-9]{64}' -- "$DESTROY_KEY" ||
    refuse 'The per-target destroy plan key has an invalid format.'
}

# Prepare OpenTofu encryption for the target. Only planning may create the key.
# Globals: Reads REGISTRY, OWNER, TARGET, and OPERATION. Sets DESTROY_KEY and
#   DESTROY_ENCRYPTION.
# Arguments: None. The caller holds the target lock.
# Outputs: Diagnostics on STDERR. Key bytes are stored in the private key file.
# Returns: 0 on success. Exits nonzero if the key is unavailable, invalid, or unwritable.
load_destroy_key() {
  local directory key
  for directory in "$REGISTRY/.destroy-keys" "$REGISTRY/.destroy-keys/$OWNER"; do
    if [[ "$OPERATION" == plan-destroy ]]; then mkdir -p -- "$directory"; fi
    private_dir "$directory"
  done
  DESTROY_KEY="$REGISTRY/.destroy-keys/$TARGET.key"
  if [[ "$OPERATION" == plan-destroy ]] && ! path_exists "$DESTROY_KEY"; then
    key=$(od -vAn -N32 -tx1 /dev/urandom | tr -d ' \n')
    [[ "$key" =~ ^[a-f0-9]{64}$ ]] || refuse 'Could not generate the per-target destroy plan key.'
    write_record "$DESTROY_KEY" "$key"
  fi
  check_destroy_key
  # Native OpenTofu reads the passphrase. Only an interpolation-safe path enters the child environment.
  printf -v DESTROY_ENCRYPTION 'key_provider "pbkdf2" "destroy" { passphrase = trimspace(file(base64decode("%s"))) }\nmethod "aes_gcm" "destroy" { keys = key_provider.pbkdf2.destroy }\nplan {\n  method = method.aes_gcm.destroy\n  enforced = true\n}\n' \
    "$(printf '%s' "$DESTROY_KEY" | base64 -w0)"
}

# Require encrypted plan bytes and validate a single bound baseline deletion.
# Globals: Reads CLUSTER, BINDING_SHA256, PROVIDER_ADDRESS, PROFILE, and HTTPS_PORT.
# Arguments: $1 is the path to the encrypted plan or its private snapshot.
# Outputs: Refusals on STDERR. Decrypted plan details are checked internally.
# Returns: 0 for a matching encrypted destroy plan. Exits 1 on refusal.
check_destroy_plan() {
  local sealed_plan=$1
  private_file "$sealed_plan"
  jq -es '
    def base64: strings | test("^[A-Za-z0-9+/]+={0,2}$");
    length == 1 and (.[0] |
      keys == ["encrypted_data", "encryption_version", "meta"] and .encryption_version == "v0"
      and (.encrypted_data | base64) and (.meta | keys == ["key_provider.pbkdf2.destroy"])
      and (.meta["key_provider.pbkdf2.destroy"] | base64))
  ' "$sealed_plan" >/dev/null 2>&1 || refuse 'The saved destroy plan must be an encrypted OpenTofu plan.'
  # Prior state in show JSON contains credentials. Only retain the result of checking the expected delete.
  run_tofu 60s show -json "$sealed_plan" 2>/dev/null |
    jq -ce --arg cluster "$CLUSTER" --arg binding "$BINDING_SHA256" --arg provider "$PROVIDER_ADDRESS" \
      --arg profile "$PROFILE" --argjson variables "$(profile_variables)" '
      select(.variables.cluster_name.value == $cluster and .variables.plan_binding_sha256.value == $binding
      and ($profile == "kind-baseline" or (.variables | with_entries(.value |= .value) | if .audit_policy_path == null then del(.audit_policy_path) else . end) == $variables)
      and .configuration.provider_config ==
        {kind: {name: "kind", full_name: $provider, version_constraint: "0.0.4"}}
      and (.configuration.root_module | (.module_calls // {}) == {} and (.outputs // {}) == {})
      and (.configuration.root_module.resources | length == 1 and
        .[0].address == "kind_cluster.baseline" and .[0].provider_config_key == "kind"
        and (.[0].provisioners // []) == [])
      and ((.resource_drift // []) == [] and (.deferred_changes // []) == [] and (.output_changes // {}) == {})
      and (.resource_changes | length == 1 and (.[0] |
        .address == "kind_cluster.baseline" and .mode == "managed" and .provider_name == $provider
        and .previous_address == null and .deposed == null and .change.importing == null
        and .change.actions == ["delete"] and .change.after == null
        and .change.before.name == $cluster and .change.before.networking.api_server_address == "127.0.0.1")))
      | .resource_changes[0].change.before
    ' 2>/dev/null | check_profile_topology >/dev/null 2>&1 || refuse 'OpenTofu did not save the expected bound baseline destroy plan.'
}

# Confirm the exact state bytes are still the ones selected during destroy planning.
# Globals: Reads STATE and STATE_SHA256.
# Arguments: None.
# Outputs: Diagnostics on STDERR.
# Returns: 0 on match. Exits 1 on mismatch or invalid state path.
check_destroy_state() {
  private_file "$STATE"
  [[ "$(digest < "$STATE")" == "$STATE_SHA256" ]] || refuse 'The registered state changed after destroy planning.'
}

# Journal and execute the approved deletion once, or finish a confirmed retirement.
# Globals: Reads PLAN_DIR, APPROVER, APPROVAL_UTC, EXPECTED_UID, STATE_SHA256, DESTROY_PENDING,
#   ENVIRONMENT, ENV_REVISION, STATE, REGISTRATION, TARGET, INPUT, REGISTRY, OWNER, and
#   PLAN_ROOT.
# Arguments: $1 is the reviewed ciphertext snapshot. The caller holds the target lock.
# Outputs: Archived registration path on STDOUT. Diagnostics on STDERR and receipts in the
#   attempt.
# Returns: 0 after durable retirement. Exits nonzero on refusal or ambiguous execution.
destroy_or_resume() {
  local sealed_plan=$1 attempts recorded applied state_sha retirement status
  local attempted_file="$PLAN_DIR/destroy-attempted.json" applied_file="$PLAN_DIR/destroy-applied.json"
  local verified_file="$PLAN_DIR/destroy-verified.json" retired_file="$PLAN_DIR/retired-registration.json"
  check_approval "$APPROVER" "$APPROVAL_UTC"
  check_no_pending_apply
  ! path_exists "$retired_file" || refuse 'A retired registration already exists in this attempt.'
  attempts=$(approved_operation | jq -cS --arg uid "$EXPECTED_UID" --arg state_sha "$STATE_SHA256" \
    '. + {intent: "destroy", kubeSystemUid: $uid, priorStateSha256: $state_sha}')
  if ! path_exists "$attempted_file"; then
    ! path_exists "$DESTROY_PENDING" && ! path_exists "$applied_file" && ! path_exists "$verified_file" &&
      ! path_exists "$PLAN_DIR/destroy.log" || refuse 'A destroy is already pending. Use explicit Operations recovery.'
    [[ "$(clean_revision)" == "$ENV_REVISION" ]] ||
      refuse 'The reviewed environment changed. Save and separately approve a new destroy plan.'
    check_destroy_state
    check_backend "$sealed_plan"
    check_managed_identity
    check_destroy_state
    write_record "$DESTROY_PENDING" "$attempts"
    write_record "$attempted_file" "$attempts"
    if run_tofu 300s apply -no-color -input=false -lock-timeout=30s \
      -state="$STATE" -state-out="$STATE" -backup="$STATE.backup" "$sealed_plan" > /dev/null 2>&1; then
      printf 'OpenTofu destroy exited 0.\n' > "$PLAN_DIR/destroy.log"
    else
      status=$?
      printf 'OpenTofu destroy exited %s.\n' "$status" > "$PLAN_DIR/destroy.log"
      refuse 'OpenTofu did not confirm destroy success. Use explicit Operations recovery.'
    fi
    private_file "$STATE"
    state_sha=$(digest < "$STATE")
    write_record "$applied_file" "$(jq -cS --arg sha "$state_sha" '. + {postDestroyStateSha256: $sha}' <<< "$attempts")"
  fi
  recorded=$(evidence "$attempted_file" | jq -cS .)
  [[ "$recorded" == "$attempts" ]] || refuse 'The destroy attempt differs from this exact plan and approval.'
  # Retirement may be retried only after the exact destroy was confirmed.
  path_exists "$applied_file" || refuse 'There is no confirmed destroy. Use explicit Operations recovery.'
  applied=$(evidence "$applied_file")
  [[ "$(jq -cS 'del(.postDestroyStateSha256)' <<< "$applied")" == "$attempts" ]] ||
    refuse 'The confirmed destroy evidence differs from this exact plan and approval.'
  if path_exists "$DESTROY_PENDING"; then
    [[ "$(evidence "$DESTROY_PENDING" | jq -cS .)" == "$attempts" ]] ||
      refuse 'Another destroy is pending for the registered target.'
  else
    evidence "$verified_file" >/dev/null
  fi
  private_file "$STATE"
  [[ "$(digest < "$STATE")" == "$(jq -er .postDestroyStateSha256 <<< "$applied")" ]] &&
    jq -es 'length == 1 and .[0].resources == [] and .[0].outputs == {}' "$STATE" >/dev/null ||
    refuse 'The post-destroy state differs from the confirmed empty state.'
  check_daemon
  check_nodes_absent 'The registered kind nodes remain. The registration was retained.'
  retirement=$(jq -cS '. + {dockerNodesAbsent: true, emptyState: true}' <<< "$applied")
  if path_exists "$verified_file"; then
    [[ "$(evidence "$verified_file" | jq -cS .)" == "$retirement" ]] ||
      refuse 'The prior destroy verification differs from the current evidence.'
  else
    write_record "$verified_file" "$retirement"
  fi
  (
    lock_registry
    [[ "$(load_registration "$REGISTRATION" "$TARGET")" == "$INPUT" ]] ||
      refuse 'The registration changed before retirement.'
    mv -T -- "$REGISTRATION" "$retired_file" || refuse 'Could not archive the verified registration. Retry the same approved destroy.'
    sync -f -- "$retired_file"
    sync -f -- "$REGISTRY/$OWNER"
    rm -f -- "$DESTROY_PENDING"
    sync -f -- "$PLAN_ROOT"
  )
  printf '%s\n' "$retired_file"
}

# Create and check an encrypted destroy plan within the private attempt.
# Globals: Reads STATE, PLAN, PLAN_DIR, TARGET, and CLUSTER.
# Arguments: None. The caller holds the target lock and has loaded the destroy key.
# Outputs: Refusals on STDERR. A sanitized plan summary goes to plan.txt.
# Returns: 0 after validating the bound deletion and state. Exits nonzero on failure.
save_destroy_plan() {
  run_tofu 120s init -no-color -input=false -get=false -lockfile=readonly -backend-config="path=$STATE" \
    >/dev/null 2>&1 || refuse 'OpenTofu could not initialize the encrypted destroy attempt.'
  run_tofu 180s plan -destroy -no-color -input=false -refresh=false -lock-timeout=30s -out="$PLAN" \
    >/dev/null 2>&1 || refuse 'OpenTofu could not save the encrypted destroy plan.'
  check_destroy_plan "$PLAN"
  check_backend
  check_managed_identity
  check_destroy_state
  printf 'OpenTofu destroy plan for %s (%s)\n\n  - kind_cluster.baseline\n\nPlan: 0 to add, 0 to change, 1 to destroy.\n' \
    "$TARGET" "$CLUSTER" > "$PLAN_DIR/plan.txt"
}

# Verify a private ciphertext copy before executing the exact approved destroy.
# Globals: Reads BINDING, RUNTIME, PLAN, PLAN_SHA256, and STATE. Sets STATE_SHA256 and loads the
#   destroy key.
# Arguments: None. The caller holds the target lock.
# Outputs: Archived registration path on STDOUT. Diagnostics on STDERR.
# Returns: 0 after verified retirement. Exits nonzero on copy, approval, or teardown failure.
apply_destroy_plan() {
  local sealed_plan
  load_destroy_key
  STATE_SHA256=$(jq -r .priorStateSha256 <<< "$BINDING")
  # Verify the copy in the fresh runtime. Keep PLAN as the approved path in receipts.
  sealed_plan="$RUNTIME/saved.tfplan"
  cat -- "$PLAN" > "$sealed_plan" || refuse 'Could not copy the approved destroy plan.'
  [[ "$(digest < "$sealed_plan")" == "$PLAN_SHA256" ]] ||
    refuse 'The destroy plan snapshot differs from the exact approved file.'
  run_tofu 120s init -no-color -input=false -get=false -lockfile=readonly -backend-config="path=$STATE" \
    > /dev/null 2>&1 || refuse 'OpenTofu could not initialize the encrypted destroy attempt.'
  check_destroy_plan "$sealed_plan"
  destroy_or_resume "$sealed_plan"
}
