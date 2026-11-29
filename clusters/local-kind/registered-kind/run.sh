#!/usr/bin/env bash
set +x
set -euo pipefail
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

# Source the helpers in this process so its locks stay held through EXIT cleanup.
for library in registration plans apply argocd teardown; do
  source "$launcher_dir/lib/$library.sh"
done

USAGE='Select register TARGET ENVIRONMENT CANDIDATE, plan|plan-destroy|bootstrap TARGET ENVIRONMENT, apply|destroy TARGET PLAN SHA256 APPROVER APPROVAL_UTC, or verify TARGET PLAN.'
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
  plan:3|apply:6|verify:3|bootstrap:3|plan-destroy:3|destroy:6) lock_target "$3" ;;
  *) refuse "$USAGE" ;;
esac

select_target_inputs
MODULE=clusters/local-kind/kind-baseline
PROFILE_FILES=(main.tf .terraform.lock.hcl)
PROVIDER_ADDRESS=registry.terraform.io/elioseverojunior/kind
PLAN_ROOT="$REGISTRY/.plans/$TARGET"
PENDING="$PLAN_ROOT/active-apply.json"
DESTROY_PENDING="$PLAN_ROOT/active-destroy.json"
case "$OPERATION" in
  apply|destroy) load_saved_plan "$3" "$4" "$5" "$6" ;;
  verify) load_saved_plan "$3" ;;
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
