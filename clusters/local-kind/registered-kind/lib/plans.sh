#!/usr/bin/env bash
#
# Purpose: Source from run.sh to save plans bound to reviewed inputs and
# validate exact approvals and evidence before execution.
# Dependencies: Bash, OpenTofu, jq, Git, unzip, cmp, sed, GNU coreutils.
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

# Produce the reviewed inputs for this attempt's exact OpenTofu plan.
profile_variables() {
  local qualification='{}'
  if [[ "$PROFILE" == kind-recovery-qualification ]]; then
    qualification=$(jq -n --arg path "$AUDIT_POLICY_PATH" --arg consumer "$CONSUMER" \
      --argjson port "$HTTPS_PORT" '{audit_policy_path: $path, consumer: $consumer, https_port: $port}')
  elif [[ "$PROFILE" == kind-perfeng-checkout ]]; then
    qualification=$(jq -n --argjson port "$HTTPS_PORT" --arg path "$AUDIT_POLICY_PATH" '{https_port: $port} + (if $path == "" then {} else {audit_policy_path:$path} end)')
  fi
  jq -n --arg name "$CLUSTER" --arg digest "$BINDING_SHA256" --argjson qualification "$qualification" '
    {cluster_name: $name, plan_binding_sha256: $digest} + $qualification
  '
}

# Accept only private policy bytes that match the reviewed declaration.
check_audit_policy() {
  local file=$1
  private_file "$file"
  [[ "$(digest < "$file")" == "$AUDIT_POLICY_SHA256" ]] ||
    refuse 'The saved audit policy differs from the reviewed declaration.'
}

# Gate private archive, envelope and graph assumptions before using this CLI.
# Globals: Reads PROVIDER_ADDRESS and the staged lock via run_tofu.
# Arguments: None.
# Outputs: A fixed diagnostic on STDERR, never version or provider output.
# Returns: 0 on the qualified toolchain. Exits 1 on mismatch or failure.
check_plan_version() {
  run_tofu 15s version -json 2>/dev/null |
    jq -es --arg provider "$PROVIDER_ADDRESS" '
      length == 1 and .[0].terraform_version == "1.13.10"
        and .[0].provider_selections == {($provider): "0.0.4"}
    ' >/dev/null 2>&1 ||
    refuse 'Use OpenTofu 1.13.10 and the reviewed kind 0.0.4 lock. Requalify saved plans before upgrading.'
}

