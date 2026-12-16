#!/usr/bin/env bash
#
# Purpose: Run the registered local kind lifecycle against the reviewed
# Infrastructure checkout and the Operations registry.
# Dependencies: Bash, Git, Docker, jq, flock, awk, grep, sed, GNU coreutils,
# cmp, and the locked provider Python environment for declaration validation.
# Planning and reconciliation use OpenTofu, kubectl, kind, and unzip
# as required by the selected command.
# Author: k8s-infrastructure contributors
# Version: Git revision of this checkout

set +x
set -euo pipefail

# Show the public command forms and the inputs needed for exact-plan approval.
# Globals: None.
# Arguments: None.
# Outputs: Help on STDOUT. Write errors on STDERR.
# Returns: 0 when help is written, nonzero on an output error.
usage() {
  cat <<'EOF'
Usage: bash clusters/local-kind/registered-kind/run.sh COMMAND [ARGUMENTS]
       bash clusters/local-kind/registered-kind/run.sh -h|--help

Commands
  register TARGET ENVIRONMENT CANDIDATE
  plan TARGET ENVIRONMENT
  apply TARGET PLAN SHA256 APPROVER APPROVAL_UTC
  verify TARGET PLAN
  bootstrap TARGET ENVIRONMENT
  qualify-baseline TARGET ABSOLUTE_VERIFIED_JSON
  collect-audit TARGET ENVIRONMENT
  delegation TARGET ENVIRONMENT configure|health|withdraw|qualify CONSUMER [OPERATION]
  delegation TARGET refresh ATTEMPT_SHA256
  plan-destroy TARGET ENVIRONMENT
  destroy TARGET PLAN SHA256 APPROVER APPROVAL_UTC

TARGET is an owner/target key. ENVIRONMENT is the reviewed environment
checkout. CANDIDATE is the private registration JSON file.

For lifecycle and delegation management commands, set KIND_REGISTRATIONS to
the private Operations registry. Prepare the provider Python environment
with make bootstrap before lifecycle operations. For plan and plan-destroy, set
KIND_PROVIDER_MIRROR to the qualified local provider mirror.

Delegation refresh uses the approved Operations handoff and Linux operator
UID. See Registered read-only refresh in docs/minimal-delegation.md.

Apply and destroy need separate approval for the absolute PLAN path and its
exact SHA256. Use YYYY-MM-DDTHH:MM:SSZ for APPROVAL_UTC. Use verify with the
original saved plan to resume after a confirmed apply.

Example
  bash clusters/local-kind/registered-kind/run.sh plan stargazer/sandbox "$ENVIRONMENT"

See docs/registered-kind-targets.md for setup, evidence, and recovery.
EOF
}

# Print help before resolving the checkout, loading libraries, or checking a target.
case "${1:-}" in
  -h|--help)
    usage
    exit 0
    ;;
esac

umask 077
unset RUNTIME EXPORTED_CONFIG TRACE_PLAN_BACKEND

# Prevent Git redirection or replacement objects from overriding the selected commit.
unset GIT_DIR GIT_COMMON_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_NAMESPACE \
  GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES
export GIT_NO_LAZY_FETCH=1

