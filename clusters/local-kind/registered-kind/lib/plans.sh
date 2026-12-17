#!/usr/bin/env bash
#
# Purpose: Support remaining qualification, bootstrap and delegation callers.
# Dependencies: Bash, jq, Python, GNU coreutils.
# Author: k8s-infrastructure contributors
# Version: Git revision of this checkout

# Fingerprint exact bytes from STDIN.
# Globals: None.
# Arguments: None. Reads STDIN.
# Outputs: Lowercase SHA-256 on STDOUT. Tool errors on STDERR.
# Returns: 0 on success, nonzero on a read or write failure.
digest() { sha256sum | cut -d ' ' -f 1; }

prepare_plan_root() { registered root "$TARGET"; }

check_audit_policy() {
  local file=$1
  private_file "$file"
  [[ "$(digest < "$file")" == "$AUDIT_POLICY_SHA256" ]] ||
    refuse 'The saved audit policy differs from the reviewed declaration.'
}

check_approval() { registered approval "$1" "$2"; }
require_database_apply() { registered database "$ENV_REVISION" <<< "$INPUT"; }
operation_record() { registered operation "$PLAN_DIR" "$ENV_REVISION" "$PLAN_SHA256" <<< "$INPUT"; }

write_record() {
  registered write "$1" <<< "$2"
}

evidence() {
  read_record "$1"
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

# Baseline qualification consumes the verified create snapshot.
load_saved_plan() {
  PLAN=$1 PLAN_DIR=${1%/*}
  ENV_REVISION=$(registered load-plan "$PLAN" <<< "$INPUT")
  PLAN_SHA256=$(evidence "$PLAN_DIR/applied.json" | jq -er .planSha256)
}

prepare_saved_operation() {
  RUNTIME=$(mktemp -d "$PLAN_DIR/.runtime.XXXXXX")
  arm_runtime_cleanup
}