# Select the bound cluster from one documented show result, never emit prior state.
# Globals: Reads INTENT, CLUSTER, BINDING_SHA256, PROFILE and PROVIDER_ADDRESS.
# Arguments: $1 is the approved plan or its private snapshot.
# Outputs: Expected node topology on STDOUT. Sensitive diagnostics are discarded.
# Returns: 0 for the expected plan, nonzero on mismatch or tool error.
check_plan_shape() {
  run_tofu 60s show -json "$1" 2>/dev/null |
    jq -ces --arg cluster "$CLUSTER" --arg binding "$BINDING_SHA256" --arg provider "$PROVIDER_ADDRESS" \
      --arg intent "$INTENT" --arg profile "$PROFILE" --argjson variables "$(profile_variables)" '
      select(length == 1) | .[0]
      | select(.format_version == "1.2" and .terraform_version == "1.13.10" and .errored == false)
      | select(.variables.cluster_name.value == $cluster and .variables.plan_binding_sha256.value == $binding)
      | select($profile == "kind-baseline" or (.variables | with_entries(.value |= .value) | if .audit_policy_path == null then del(.audit_policy_path) else . end) == $variables)
      | select(.configuration.provider_config ==
          {kind: {name: "kind", full_name: $provider, version_constraint: "0.0.4"}})
      | select(.configuration.root_module |
          (.module_calls // {}) == {} and (.outputs // {}) == {}
          and (.resources | length == 1 and .[0].address == "kind_cluster.baseline"
            and .[0].provider_config_key == "kind" and (.[0].provisioners // []) == []))
      | select((.resource_drift // []) == [] and (.deferred_changes // []) == [] and (.output_changes // {}) == {})
      | .resource_changes | select(type == "array" and length == 1) | .[0]
      | select(.address == "kind_cluster.baseline" and .mode == "managed" and .provider_name == $provider
        and .previous_address == null and .deposed == null and .change.importing == null)
      | .change
      | if $intent == "destroy" then select(.actions == ["delete"] and .after == null) | .before
        else select(.actions == ["create"]) | .after end
      | select(.name == $cluster and .networking.api_server_address == "127.0.0.1")
    ' 2>/dev/null | check_profile_topology 2>/dev/null || {
      printf '%s\n' 'Check the reviewed profile and OpenTofu 1.13.10 show format 1.2 before retrying.' >&2
      return 1
    }
}

# Check the reviewed topology in a create plan's after or a destroy plan's before.
# Globals: Reads PROFILE, CLUSTER, and HTTPS_PORT.
# Arguments: None. Reads the selected cluster resource on STDIN.
# Outputs: Expected node topology JSON on STDOUT.
# Returns: 0 on match, nonzero on any difference.
check_profile_topology() {
  local port=null
  # Only the checkout topology compares a listener with the reviewed port.
  if [[ "$PROFILE" == kind-perfeng-checkout ]]; then port=$HTTPS_PORT; fi
  jq -ce --arg profile "$PROFILE" --arg cluster "$CLUSTER" --arg audit "${AUDIT_POLICY_PATH:-}" --argjson port "$port" '
    if $profile == "kind-perfeng-checkout" then
      select(.networking.disable_default_cni == true and .networking.kube_proxy_mode == "none"
        and .wait_for_ready == 0 and .wait_for_nodes_ready == false)
      | .node as $nodes
      | select(($nodes | map(.role)) == ["control-plane", "worker", "worker"])
      | select(($nodes | map(.labels)) == ([
          {workload: "control-plane", "k8s-infrastructure.io/role": "control-plane"},
          {workload: "performance-generator", "perfeng.io/node-type": "generator", "k8s-infrastructure.io/role": "worker"},
          {workload: "sut", "perfeng.io/node-type": "sut", "k8s-infrastructure.io/role": "worker"}
        ] | map(. + {"k8s-infrastructure.io/consumer": "perfeng-checkout"})))
      | select(all($nodes[]; if .role == "control-plane" and $audit != "" then
          (.extra_mounts | length == 1) and .extra_mounts[0].host_path == $audit
          and .extra_mounts[0].container_path == "/etc/kubernetes/qualification-audit-policy.json"
          and .extra_mounts[0].read_only == true and (.kubeadm_config_patches | length == 1)
          and ((.kubeadm_config_patches[0] | fromjson).apiServer as $server
            | $server.extraArgs["audit-log-mode"] == "blocking-strict"
            and $server.extraArgs["audit-policy-file"] == "/etc/kubernetes/qualification-audit-policy.json"
            and $server.extraArgs["audit-log-path"] == "/var/log/qualification-audit/audit.log"
            and $server.extraArgs["audit-log-format"] == "json"
            and any($server.extraVolumes[]; .hostPath == $server.extraArgs["audit-policy-file"]
              and .mountPath == .hostPath and .pathType == "File" and .readOnly == true)
            and any($server.extraVolumes[]; .hostPath == "/var/log/qualification-audit"
              and .mountPath == .hostPath and .pathType == "DirectoryOrCreate"))
        else (.extra_mounts // []) == [] and (.kubeadm_config_patches // []) == [] end))
      | select(($nodes | map(.extra_port_mappings // [])) == [[], [], [{
          container_port: $port, host_port: $port,
          listen_address: "127.0.0.1", protocol: "TCP"
        }]])
      | .node
    else .node | select(map(.role) == ["control-plane", "worker"])
    end
    | to_entries | map({name: ($cluster + "-" + .value.role + (if .key == 2 then "2" else "" end)),
         role: .value.role, labels: ((.value.labels // {}) + (if .value.role == "control-plane"
           then {"node-role.kubernetes.io/control-plane": ""} else {} end))})
  '
}

# Verify the plan's embedded local backend and freshness using read-only graph output.
# Globals: Reads PLAN as a default and STATE as the expected backend.
# Arguments: $1 optionally selects the exact plan copy to examine.
# Outputs: Diagnostics on STDERR. The backend trace is inspected internally.
# Returns: 0 on match. Exits 1 on a stale plan or backend mismatch.
check_backend() {
  # OpenTofu 1.13.10 graph checks the embedded plan backend and state freshness read-only.
  local checked_plan=${1:-$PLAN} matched backend
  backend=$(printf 'backend/local: state manager for workspace "default" will:\n - read initial snapshot from %s\n - write new snapshots to %s\n - create any backup at %s.backup' \
    "$STATE" "$STATE" "$STATE")
  # Retain two flags only. A successful graph still needs both exact path and type evidence.
  matched=$(TRACE_PLAN_BACKEND=yes run_tofu 60s graph -no-color -plan="$checked_plan" 2>&1 >/dev/null |
    jq -Rn --arg backend "$backend" '
      reduce (inputs | fromjson? | select(."@level" == "trace") | ."@message") as $message
        ({}; if $message == "Meta.BackendForLocalPlan: instantiated backend of type *local.Local"
             then .local = true elif $message == $backend then .paths = true else . end)
      | .local and .paths
    ' 2>/dev/null) ||
    refuse 'OpenTofu could not validate the saved backend and state. Check for a stale plan.'
  [[ "$matched" == true ]] ||
    refuse 'The saved plan backend differs from the registered local state or its trace changed. Check OpenTofu 1.13.10.'
}

# Preview the reviewed database inputs without contacting an asset host or cluster.
# Globals: Reads the selected provider revision, input paths and cluster name.
# Arguments: None.
# Outputs: Public selection and storage effects as JSON on STDOUT.
# Returns: 0 on success. Exits nonzero on missing or invalid pins.
database_preview() {
  local profile release network contract
  contract=$(< "$PROVIDER/$DATABASE_PINS_PATH")
  [[ -n "$contract" && "$contract" == "$(stage_blob "$PROVIDER" "$PROVIDER_REVISION" "$DATABASE_PINS_PATH")" ]] ||
    refuse 'Use the checkout containing the reviewed database pin validator.'
  profile=$(stage_blob "$PROVIDER" "$PROVIDER_REVISION" "$MODULE/database.json")
  release=$(stage_blob "$PROVIDER" "$PROVIDER_REVISION" "$DATABASE_RELEASE_PATH")
  network=$(stage_blob "$PROVIDER" "$PROVIDER_REVISION" "$NETWORK_RELEASE_PATH")
  timeout --kill-after=5s 15s python3 -I -B -c "$contract"$'\nimport sys\nraise SystemExit(preview(sys.argv[1:]))' \
    "$profile" "$release" "$network" "$CLUSTER" ||
    refuse 'The reviewed database capability pins are invalid.'
}

# Compare staged declarations and provider files with the bound reviewed Git objects.
# Globals: Reads PLAN_DIR, BINDING, ENVIRONMENT, ENV_REVISION, DECLARATION_PATH, PIN_PATH,
#   PROFILE_FILES, PROVIDER, PROVIDER_REVISION, MODULE, CLUSTER, BINDING_SHA256,
#   PROVIDER_ADDRESS, and TOFU_CONFIG.
# Arguments: None.
# Outputs: Diagnostics on STDERR.
# Returns: 0 on match. Exits nonzero on refusal or an unreadable input.
check_snapshot() {
  local path file
  for file in declaration.json provider-pin.json registration.json binding.json main.tf \
    .terraform.lock.hcl target.auto.tfvars.json opentofu.tfrc; do
    private_file "$PLAN_DIR/$file"
  done
  [[ "$(digest < "$PLAN_DIR/declaration.json")" == "$(jq -r .declarationSha256 <<< "$BINDING")" &&
     "$(digest < "$PLAN_DIR/provider-pin.json")" == "$(jq -r .providerPinSha256 <<< "$BINDING")" &&
     "$(digest < "$PLAN_DIR/registration.json")" == "$(jq -r .registrationSha256 <<< "$BINDING")" ]] ||
    refuse 'The saved registration or declaration snapshot differs from its binding.'
  stage_blob "$ENVIRONMENT" "$ENV_REVISION" "$DECLARATION_PATH" | cmp -s - "$PLAN_DIR/declaration.json" &&
    stage_blob "$ENVIRONMENT" "$ENV_REVISION" "$PIN_PATH" | cmp -s - "$PLAN_DIR/provider-pin.json" ||
    refuse 'The saved declaration or provider pin differs from the reviewed environment commit.'
  for file in "${PROFILE_FILES[@]}"; do
    stage_blob "$PROVIDER" "$PROVIDER_REVISION" "$MODULE/$file" | cmp -s - "$PLAN_DIR/$file" ||
      refuse 'The staged module differs from the reviewed provider commit.'
  done
  for path in "$PLAN_DIR"/* "$PLAN_DIR"/.[!.]*; do
    case "${path##*/}" in
      main.tf|target.auto.tfvars.json) ;;
      *.tf|*.tf.json|*.tofu|*.tofu.json|terraform.tfvars|terraform.tfvars.json|*.auto.tfvars|*.auto.tfvars.json)
        if path_exists "$path"; then refuse 'Unexpected configuration in the saved plan directory.'; fi ;;
    esac
  done
  jq -e --argjson expected "$(profile_variables)" '. == $expected' "$PLAN_DIR/target.auto.tfvars.json" >/dev/null ||
    refuse 'The staged inputs differ from the saved binding.'
  if [[ -n "$AUDIT_POLICY_PATH" ]]; then check_audit_policy "$PLAN_DIR/audit-policy.json"; fi
  if [[ "$DATABASE_CAPABILITY" == true ]]; then
    private_file "$PLAN_DIR/database-capability.json"
    database_preview | cmp -s - "$PLAN_DIR/database-capability.json" ||
      refuse 'The saved database capability preview differs from the reviewed provider pin.'
  fi
  local mirror
  mirror=$(jq -er --arg provider "$PROVIDER_ADDRESS" '
    .provider_installation[0].filesystem_mirror[0].path as $path
    | select(. == {provider_installation: [{filesystem_mirror: [{path: $path, include: [$provider]}]}]})
    | $path | strings
  ' "$TOFU_CONFIG") || refuse 'The saved CLI configuration must install only the locked kind provider from its mirror.'
  [[ -d "$mirror" && "$(realpath -e -- "$mirror")" == "$mirror" && "$mirror" != *[[:cntrl:]]* ]] ||
    refuse 'The saved provider mirror is redirected or unavailable.'
}

# Bind the approval to the exact plan bytes and the attempt's checksum record.
# Globals: None.
# Arguments: $1 is the absolute saved plan path and $2 is the approved SHA-256.
# Outputs: Diagnostics on STDERR.
# Returns: 0 on match. Exits 1 if the plan or checksum record differs.
check_digest() {
  local plan=$1 approved_digest=$2 checksums="${1%/*}/SHA256SUMS"
  # The approval covers the exact saved plan bytes and the attempt's recorded checksum.
  private_file "$plan"
  private_file "$checksums"
  [[ "$approved_digest" =~ ^[a-f0-9]{64}$ && "$(digest < "$plan")" == "$approved_digest" &&
     "$(cat -- "$checksums")" == "$approved_digest  saved.tfplan" ]] ||
    refuse 'The saved plan SHA-256 does not match the exact approved file.'
}

# Read OpenTofu archive metadata or bytes with a bounded, isolated unzip.
# Globals: Reads PATH.
# Arguments: All arguments go to unzip.
# Outputs: Forwards unzip STDOUT and STDERR. Callers capture or compare member bytes.
# Returns: unzip status or the timeout status.
read_plan_archive() {
  timeout --kill-after=5s 15s env -i PATH="$PATH" unzip "$@"
}

# Require the reviewed root and provider lock inside a single-module plan archive.
# Globals: Reads PLAN and PLAN_DIR.
# Arguments: None.
# Outputs: Diagnostics on STDERR. Archive contents are compared internally.
# Returns: 0 on match. Exits nonzero on unexpected or unreadable members.
check_plan_archive() {
  # OpenTofu 1.13.10 embeds the configuration and serializes its dependency lock.
  local members expected
  expected=$(printf '%s\n' .terraform.lock.hcl tfconfig/m-/main.tf tfconfig/modules.json tfplan tfschemas tfstate tfstate-prev)
  members=$(read_plan_archive -Z1 -- "$PLAN" | LC_ALL=C sort)
  [[ "$members" == "$expected" ]] || refuse 'The saved plan archive has unexpected or duplicate members.'
  read_plan_archive -p -- "$PLAN" tfconfig/m-/main.tf | cmp -s - "$PLAN_DIR/main.tf" ||
    refuse 'The embedded module differs from the staged and reviewed provider module.'
  read_plan_archive -p -- "$PLAN" tfconfig/modules.json |
    jq -es '. == [[{Key: "", Dir: "."}]]' >/dev/null ||
    refuse 'The saved plan archive does not contain a single root module.'
  read_plan_archive -p -- "$PLAN" .terraform.lock.hcl |
    cmp -s - <(sed '1s/by "terraform init"/by "tofu init"/' "$PLAN_DIR/.terraform.lock.hcl") ||
    refuse 'The embedded dependency lock differs from the reviewed provider lock.'
}

# Publish operation evidence by renaming a private sibling file and syncing it.
# Globals: Uses the launcher's private umask.
# Arguments: $1 is the destination and $2 is the nonempty content.
# Outputs: Diagnostics on STDERR. The file receives the content and a trailing newline.
# Returns: 0 on success. Exits nonzero on missing content or I/O failure.
write_record() {
  local file=$1 contents=$2 temporary
  [[ -n "$contents" ]] || refuse 'Could not prepare the private operation record.'
  temporary=$(mktemp "${file%/*}/.record.XXXXXX")
  printf '%s\n' "$contents" > "$temporary"
  mv -T -- "$temporary" "$file"
  sync -f -- "$file"
}

# Build the plan and target identity fields shared by operation journals.
# Globals: Reads TARGET, PLAN, PLAN_SHA256, BINDING_SHA256, DAEMON, and STATE.
# Arguments: None.
# Outputs: Private operation JSON on STDOUT. Parser diagnostics on STDERR.
# Returns: jq status.
operation_record() {
  jq -nS --arg target "$TARGET" --arg plan "$PLAN" --arg digest "$PLAN_SHA256" \
    --arg binding "$BINDING_SHA256" --arg daemon "$DAEMON" --arg state "$STATE" '
    {schemaVersion: 1, target: $target, plan: $plan, planSha256: $digest,
      bindingSha256: $binding, daemonId: $daemon, state: $state}'
}

# Read a private operation receipt as a single object.
# Globals: None.
# Arguments: $1 is the evidence file path.
# Outputs: Compact receipt JSON on STDOUT. Diagnostics on STDERR.
# Returns: 0 on success, nonzero if unreadable or malformed. Exits 1 on path refusal.
evidence() {
  private_file "$1"
  read_record "$1"
}

# Require an existing log to be private before any append or replacement.
# Globals: None.
# Arguments: $1 is the log path.
# Outputs: Diagnostics on STDERR.
# Returns: 0 if absent or private. Exits 1 on refusal.
may_write_log() {
  if path_exists "$1"; then private_file "$1"; fi
}

# Validate the single-line approver and round-trip the approval time as UTC.
# Globals: None.
# Arguments: $1 is the approver name and $2 is the UTC timestamp.
# Outputs: Diagnostics on STDERR.
# Returns: 0 for valid metadata. Exits 1 on refusal.
check_approval() {
  local approver=$1 approval_utc=$2
  [[ "$approver" =~ [^[:space:]] && "$approver" != *[[:cntrl:]]* ]] ||
    refuse 'Use a single-line approver name from the approval record.'
  [[ "$approval_utc" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$ &&
     "$(date -u -d "$approval_utc" +%Y-%m-%dT%H:%M:%SZ)" == "$approval_utc" ]] ||
    refuse 'Use the UTC approval time in YYYY-MM-DDTHH:MM:SSZ form.'
}

# Attach approval metadata to the exact operation's journal fields.
# Globals: Reads APPROVER and APPROVAL_UTC plus the identity used by operation_record.
# Arguments: None.
# Outputs: Compact private approval JSON on STDOUT. Tool diagnostics on STDERR.
# Returns: 0 on success, nonzero if construction fails.
approved_operation() {
  operation_record | jq -cS --arg approver "$APPROVER" --arg time "$APPROVAL_UTC" \
    '. + {approver: $approver, approvalUtc: $time}'
}

# Remove transient runtime files while leaving evidence in the attempt directory.
# Globals: Reads RUNTIME, EXPORTED_CONFIG, and PLAN_DIR. Uses the status entering the trap.
# Arguments: None.
# Outputs: Private evidence location and cleanup diagnostics on STDERR.
# Returns: 0 on successful cleanup. I/O errors may exit nonzero.
clean_runtime() {
  local status=$?
  if [[ -n "${RUNTIME:-}" ]]; then rm -rf -- "$RUNTIME"; fi
  if [[ -n "${EXPORTED_CONFIG:-}" ]]; then rm -f -- "$EXPORTED_CONFIG"; fi
  if (( status != 0 )); then printf 'Operation stopped. Private evidence is in %s\n' "$PLAN_DIR" >&2; fi
}

# Register cleanup and signal exits in the process that holds the target lock.
# Globals: Installs EXIT, INT, and TERM traps in the current shell.
# Arguments: None.
# Outputs: None on installation.
# Returns: 0 on installation. INT and TERM exit 130 and 143 respectively.
arm_runtime_cleanup() {
  trap clean_runtime EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
}

# Refuse a new operation while an apply journal requires reconciliation.
# Globals: Reads PENDING.
# Arguments: None.
# Outputs: Diagnostics on STDERR.
# Returns: 0 if no apply is pending. Exits 1 otherwise.
check_no_pending_apply() {
  ! path_exists "$PENDING" || refuse 'An apply is pending. Resume verification or use explicit Operations recovery.'
}

# Protect a pending teardown journal until verified retirement or recovery.
# Globals: Reads DESTROY_PENDING.
# Arguments: None.
# Outputs: Diagnostics on STDERR.
# Returns: 0 if no destroy is pending. Exits 1 otherwise.
check_no_pending_destroy() {
  ! path_exists "$DESTROY_PENDING" || refuse 'A destroy is pending. Resume its verified retirement or use explicit Operations recovery.'
}

# Bind an existing attempt to the target and verify its approved digest before use.
# Globals: Reads INTENT, PLAN_ROOT, REGISTRY, OWNER, TARGET, ENVIRONMENT, and OPERATION. Sets
#   PLAN, PLAN_DIR, BINDING, BINDING_SHA256, ENV_REVISION, PLAN_SHA256, TOFU_CONFIG, and
#   approval metadata when supplied.
# Arguments: $1 is the absolute plan. Apply and destroy also pass SHA-256, approver, and UTC
#   time in $2 to $4. Verify reads the digest from applied.json.
# Outputs: Diagnostics on STDERR.
# Returns: 0 on success. Exits nonzero on binding, receipt, digest, or I/O failure.
load_saved_plan() {
  local attempt_prefix=plan directory
  PLAN=$1
  PLAN_DIR=${PLAN%/*}
  if [[ "$INTENT" == destroy ]]; then attempt_prefix=destroy; fi
  [[ "$PLAN" == "$PLAN_ROOT/$attempt_prefix."*/saved.tfplan && "${PLAN_DIR%/*}" == "$PLAN_ROOT" ]] ||
    refuse 'The absolute saved plan path must belong to the selected registered target.'
  for directory in "$REGISTRY/.plans" "$REGISTRY/.plans/$OWNER" "$PLAN_ROOT" "$PLAN_DIR"; do private_dir "$directory"; done
  private_file "$PLAN_DIR/REVIEW.md"
  private_file "$PLAN_DIR/binding.json"
  BINDING=$(read_record "$PLAN_DIR/binding.json")
  jq -e --arg target "$TARGET" --arg intent "$INTENT" '
    def sha: strings | test("^[a-f0-9]{64}$");
    def commit: strings | test("^([a-f0-9]{40}|[a-f0-9]{64})$");
    (del(.priorStateSha256) | keys == ["declarationSha256", "environmentRevision", "intent", "profile", "providerPinSha256",
      "providerRevision", "registrationSha256", "schemaVersion", "target"])
    and .schemaVersion == 1 and .target == $target and
      (.profile | IN("kind-baseline", "kind-recovery-qualification", "kind-perfeng-checkout"))
    and .intent == $intent
    and (if $intent == "destroy" then (.priorStateSha256 | sha) else (has("priorStateSha256") | not) end)
    and (.environmentRevision | commit) and (.providerRevision | commit)
    and ([.declarationSha256, .providerPinSha256, .registrationSha256] | all(.[]; sha))
  ' <<< "$BINDING" >/dev/null || refuse 'The plan binding is invalid or differs from the registered target.'
  BINDING_SHA256=$(digest < "$PLAN_DIR/binding.json")
  ENV_REVISION=$(jq -r .environmentRevision <<< "$BINDING")
  [[ "$(git_at "$ENVIRONMENT" rev-parse --show-toplevel)" == "$ENVIRONMENT" &&
     "$(git_at "$ENVIRONMENT" rev-parse --verify "$ENV_REVISION^{commit}")" == "$ENV_REVISION" ]] ||
    refuse 'The exact saved environment revision is unavailable.'
  if [[ "$OPERATION" == apply || "$OPERATION" == destroy ]]; then
    PLAN_SHA256=$2 APPROVER=$3 APPROVAL_UTC=$4
  else
    path_exists "$PLAN_DIR/applied.json" || refuse 'There is no confirmed apply. Inspect the attempt and use explicit Operations recovery.'
    PLAN_SHA256=$(evidence "$PLAN_DIR/applied.json" | jq -er .planSha256)
  fi
  check_digest "$PLAN" "$PLAN_SHA256"
  TOFU_CONFIG="$PLAN_DIR/opentofu.tfrc"
}

# Recheck saved inputs and registration before allocating an isolated runtime.
# Globals: Reads BINDING, PROVIDER_REVISION, PLAN_DIR, TARGET, INTENT, and INPUT. Sets RUNTIME
#   and installs cleanup traps.
# Arguments: None.
# Outputs: Diagnostics on STDERR.
# Returns: 0 on success. Exits nonzero if a comparison or runtime setup fails.
prepare_saved_operation() {
  local staged_registration current_registration
  [[ "$(jq -r .providerRevision <<< "$BINDING")" == "$PROVIDER_REVISION" ]] ||
    refuse 'The saved provider revision differs from the reviewed environment pin.'
  [[ "$(jq -r .profile <<< "$BINDING")" == "$PROFILE" ]] ||
    refuse 'The saved plan profile differs from the reviewed declaration.'
  check_snapshot
  staged_registration=$(load_registration "$PLAN_DIR/registration.json" "$TARGET")
  current_registration=$(jq -cS --arg intent "$INTENT" 'if $intent == "create" then del(.kubeSystemUid) else . end' <<< "$INPUT")
  [[ "$current_registration" == "$(jq -cS . <<< "$staged_registration")" ]] ||
    refuse 'The current registration differs from the saved target binding or UID.'
  RUNTIME=$(mktemp -d "$PLAN_DIR/.runtime.XXXXXX")
  arm_runtime_cleanup
}

# Stage reviewed inputs, save a plan, and publish the review record after hashing.
# Globals: Reads INTENT, KIND_PROVIDER_MIRROR, PLAN_ROOT, PROVIDER_ADDRESS, PROFILE_FILES,
#   PROVIDER, PROVIDER_REVISION, MODULE, ENVIRONMENT, ENV_REVISION, DECLARATION_PATH, PIN_PATH,
#   REGISTRATION, TARGET, CLUSTER, and STATE. Sets PLAN_DIR, RUNTIME for destroy, STATE_SHA256,
#   TOFU_CONFIG, BINDING_SHA256, PLAN, and PLAN_SHA256.
# Arguments: None.
# Outputs: Private REVIEW.md path on STDOUT. Errors on STDERR and tool output in attempt logs.
# Returns: 0 after review publication. Exits nonzero if staging or planning fails.
save_plan() {
  local file mirror attempt_prefix=plan
  check_no_pending_apply
  if [[ "$INTENT" == create ]]; then check_vacancy; fi
  mirror=${KIND_PROVIDER_MIRROR:?Set KIND_PROVIDER_MIRROR to the qualified local provider mirror}
  [[ -d "$mirror" && "$(realpath -e -- "$mirror")" == "$mirror" && "$mirror" != *[[:cntrl:]]* ]] ||
    refuse 'Use a canonical directory path for the local provider mirror.'

  prepare_plan_root
  if [[ "$INTENT" == destroy ]]; then attempt_prefix=destroy; fi
  PLAN_DIR=$(mktemp -d "$PLAN_ROOT/$attempt_prefix.XXXXXX")
  arm_runtime_cleanup
  STATE_SHA256=''
  if [[ "$INTENT" == destroy ]]; then
    RUNTIME=$(mktemp -d "$PLAN_DIR/.runtime.XXXXXX")
    check_managed_identity
    STATE_SHA256=$(digest < "$STATE")
    load_destroy_key
  fi
  TOFU_CONFIG="$PLAN_DIR/opentofu.tfrc"
  jq -n --arg mirror "$mirror" --arg provider "$PROVIDER_ADDRESS" \
    '{provider_installation: [{filesystem_mirror: [{path: $mirror, include: [$provider]}]}]}' > "$TOFU_CONFIG"
  for file in "${PROFILE_FILES[@]}"; do
    stage_blob "$PROVIDER" "$PROVIDER_REVISION" "$MODULE/$file" > "$PLAN_DIR/$file"
  done
  stage_blob "$ENVIRONMENT" "$ENV_REVISION" "$DECLARATION_PATH" > "$PLAN_DIR/declaration.json"
  stage_blob "$ENVIRONMENT" "$ENV_REVISION" "$PIN_PATH" > "$PLAN_DIR/provider-pin.json"
  cp -- "$REGISTRATION" "$PLAN_DIR/registration.json"
  jq -nS --arg target "$TARGET" --arg environment "$ENV_REVISION" --arg provider "$PROVIDER_REVISION" \
    --arg intent "$INTENT" --arg state_sha "$STATE_SHA256" --arg profile "$PROFILE" \
    --arg registration "$(digest < "$PLAN_DIR/registration.json")" \
    --arg declaration "$(digest < "$PLAN_DIR/declaration.json")" \
    --arg pin "$(digest < "$PLAN_DIR/provider-pin.json")" \
    '{schemaVersion: 1, target: $target, profile: $profile, intent: $intent,
      environmentRevision: $environment, providerRevision: $provider, registrationSha256: $registration,
      declarationSha256: $declaration, providerPinSha256: $pin}
    + (if $intent == "destroy" then {priorStateSha256: $state_sha} else {} end)' > "$PLAN_DIR/binding.json"
  BINDING_SHA256=$(digest < "$PLAN_DIR/binding.json")
  profile_variables > "$PLAN_DIR/target.auto.tfvars.json"
  if [[ -n "$AUDIT_POLICY_PATH" ]]; then
    printf '%s\n' "$AUDIT_POLICY" > "$PLAN_DIR/audit-policy.json"
  fi

  if [[ "$DATABASE_CAPABILITY" == true ]]; then
    database_preview > "$PLAN_DIR/database-capability.json"
  fi

  PLAN="$PLAN_DIR/saved.tfplan"
  check_plan_version
  if [[ "$INTENT" == destroy ]]; then
    save_destroy_plan
  else
    run_tofu 120s init -no-color -input=false -get=false -lockfile=readonly -backend-config="path=$STATE" > "$PLAN_DIR/init.log" 2>&1
    run_tofu 180s plan -no-color -input=false -refresh=false -lock-timeout=30s -out="$PLAN" > "$PLAN_DIR/plan.log" 2>&1
    check_plan_shape "$PLAN" >/dev/null 2>"$PLAN_DIR/show.log" || refuse 'The saved plan differs from the selected profile. See show.log.'
    run_tofu 60s show -no-color "$PLAN" > "$PLAN_DIR/plan.txt" 2>>"$PLAN_DIR/show.log"
  fi
  PLAN_SHA256=$(digest < "$PLAN")
  printf '%s  saved.tfplan\n' "$PLAN_SHA256" > "$PLAN_DIR/SHA256SUMS"
  printf '# Plan review\n\n- Target %s\n- Profile %s\n- Intent %s\n- Environment revision %s\n- Provider revision %s\n- Binding SHA-256 %s\n- Plan %s\n- SHA-256 %s\n' \
    "$TARGET" "$PROFILE" "$INTENT" "$ENV_REVISION" "$PROVIDER_REVISION" "$BINDING_SHA256" "$PLAN" "$PLAN_SHA256" > "$PLAN_DIR/.review"
  if [[ -n "$AUDIT_POLICY_PATH" ]]; then
    printf -- '- Audit policy SHA-256 %s (%s)\n' \
      "$AUDIT_POLICY_SHA256" "$PLAN_DIR/audit-policy.json" >> "$PLAN_DIR/.review"
  fi
  if requires_cni_bootstrap; then
    printf -- '- HTTPS listener 127.0.0.1:%s\n' "$HTTPS_PORT" >> "$PLAN_DIR/.review"
  fi
  if [[ "$DATABASE_CAPABILITY" == true ]]; then
    printf -- '- CloudNativePG database capability enabled. See database-capability.json for pinned assets, images, placement and storage.\n' >> "$PLAN_DIR/.review"
    if [[ "$INTENT" == destroy ]]; then
      printf -- '- Whole-target removal permanently destroys kind node-local retained data.\n' >> "$PLAN_DIR/.review"
    else
      printf -- '- Bootstrap installs non-default local-retained storage with Retain and WaitForFirstConsumer and runs neutral PostgreSQL and PVC fixtures.\n' >> "$PLAN_DIR/.review"
    fi
  fi
  mv -T -- "$PLAN_DIR/.review" "$PLAN_DIR/REVIEW.md"
  printf '%s\n' "$PLAN_DIR/REVIEW.md"
}