# Keep the caller's working directory for relative inputs. Read provider blobs
# from Git in the checkout that contains this launcher.
launcher=$(realpath -e -- "${BASH_SOURCE[0]}")
launcher_dir=${launcher%/*}
PROVIDER=$(realpath -e -- "$launcher_dir/../../..")

# Recognize the management form even when its environment is named refresh.
is_delegation_management_form() {
  [[ $# == 2 || $# == 3 ]] || return 1
  case "$1" in
    configure|health|withdraw|qualify) return 0 ;;
    *) return 1 ;;
  esac
}

# A refresh has a separate read-only handoff and needs no lifecycle access.
if [[ ${1:-} == delegation && ${3:-} == refresh ]] &&
  ! { [[ -n ${5:-} ]] && is_delegation_management_form "${@:4}"; }; then
  refresh_arguments=("${@:4}")
  # Just supplies empty placeholders for the optional management arguments.
  if [[ $# == 6 && -z $5 && -z $6 ]]; then refresh_arguments=("$4"); fi
  exec timeout --signal=KILL 15s python3 -I -B -c '
import sys
sys.path.insert(0, sys.argv[1])
from scripts.providers.local_kind.minimal_demo.delegation.refresh import main
raise SystemExit(main(sys.argv[2:]))
' "$PROVIDER" "$2" "${refresh_arguments[@]}"
fi

DATABASE_RELEASE_PATH=clusters/local-kind/isolated-network-local/database/releases.json
DATABASE_PINS_PATH=scripts/capabilities/database/pins.py
NETWORK_RELEASE_PATH=clusters/local-kind/isolated-network-local/releases.json
PROBES_PATH=clusters/local-kind/iac-pilot/rehearsal/probes.yaml

# Source the helpers in this process so its locks stay held through EXIT cleanup.
for library in registration plans apply argocd teardown; do
  source "$launcher_dir/lib/$library.sh"
done

# Stage the reviewed provider modules and selected registered project data.
# Check the lock against the dependency-only runtime environment. The staged
# legacy launcher imports scripts from this reviewed source.
stage_registered_runtime() {
  local tree="$RUNTIME/delegation-tree" git_dir asset_transport_entry
  local asset_transport=src/k8s_infrastructure_provider/asset_transport.py
  local -a files=(
    .python-version pyproject.toml uv.lock scripts
    "$DATABASE_RELEASE_PATH" "$@"
  )
  # Older reviewed revisions keep their transfer implementation in scripts/.
  asset_transport_entry=$(git_at "$PROVIDER" ls-tree "$PROVIDER_REVISION" -- "$asset_transport")
  if [[ -n $asset_transport_entry ]]; then
    files+=(src/__init__.py src/k8s_infrastructure_provider)
  fi
  git_at "$PROVIDER" ls-tree -r "$PROVIDER_REVISION" -- "${files[@]}" > "$tree"
  awk '$1 !~ /^100(644|755)$/ || $2 != "blob" {exit 1} END {if (!NR) exit 1}' "$tree" ||
    refuse 'The reviewed delegation inputs must be regular Git files.'
  mkdir -- "$RUNTIME/source"
  git_at "$PROVIDER" archive --format=tar "$PROVIDER_REVISION" -- "${files[@]}" |
    timeout --kill-after=5s 30s tar -xf - --no-same-owner --no-same-permissions -C "$RUNTIME/source"
  # Archive attributes can omit or rewrite files. Check the staged bytes in
  # bulk against the reviewed tree before importing Python.
  git_dir=$(git_at "$PROVIDER" rev-parse --absolute-git-dir)
  awk '{print $3}' "$tree" > "$RUNTIME/reviewed-blobs"
  cut -f 2- "$tree" |
    git_at "$RUNTIME/source" --git-dir "$git_dir" hash-object --no-filters --stdin-paths \
      > "$RUNTIME/staged-blobs" &&
    cmp -s -- "$RUNTIME/reviewed-blobs" "$RUNTIME/staged-blobs" ||
    refuse 'The staged delegation files differ from the reviewed Git inputs.'
}

# Run the pinned qualification module under the verified registered lock.
qualification_runtime() {
  local watchdog=$1
  shift
  [[ "$(ENVIRONMENT="$PROVIDER" clean_revision)" == "$PROVIDER_REVISION" ]] ||
    refuse 'Qualification bootstrap requires the clean checkout of the reviewed provider pin.'
  [[ -x "$PROVIDER/.venv/bin/python" ]] || refuse 'Run make bootstrap in the reviewed provider checkout.'
  local port=${HTTPS_PORT:-} consumer=${CONSUMER:-qual-baseline}
  local -a profile_files=() profile_args=()
  if [[ "$PROFILE" == kind-baseline ]]; then
    profile_args+=("$PROFILE" "$VERIFIED_CREATE_SHA256")
    stage_registered_runtime "$PROBES_PATH"
  else
    if [[ "$PROFILE" == kind-perfeng-checkout ]]; then
      profile_files+=("$PROBES_PATH")
      profile_args+=("$PROFILE")
      if [[ "$DATABASE_CAPABILITY" == true ]]; then
        profile_files+=("$MODULE/database.json")
        profile_args+=(--database)
      fi
    fi
    stage_registered_runtime \
      "$NETWORK_RELEASE_PATH" \
      clusters/local-kind/isolated-network-local/cilium-values.yaml \
      clusters/local-kind/isolated-local/addons/argo/releases.json "${profile_files[@]}"
  fi
  mkdir -- "$RUNTIME/tmp"
  (
    cd -- "$RUNTIME/source" || exit
    timeout --kill-after=5s "$watchdog" env -i PATH="$PATH" HOME="$RUNTIME" TMPDIR="$RUNTIME/tmp" \
      UV_CACHE_DIR="$RUNTIME/uv" UV_PROJECT_ENVIRONMENT="$PROVIDER/.venv" UV_PYTHON_DOWNLOADS=never \
      KUBECACHEDIR="$RUNTIME/kubectl" bash -c '
        uv --no-config sync --check --locked --offline --no-install-project || exit
        exec uv --no-config run --locked --offline --no-sync \
          "$UV_PROJECT_ENVIRONMENT/bin/python" -I -B -c "
import os
import sys
sys.path.insert(0, os.getcwd())
from scripts.providers.local_kind.registered_qualification import main
raise SystemExit(main())
" "$@"
      ' qualification "${profile_args[@]}" "$CLUSTER" "$TARGET" "$PROVIDER_REVISION" "$QUALIFICATION_DIR" \
      "$KUBECONFIG_PATH" "$EXPECTED_UID" "$DOCKER_HOST" "$port" "$consumer" "${AUDIT_POLICY_PATH:-}" \
      "${APPROVED_TEMPLATES:-[]}" "$@"
  )
}

# Select the private journal for the exact provider revision and live UID.
qualification_directory() {
  QUALIFICATION_DIR="$PLAN_ROOT/qualification.$EXPECTED_UID.$PROVIDER_REVISION"
}

# Install and qualify pinned substrate capabilities with the registered lock held.
run_registered_qualification() {
  check_managed_identity
  if [[ -n "$AUDIT_POLICY_PATH" ]]; then check_audit_policy "$AUDIT_POLICY_PATH"; fi
  qualification_directory
  mkdir -p -- "$QUALIFICATION_DIR"
  private_dir "$QUALIFICATION_DIR"
  qualification_runtime 1200s > "$PLAN_DIR/qualification.log" 2>&1 ||
    refuse "Registered substrate qualification stopped. Inspect the private phase receipt in $QUALIFICATION_DIR."
  check_managed_identity
  if [[ -n "$AUDIT_POLICY_PATH" ]]; then check_audit_policy "$AUDIT_POLICY_PATH"; fi
  cp -- "$QUALIFICATION_DIR/substrate-qualification.json" "$PLAN_DIR/substrate-qualification.json"
}

# Run only DNS and PVC fixtures against the exact verified disposable baseline.
qualify_baseline() {
  local attempted applied verified state_sha expected
  [[ "$PROFILE" == kind-baseline && "$OWNER" != perfeng && "$CLUSTER" != perfeng-local ]] &&
    jq -e '.disposable == true' <<< "$DECLARATION" >/dev/null ||
    refuse 'Baseline qualification requires a reviewed disposable non-Perfeng baseline.'
  check_no_pending_apply
  prepare_saved_operation
  check_managed_identity
  attempted=$(evidence "$PLAN_DIR/apply-attempted.json")
  applied=$(evidence "$PLAN_DIR/applied.json")
  verified=$(evidence "$PLAN_DIR/verified.json")
  check_approval "$(jq -r .approver <<< "$attempted")" "$(jq -r .approvalUtc <<< "$attempted")"
  state_sha=$(digest < "$STATE")
  expected=$(jq -cS --arg state "$state_sha" --arg uid "$EXPECTED_UID" \
    '. + {stateSha256: $state, kubeSystemUid: $uid, repeatPlanExit: 0}' <<< "$attempted")
  [[ "$(jq -cS 'del(.approver, .approvalUtc)' <<< "$attempted")" == "$(operation_record | jq -cS .)" &&
     "$(jq -cS 'del(.kubeSystemUid, .repeatPlanExit)' <<< "$expected")" == "$(jq -cS . <<< "$applied")" &&
     "$(jq -cS . <<< "$verified")" == "$expected" ]] ||
    refuse 'The baseline verification receipt differs from the approved plan, state or UID.'
  VERIFIED_CREATE_SHA256=$(printf '%s\n' "$expected" | digest)
  QUALIFICATION_DIR=$(mktemp -d "$PLAN_DIR/probes.XXXXXX")
  qualification_runtime 300s > "$QUALIFICATION_DIR/qualification.log" 2>&1 ||
    refuse "Baseline qualification stopped. Inspect private evidence in $QUALIFICATION_DIR."
  (check_managed_identity) ||
    refuse "The baseline identity changed during qualification. Inspect private evidence in $QUALIFICATION_DIR."
  [[ "$(digest < "$STATE")" == "$state_sha" ]] ||
    refuse "The baseline state changed during qualification. Inspect private evidence in $QUALIFICATION_DIR."
  local proof
  proof=$(evidence "$QUALIFICATION_DIR/substrate-qualification.json")
  jq -e --arg sha "$VERIFIED_CREATE_SHA256" --arg uid "$EXPECTED_UID" '
    .outcome == "qualified" and .verifiedCreateSha256 == $sha and .target.kubeSystemUid == $uid
  ' <<< "$proof" >/dev/null ||
    refuse "Baseline qualification evidence differs. Inspect private evidence in $QUALIFICATION_DIR."
  write_record "$QUALIFICATION_DIR/baseline-qualification.json" "$proof"
  printf '%s\n' "$QUALIFICATION_DIR/baseline-qualification.json"
}

# Verify and copy the retained native slice without mutating Kubernetes.
collect_registered_audit() {
  [[ "$PROFILE" == kind-recovery-qualification ]] ||
    refuse 'Audit collection requires the reviewed recovery qualification profile.'
  check_no_pending_apply
  prepare_plan_root
  PLAN_DIR=$(mktemp -d "$PLAN_ROOT/audit-collection.XXXXXX")
  RUNTIME=$(mktemp -d "$PLAN_DIR/.runtime.XXXXXX")
  arm_runtime_cleanup
  check_managed_identity
  check_audit_policy "$AUDIT_POLICY_PATH"
  qualification_directory
  private_dir "$QUALIFICATION_DIR"
  mkdir -- "$RUNTIME/collection"
  qualification_runtime 90s "$RUNTIME/collection" > "$PLAN_DIR/collection.log" 2>&1 ||
    refuse 'Registered audit collection stopped. Inspect the private collection log.'
  check_managed_identity
  check_audit_policy "$AUDIT_POLICY_PATH"
  mv -- "$RUNTIME/collection" "$PLAN_DIR/evidence"
  printf '%s\n' "$PLAN_DIR/evidence/audit-collection.json"
}

# Run the existing provider delegation command inside the registered lock.
# Arguments: $1 is the action, $2 the consumer, and $3 an optional private
# reviewed operation file. Outputs JSON only after rechecking target identity.
run_delegation() {
  local action=$1 consumer=$2 operation=${3:-} evidence status cutoff watchdog=620s
  local -a audit_args=()
  if [[ $# == 3 && -z "$operation" ]]; then set -- "$action" "$consumer"; fi
  is_delegation_management_form "$@" || refuse "$USAGE"
  case "$action" in
    withdraw) [[ $# == 3 ]] || refuse "$USAGE" ;;
    qualify)
      [[ $# == 2 ]] || refuse "$USAGE"
      [[ "$consumer" == qual-* ]] && jq -e '.disposable == true' <<< "$DECLARATION" >/dev/null ||
        refuse 'Delegation qualification requires a reviewed disposable target and qual- consumer.'
      # Let the 900-second qualifier publish its failure receipt before killing the process.
      watchdog=940s ;;
  esac
  if [[ $# == 3 ]]; then
    private_file "$operation"
    operation=$(realpath -e -- "$operation")
    outside_checkouts "$operation"
  fi
  [[ "$(ENVIRONMENT="$PROVIDER" clean_revision)" == "$PROVIDER_REVISION" ]] ||
    refuse 'Delegation requires the clean checkout of the reviewed provider pin.'
  check_no_pending_apply
  prepare_plan_root
  PLAN_DIR=$PLAN_ROOT
  RUNTIME=$(mktemp -d "$PLAN_ROOT/.runtime.XXXXXX")
  arm_runtime_cleanup
  check_managed_identity
  evidence="$PLAN_ROOT/delegation.$EXPECTED_UID"
  mkdir -p -- "$evidence"
  private_dir "$evidence"
  PLAN_DIR=$evidence
  if [[ "$DELEGATION_CLOSURE" == true ]]; then
    [[ "$consumer" == "$CONSUMER" ]] || refuse 'Delegation audit requires the reviewed consumer.'
    check_audit_policy "$AUDIT_POLICY_PATH"
    audit_args=("$DOCKER_HOST" "$AUDIT_POLICY_PATH")
  fi
  [[ -x "$PROVIDER/.venv/bin/python" ]] || refuse 'Run make bootstrap in the reviewed provider checkout.'
  stage_registered_runtime
  if (
    cd -- "$RUNTIME/source" || exit
    timeout --kill-after=5s "$watchdog" env -i PATH="$PATH" UV_CACHE_DIR="$RUNTIME/uv" \
      UV_PROJECT_ENVIRONMENT="$PROVIDER/.venv" UV_PYTHON_DOWNLOADS=never \
      KUBECACHEDIR="$RUNTIME/kubectl" bash -c '
        uv --no-config sync --check --locked --offline --no-install-project || exit
        exec uv --no-config run --locked --offline --no-sync \
          "$UV_PROJECT_ENVIRONMENT/bin/python" -I -B -c "
import os
import sys
sys.path.insert(0, os.getcwd())
from scripts.providers.local_kind.minimal_demo.delegation.cli import registered_main
raise SystemExit(registered_main())
" "$@"
      ' delegation "$action" "$consumer" "$CLUSTER" "$TARGET" "$PROVIDER_REVISION" "$evidence" \
      "$KUBECONFIG_PATH" "$EXPECTED_UID" "$operation" "${audit_args[@]}"
  ) > "$RUNTIME/delegation.json"; then
    :
  else
    status=$?
    case "$status" in
      124|137) printf '%s\n' 'Registered delegation watchdog expired. Inspect the private delegation evidence.' >&2 ;;
      *) printf '%s\n' 'Registered delegation did not complete. Inspect the private delegation evidence.' >&2 ;;
    esac
    exit "$status"
  fi
  check_managed_identity
  if jq -e '.launchGate? | has("handoffReady")' "$RUNTIME/delegation.json" >/dev/null 2>&1; then
    if cutoff=$(jq -er '.launchGate | select(.handoffReady) | .cutoff' "$RUNTIME/delegation.json"); then
      [[ "$(date -u +%Y-%m-%dT%H:%M:%SZ)" < "$cutoff" ]] ||
        refuse 'The reviewed launch cutoff passed before handoff. Inspect the private delegation evidence.'
    fi
    exec 9>&-
  fi
  cat -- "$RUNTIME/delegation.json"
}

USAGE='Select register, plan, apply, verify, bootstrap, qualify-baseline, collect-audit, delegation, plan-destroy or destroy. See --help for arguments.'
[[ $# -ge 3 ]] || refuse "$USAGE"
[[ "$(git_at "$PROVIDER" rev-parse --show-toplevel)" == "$PROVIDER" ]] ||
  refuse 'Select the provider checkout root.'
OPERATION=$1
TARGET=$2
INTENT=create
if [[ "$OPERATION" == plan-destroy || "$OPERATION" == destroy ]]; then INTENT=destroy; fi
[[ "$TARGET" =~ ^[a-z0-9]+(-[a-z0-9]+)*/[a-z0-9]+(-[a-z0-9]+)*$ ]] ||
  refuse 'Select an explicit owner/target key.'
