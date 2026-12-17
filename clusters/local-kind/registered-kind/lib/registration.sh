#!/usr/bin/env bash
#
# Purpose: Source from run.sh to verify that the
# provider, daemon, state, and Kubernetes identities agree.
# Dependencies: Bash, Git, Docker, jq, flock, kubectl, awk, grep, GNU coreutils.
# Author: k8s-infrastructure contributors
# Version: Git revision of this checkout

# Stop the current shell after emitting a refusal.
# Globals: None.
# Arguments: $1 is the diagnostic.
# Outputs: Diagnostic on STDERR.
# Returns: Exits 1.
refuse() { printf '%s\n' "$1" >&2; exit 1; }

# Require a canonical mode-0700 directory owned by the current user.
# Globals: None.
# Arguments: $1 is the absolute directory path.
# Outputs: Diagnostics on STDERR.
# Returns: 0 on success. Exits 1 on refusal.
private_dir() {
  [[ -d "$1" && -O "$1" && "$(realpath -e -- "$1")" == "$1" &&
     "$(stat -c '%a' -- "$1")" == 700 ]] || refuse "Use a canonical, private directory: $1"
}

# Keep private Operations files outside both reviewed source trees.
# Globals: Reads ENVIRONMENT and PROVIDER.
# Arguments: $1 is the canonical path to check.
# Outputs: Diagnostics on STDERR.
# Returns: 0 outside both trees. Exits 1 on refusal.
outside_checkouts() {
  case "$1" in
    "$ENVIRONMENT"|"$ENVIRONMENT"/*|"$PROVIDER"|"$PROVIDER"/*)
      refuse 'Keep private Operations paths outside both checkouts.' ;;
  esac
}

# Require an owned mode-0600 regular file without symlinks or extra hard links.
# Globals: None.
# Arguments: $1 is the file path.
# Outputs: Diagnostics on STDERR.
# Returns: 0 on success. Exits 1 on refusal.
private_file() {
  [[ -f "$1" && ! -L "$1" && -O "$1" && "$(stat -c '%a %h' -- "$1")" == '600 1' ]] ||
    refuse "Use a dedicated mode-0600 file: $1"
}

# Invoke only the provider checkout selected by this launcher.
registered() {
  [[ -x "$PROVIDER/.venv/bin/python" ]] ||
    refuse 'Declaration validator unavailable. Run make bootstrap in the provider checkout.'
  [[ -f "$PROVIDER/src/__init__.py" && -f "$PROVIDER/src/k8s_infrastructure_provider/__init__.py" ]] ||
    refuse 'Restore the reviewed provider package in this checkout.'
  local -a runner=(timeout --kill-after=5s 120s)
  case "$1" in plan|apply|verify) runner=(exec) ;; esac
  "${runner[@]}" "$PROVIDER/.venv/bin/python" -I -B -c '
import runpy, sys
sys.path.insert(0, sys.argv[1])
runpy.run_module("src.k8s_infrastructure_provider.registered", run_name="__main__")
' "$PROVIDER" "$@"
}

read_record() { registered read "$1"; }

# Run bounded Git with literal paths and replacement objects disabled.
# Globals: None.
# Arguments: $1 is the checkout. Remaining arguments are passed to Git.
# Outputs: Forwards Git STDOUT and STDERR.
# Returns: Git status or the timeout status.
git_at() {
  local checkout=$1
  shift
  timeout --kill-after=5s 30s git --no-replace-objects --literal-pathspecs \
    -C "$checkout" -c core.fsmonitor=false "$@"
}

# Read a regular file from a reviewed commit while excluding links and submodules.
# Globals: None.
# Arguments: $1 is the checkout, $2 the commit, and $3 the relative file path.
# Outputs: Exact blob bytes on STDOUT. Diagnostics on STDERR.
# Returns: 0 on success. Exits nonzero if the blob cannot be read.
stage_blob() {
  local checkout=$1 revision=$2 path=$3 entry
  entry=$(git_at "$checkout" ls-tree "$revision" -- "$path")
  [[ "$entry" == '100644 blob '* || "$entry" == '100755 blob '* ]] &&
    git_at "$checkout" cat-file blob "$revision:$path" ||
    refuse "A reviewed, regular Git input is required: $path"
}

# Keep the plan and recovery callers on the same reservation policy.
clean_revision() { registered revision "$ENVIRONMENT"; }
observe_daemon() { registered daemon "$1"; }
load_registration() { registered load "$REGISTRY" "$ENVIRONMENT" "$1" "$2"; }

# Treat dangling symlinks as occupied during identity and state checks.
# Globals: None.
# Arguments: $1 is the path to check.
# Outputs: None.
# Returns: 0 if occupied, 1 if absent.
path_exists() { [[ -e "$1" || -L "$1" ]]; }

# Serialize reservation and identity writes across the registry.
# Globals: Reads REGISTRY and opens file descriptor 8 until the calling shell exits.
# Arguments: None.
# Outputs: Diagnostics on STDERR.
# Returns: 0 with the lock held. Exits nonzero on failure.
lock_registry() {
  local directory_lock="$REGISTRY/.registry.lock"
  if path_exists "$directory_lock"; then private_file "$directory_lock"; fi
  # FD 8 stays open until the calling shell exits. UID writes and retirement
  # use a short subshell so they can release the registry lock independently.
  exec 8>>"$directory_lock"
  flock -w 15 8 || refuse 'The registration directory lock is busy.'
}

# Require the selected Docker socket to still identify the recorded daemon.
# Globals: Reads DOCKER_HOST and DAEMON.
# Arguments: None.
# Outputs: Diagnostics on STDERR.
# Returns: 0 on match. Exits 1 on mismatch or observation failure.
check_daemon() {
  [[ "$(observe_daemon "$DOCKER_HOST")" == "$DAEMON" ]] ||
    refuse 'Docker daemon ID differs from the registration.'
}

# Share node selectors with the create vacancy check.
check_nodes_absent() { registered absent "$PROFILE" "$1" <<< "$INPUT"; }

# Bind kubectl to the selected kubeconfig and context in an isolated environment.
# Globals: Reads PATH, RUNTIME, and CONTEXT.
# Arguments: $1 is the deadline, $2 the kubeconfig path, and the rest are kubectl arguments.
# Outputs: Forwards kubectl STDOUT and STDERR.
# Returns: kubectl status or the timeout status.
run_kubectl() {
  local deadline=$1 config=$2
  shift 2
  timeout --kill-after=5s "$deadline" env -i PATH="$PATH" HOME="$RUNTIME" \
    kubectl --kubeconfig "$config" --context "$CONTEXT" "$@"
}

# The caller holds FD 9 through daemon, state, kubeconfig and UID checks.
check_managed_identity() {
  check_daemon
  registered managed "$RUNTIME" <<< "$INPUT"
}

# Acquire the registered target lock and recheck the binding under that lock.
# Globals: Reads REGISTRATION, REGISTRY, OWNER, TARGET, and OPERATION. Sets ENVIRONMENT, INPUT,
#   LOCK, STATE, KUBECONFIG_PATH, CONTEXT, and EXPECTED_UID. Holds file descriptor 9 through
#   exit.
# Arguments: $1 is checked for commands that select an environment checkout.
# Outputs: Diagnostics on STDERR.
# Returns: 0 with the verified lock held. Exits nonzero on refusal.
lock_target() {
  [[ -e "$REGISTRATION" || -L "$REGISTRATION" ]] || refuse 'No registration exists for this target.'
  private_dir "$REGISTRY/$OWNER"
  private_file "$REGISTRATION"
  ENVIRONMENT=$(jq -er '.environment | strings' "$REGISTRATION")
  [[ -d "$ENVIRONMENT" && "$(realpath -e -- "$ENVIRONMENT")" == "$ENVIRONMENT" && "$ENVIRONMENT" != / ]] ||
    refuse 'The registered environment checkout path is unavailable or redirected.'
  outside_checkouts "$REGISTRY"
  INPUT=$(load_registration "$REGISTRATION" "$TARGET")
  if [[ ( "$OPERATION" == plan-destroy || "$OPERATION" == bootstrap || "$OPERATION" == collect-audit || "$OPERATION" == delegation ) &&
      "$(realpath -e -- "$1")" != "$ENVIRONMENT" ]]; then
    refuse 'Use the environment checkout originally selected for this registration.'
  fi
  LOCK=$(jq -r .lock <<< "$INPUT")
  exec 9>>"$LOCK"
  flock -w 15 9 || refuse 'The target lock is busy.'
  # The first read selects the lock. Recheck under that lock before using the binding.
  [[ "$(load_registration "$REGISTRATION" "$TARGET")" == "$INPUT" ]] ||
    refuse 'The registration changed while acquiring the target lock.'
  STATE=$(jq -r .state <<< "$INPUT")
  KUBECONFIG_PATH=$(jq -r .kubeconfig <<< "$INPUT")
  CONTEXT=$(jq -r .context <<< "$INPUT")
  EXPECTED_UID=$(jq -r '.kubeSystemUid // empty' <<< "$INPUT")
}

# Take the Docker endpoint and declaration from the validated target record.
# Globals: Reads INPUT. Sets DOCKER_HOST, DECLARATION_PATH, and RELATIVE_JSON_PATH. Clears
#   ambient Docker context and TLS overrides.
# Arguments: None.
# Outputs: Diagnostics on STDERR.
# Returns: 0 on success. Exits 1 for an unsupported locator or endpoint.
select_target_inputs() {
  DOCKER_HOST=$(jq -r .dockerHost <<< "$INPUT")
  DECLARATION_PATH=$(jq -r .declaration <<< "$INPUT")
  RELATIVE_JSON_PATH='^([A-Za-z0-9_-][A-Za-z0-9_.-]*/)*[A-Za-z0-9_-][A-Za-z0-9_.-]*\.json$'
  [[ "$DECLARATION_PATH" =~ $RELATIVE_JSON_PATH ]] || refuse 'Select a repository-relative JSON declaration path.'
  [[ "$DOCKER_HOST" =~ ^unix:///[^[:space:][:cntrl:]]+$ ]] ||
    refuse 'Use an explicit local Unix Docker socket.'
  unset DOCKER_CONTEXT DOCKER_TLS DOCKER_TLS_VERIFY DOCKER_CERT_PATH
}

# Cilium targets need the API UID before their nodes can become Ready.
requires_cni_bootstrap() {
  [[ "$PROFILE" == kind-recovery-qualification || "$PROFILE" == kind-perfeng-checkout ]]
}

# Project the reviewed profile for the remaining plan and recovery callers.
read_reviewed_inputs() {
  local inputs
  inputs=$(registered review "$ENVIRONMENT" "$ENV_REVISION" "$DECLARATION_PATH" "$TARGET")
  DECLARATION=$(jq -c .declaration <<< "$inputs")
  PROVIDER_REVISION=$(jq -r .revision <<< "$inputs")
  PIN_PATH=$(jq -r .providerPin <<< "$DECLARATION")
  PROFILE=$(jq -r .profile <<< "$DECLARATION")
  MODULE="clusters/local-kind/$PROFILE"
  CLUSTER=$(jq -r .clusterName <<< "$DECLARATION")
  if [[ "$INTENT" == destroy ]]; then
    jq -e '.disposable == true' <<< "$DECLARATION" >/dev/null || refuse 'Only a reviewed disposable target can be destroyed.'
    [[ -n "$EXPECTED_UID" ]] || refuse 'Destroy requires a registered live kube-system UID.'
  fi
  QUALIFICATION=$(jq -cS .qualification <<< "$inputs")
  CONSUMER=$(jq -r '.consumer // empty' <<< "$QUALIFICATION")
  HTTPS_PORT=$(jq -r '.httpsPort // empty' <<< "$QUALIFICATION")
  DATABASE_CAPABILITY=$(jq -r '.databaseCapability // false' <<< "$QUALIFICATION")
  APPROVED_TEMPLATES=$(jq -c '.approvedTemplates // []' <<< "$QUALIFICATION")
  DELEGATION_CLOSURE=$(jq -r '.audit.delegationClosure // false' <<< "$DECLARATION")
  AUDIT_POLICY_SHA256=$(jq -r '.auditPolicySha256 // empty' <<< "$QUALIFICATION")
  AUDIT_POLICY_PATH=''
  if [[ -n $AUDIT_POLICY_SHA256 ]]; then
    AUDIT_POLICY=$(jq -cS .policy <<< "$inputs")
    AUDIT_POLICY_PATH="$PLAN_ROOT/audit-policy.$AUDIT_POLICY_SHA256.json"
  fi
  case "$OPERATION" in
    plan-destroy|bootstrap|collect-audit|delegation)
      [[ "$(clean_revision)" == "$ENV_REVISION" ]] || refuse 'The environment changed while staging its inputs.' ;;
  esac
}

# Compare the reviewed cluster name and observed daemon to the reserved identity.
# Globals: Reads CLUSTER, DAEMON, and INPUT.
# Arguments: None.
# Outputs: Diagnostics on STDERR.
# Returns: 0 on match. Exits 1 if either identity differs.
check_reserved_identity() {
  [[ "$CLUSTER" == "$(jq -r .clusterName <<< "$INPUT")" ]] ||
    refuse 'The declaration changes the reserved cluster name.'
  [[ "$(jq -cS '.qualification // null' <<< "$INPUT")" == "$QUALIFICATION" ]] ||
    refuse 'The declaration differs from the reserved qualification profile, consumer, HTTPS port, audit policy, approved templates, or database capability.'
  [[ "$DAEMON" == "$(jq -r .daemonId <<< "$INPUT")" ]] ||
    refuse 'Docker daemon ID differs from the registration.'
}
