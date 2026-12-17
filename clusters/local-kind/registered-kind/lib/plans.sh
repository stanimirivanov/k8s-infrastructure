#!/usr/bin/env bash
#
# Purpose: Source from run.sh to save plans bound to reviewed inputs and
# validate exact approvals and evidence before execution.
# Dependencies: Bash, OpenTofu, jq, Git, Python, GNU coreutils.
# Author: k8s-infrastructure contributors
# Version: Git revision of this checkout

# Fingerprint exact bytes from STDIN.
# Globals: None.
# Arguments: None. Reads STDIN.
# Outputs: Lowercase SHA-256 on STDOUT. Tool errors on STDERR.
# Returns: 0 on success, nonzero on a read or write failure.
digest() { sha256sum | cut -d ' ' -f 1; }

# Create the plan directories and validate their privacy before staging.
# Globals: Reads REGISTRY, OWNER, and PLAN_ROOT.
# Arguments: None.
# Outputs: Diagnostics on STDERR.
# Returns: 0 on success. Exits nonzero on creation or permission failure.
prepare_plan_root() {
  local directory
  for directory in "$REGISTRY/.plans" "$REGISTRY/.plans/$OWNER" "$PLAN_ROOT"; do
    mkdir -p -- "$directory"
    private_dir "$directory"
  done
}

# Run pinned OpenTofu against the staged attempt with a fresh child environment.
# Globals: Reads PATH, TRACE_PLAN_BACKEND, INTENT, RUNTIME, PLAN_DIR, DOCKER_HOST, TOFU_CONFIG,
#   and DESTROY_ENCRYPTION for teardown.
# Arguments: $1 is the deadline. Remaining arguments go to OpenTofu.
# Outputs: Forwards tool STDOUT and STDERR. Callers route sensitive output to private files or
#   capture.
# Returns: OpenTofu status or the timeout status. Exits 1 if the destroy key fails validation.
run_tofu() {
  local deadline=$1
  shift
  local -a logging=() encryption=()
  if [[ ${TRACE_PLAN_BACKEND:-} == yes ]]; then logging=(TF_LOG=JSON TF_LOG_PROVIDER=OFF); fi
  if [[ "$INTENT" == destroy ]]; then
    check_destroy_key
    encryption=("TF_ENCRYPTION=$DESTROY_ENCRYPTION")
  fi
  # Use kind's single default kubeconfig path in the new private runtime or plan directory.
  timeout --verbose --kill-after=5s "$deadline" env -i PATH="$PATH" HOME="${RUNTIME:-$PLAN_DIR}" \
    DOCKER_HOST="$DOCKER_HOST" KIND_EXPERIMENTAL_PROVIDER=docker TF_CLI_CONFIG_FILE="$TOFU_CONFIG" \
    TF_DATA_DIR="${RUNTIME:-$PLAN_DIR/.terraform}" TF_WORKSPACE=default CHECKPOINT_DISABLE=1 \
    "${logging[@]}" "${encryption[@]}" tofu -chdir="$PLAN_DIR" "$@"
}

check_audit_policy() {
  local file=$1
  private_file "$file"
  [[ "$(digest < "$file")" == "$AUDIT_POLICY_SHA256" ]] ||
    refuse 'The saved audit policy differs from the reviewed declaration.'
}

# Encrypted teardown supplies the key and keeps decrypted output off disk.
check_plan_version() { run_tofu 15s version -json 2>/dev/null | registered version; }
check_plan_shape() { run_tofu 60s show -json "$1" 2>/dev/null | registered shape "$PLAN_DIR" "$INTENT"; }
check_backend() {
  TRACE_PLAN_BACKEND=yes run_tofu 60s graph -no-color -plan="${1:-$PLAN}" 2>&1 >/dev/null |
    registered backend "$STATE" || refuse 'OpenTofu could not validate the saved backend and state. Check for a stale plan.'
}
check_approval() { registered approval "$1" "$2"; }
require_database_apply() { registered database "$ENV_REVISION" <<< "$INPUT"; }
operation_record() { registered operation "$PLAN_DIR" "$ENV_REVISION" "$PLAN_SHA256" "$INTENT" <<< "$INPUT"; }

write_record() {
  registered write "$1" <<< "$2"
}

evidence() {
  read_record "$1"
}

approved_operation() {
  operation_record | jq -cS --arg approver "$APPROVER" --arg time "$APPROVAL_UTC" \
    '. + {approver: $approver, approvalUtc: $time}'
}

clean_runtime() {
  local status=$?
  if [[ -n "${RUNTIME:-}" ]]; then rm -rf -- "$RUNTIME"; fi
  if (( status != 0 )); then printf 'Operation stopped. Private evidence is in %s\n' "$PLAN_DIR" >&2; fi
}

arm_runtime_cleanup() {
  trap clean_runtime EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
}

check_no_pending_apply() {
  ! path_exists "$PENDING" || refuse 'An apply is pending. Resume verification or use explicit Operations recovery.'
}

check_no_pending_destroy() {
  ! path_exists "$DESTROY_PENDING" || refuse 'A destroy is pending. Resume its verified retirement or use explicit Operations recovery.'
}

# Consume the shared checked snapshot under the caller's existing target lock.
load_saved_plan() {
  PLAN=$1 PLAN_DIR=${1%/*}
  BINDING=$(registered load-plan "$PLAN" "${2:-}" "$INTENT" <<< "$INPUT")
  ENV_REVISION=$(jq -er .environmentRevision <<< "$BINDING")
  if [[ "$INTENT" == destroy ]]; then
    PLAN_SHA256=$2 APPROVER=$3 APPROVAL_UTC=$4
  else
    PLAN_SHA256=$(evidence "$PLAN_DIR/applied.json" | jq -er .planSha256)
  fi
  TOFU_CONFIG="$PLAN_DIR/opentofu.tfrc"
}

prepare_saved_operation() {
  RUNTIME=$(mktemp -d "$PLAN_DIR/.runtime.XXXXXX")
  arm_runtime_cleanup
}

# Keep only encrypted deletion orchestration until the teardown migration.
save_plan() {
  check_no_pending_apply
  prepare_plan_root
  PLAN_DIR=$(mktemp -d "$PLAN_ROOT/destroy.XXXXXX")
  prepare_saved_operation
  check_managed_identity
  STATE_SHA256=$(digest < "$STATE")
  load_destroy_key
  TOFU_CONFIG="$PLAN_DIR/opentofu.tfrc"
  registered stage "$PLAN_DIR" "$ENV_REVISION" "$STATE_SHA256" destroy <<< "$INPUT"
  PLAN="$PLAN_DIR/saved.tfplan"
  check_plan_version
  save_destroy_plan
  registered publish "$PLAN_DIR" "$ENV_REVISION" "" destroy <<< "$INPUT"
}