REGISTRY=${KIND_REGISTRATIONS:?Set KIND_REGISTRATIONS to the Operations registry}
private_dir "$REGISTRY"
OWNER=${TARGET%/*}
REGISTRATION="$REGISTRY/$TARGET.json"
case "$OPERATION:$#" in
  register:4) load_candidate "$3" "$4" ;;
  plan:3|apply:6|verify:3|bootstrap:3|qualify-baseline:3|collect-audit:3|delegation:5|delegation:6|plan-destroy:3|destroy:6) lock_target "$3" ;;
  *) refuse "$USAGE" ;;
esac

select_target_inputs
PROFILE_FILES=(main.tf .terraform.lock.hcl)
PROVIDER_ADDRESS=registry.terraform.io/elioseverojunior/kind
PLAN_ROOT="$REGISTRY/.plans/$TARGET"
PENDING="$PLAN_ROOT/active-apply.json"
DESTROY_PENDING="$PLAN_ROOT/active-destroy.json"
case "$OPERATION" in
  apply|destroy) load_saved_plan "$3" "$4" "$5" "$6" ;;
  verify) load_saved_plan "$3" ;;
  qualify-baseline)
    [[ "$3" == */verified.json ]] || refuse 'Select the absolute path to the verified create receipt.'
    load_saved_plan "${3%/*}/saved.tfplan"
    ;;
  *) ENV_REVISION=$(clean_revision) ;;
esac
read_reviewed_inputs
DAEMON=$(observe_daemon "$DOCKER_HOST")

if [[ "$OPERATION" == register ]]; then
  register_target
  exit 0
fi
check_reserved_identity
if [[ "$OPERATION" != destroy ]]; then check_no_pending_destroy; fi

case "$OPERATION" in
  bootstrap) bootstrap_target ;;
  qualify-baseline) qualify_baseline ;;
  collect-audit) collect_registered_audit ;;
  delegation) run_delegation "${@:4}" ;;
  apply|verify)
    prepare_saved_operation
    apply_or_verify_saved_plan
    ;;
  destroy)
    prepare_saved_operation
    apply_destroy_plan
    ;;
  plan|plan-destroy) save_plan ;;
esac
