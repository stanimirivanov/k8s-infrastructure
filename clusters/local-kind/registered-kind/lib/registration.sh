#!/usr/bin/env bash
#
# Purpose: Source from run.sh to reserve local kind targets and verify that the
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

# Parse exactly one JSON object from a file.
# Globals: None.
# Arguments: $1 is the JSON file path.
# Outputs: Compact JSON on STDOUT. Parser diagnostics on STDERR.
# Returns: 0 for one object, nonzero on missing or invalid input.
read_record() {
  jq -ces 'select(length == 1) | .[0] | objects' "$1"
}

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

# Capture a stable environment HEAD with a clean worktree and visible index entries.
# Globals: Reads ENVIRONMENT.
# Arguments: None.
# Outputs: Commit ID on STDOUT. Diagnostics on STDERR.
# Returns: 0 on success. Exits 1 on refusal.
clean_revision() {
  local revision flags status
  [[ "$(git_at "$ENVIRONMENT" rev-parse --show-toplevel)" == "$ENVIRONMENT" ]] ||
    refuse 'Select the environment checkout root.'
  revision=$(git_at "$ENVIRONMENT" rev-parse --verify 'HEAD^{commit}') || refuse 'The environment has no reviewed HEAD.'
  flags=$(git_at "$ENVIRONMENT" ls-files -v | LC_ALL=C awk '/^[a-zS] / {print $1}') || refuse 'Could not read the environment index.'
  status=$(git_at "$ENVIRONMENT" --no-optional-locks status --porcelain=v1 --untracked-files=all --ignore-submodules=none) ||
    refuse 'Could not check the environment checkout for modifications.'
  [[ -z "$flags$status" && "$(git_at "$ENVIRONMENT" rev-parse --verify 'HEAD^{commit}')" == "$revision" ]] ||
    refuse 'Use a clean, reviewed environment checkout at a stable HEAD.'
  printf '%s\n' "$revision"
}

# Enumerate private target paths, including OpenTofu backend sidecars.
# Globals: None.
# Arguments: $1 is the registration JSON.
# Outputs: One path per line on STDOUT. Diagnostics on STDERR.
# Returns: 0 on success. Exits 1 for invalid or overlapping paths.
record_paths() {
  # OpenTofu's local backend strips one leading dot from the state filename.
  jq -er '[.state, .lock, .kubeconfig, (.state + ".backup"),
    (.state | split("/") | .[-1] |= ("." + ltrimstr(".") + ".lock.info") | join("/"))]
    | select(length == (unique | length)) | .[]' <<< "$1" ||
    refuse 'The state, lock, kubeconfig, and backend sidecar paths must be distinct.'
}

# Validate a state, lock, or kubeconfig path before it is reserved.
# Globals: Reads REGISTRY. The checkout exclusion uses ENVIRONMENT and PROVIDER.
# Arguments: $1 is the absolute path. Its parent must already be private.
# Outputs: Canonical path on STDOUT. Diagnostics on STDERR.
# Returns: 0 on success. Exits 1 on refusal.
canonical_private_path() {
  local path=$1 parent leaf
  leaf=${path##*/}
  [[ "$path" == /* && -n "$leaf" && "$leaf" != . && "$leaf" != .. ]] ||
    refuse 'State, target lock and kubeconfig need dedicated absolute paths.'
  parent=$(realpath -e -- "${path%/*}") || refuse 'Create the private parent directory first.'
  private_dir "$parent"
  path="$parent/$leaf"
  [[ "$path" != *[[:cntrl:]]* ]] || refuse 'Use paths without control characters.'
  outside_checkouts "$path"
  case "$path" in
    "$REGISTRY"|"$REGISTRY"/*)
      refuse 'Keep state, lock and kubeconfig outside the registry.' ;;
  esac
  if [[ -e "$path" || -L "$path" ]]; then private_file "$path"; fi
  printf '%s\n' "$path"
}

# Read the Docker daemon ID from the supplied socket to bind later operations.
# Globals: None.
# Arguments: $1 is the Docker endpoint.
# Outputs: Daemon ID on STDOUT. Diagnostics on STDERR.
# Returns: 0 on success. Exits 1 if observation fails.
observe_daemon() {
  local daemon
  daemon=$(timeout --kill-after=5s 15s docker --host "$1" info --format '{{.ID}}') ||
    refuse 'Could not observe the selected Docker daemon.'
  [[ "$daemon" =~ ^[a-zA-Z0-9][a-zA-Z0-9:._-]*$ ]] || refuse 'Docker did not report a daemon ID.'
  printf '%s\n' "$daemon"
}

# Read a private registration and verify its schema, key, and canonical paths.
# Globals: Uses ENVIRONMENT, PROVIDER, and REGISTRY to validate private paths.
# Arguments: $1 is the file and $2 is the expected owner/target key.
# Outputs: Compact registration JSON on STDOUT. Diagnostics on STDERR.
# Returns: 0 on success. Exits nonzero on refusal or read error.
load_registration() {
  local file=$1 key=$2 row paths path
  private_file "$file"
  row=$(read_record "$file")
  jq -e --arg target "$key" '
    def text: strings | length > 0 and (test("[[:cntrl:]]") | not);
    (del(.kubeSystemUid, .qualification) | keys == ["clusterName", "context", "daemonId", "declaration", "dockerHost",
      "environment", "kubeconfig", "lock", "schemaVersion", "state", "target"])
    and (if has("kubeSystemUid") then (.kubeSystemUid | strings | test("^[a-zA-Z0-9][a-zA-Z0-9-]*$")) else true end)
    and (if has("qualification") then (.qualification |
      (.httpsPort | numbers | . == floor and . >= 1024 and . <= 65535)
      and (((del(.databaseCapability, .auditPolicySha256) | keys == ["consumer", "httpsPort"])
        and (if has("databaseCapability") then .databaseCapability == true else true end)
        and (if has("auditPolicySha256") then (.auditPolicySha256 | strings | test("^[a-f0-9]{64}$")) else true end)
        and .consumer == "perfeng-checkout"
        and (.httpsPort >= 11000 and .httpsPort <= 29999)) or (
        (del(.approvedTemplates) | keys == ["auditPolicySha256", "consumer", "httpsPort"])
        and (if has("approvedTemplates") then (.approvedTemplates | type == "array") else true end)
        and (.consumer | strings | test("^[a-z][a-z0-9-]{0,30}[a-z0-9]$"))
        and (.auditPolicySha256 | strings | test("^[a-f0-9]{64}$"))))) else true end)
    and .schemaVersion == 1 and .target == $target
    and (.clusterName | strings | test("^[a-z]([a-z0-9-]{0,47}[a-z0-9])?$"))
    and .context == ("kind-" + .clusterName)
    and (.daemonId | strings | test("^[a-zA-Z0-9][a-zA-Z0-9:._-]*$"))
    and (.declaration | text) and (.dockerHost | text) and (.environment | text and startswith("/"))
    and ([.state, .lock, .kubeconfig] | all(.[]; text and startswith("/")))
    ' <<< "$row" >/dev/null || refuse "Invalid target registration: $file"
  paths=$(record_paths "$row")
  while IFS= read -r path; do
    [[ "$(canonical_private_path "$path")" == "$path" ]] ||
      refuse "A registered path is redirected: $path"
  done <<< "$paths"
  printf '%s\n' "$row"
}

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

# Require a fresh create target, allowing the lock held by this invocation.
# Globals: Reads INPUT and LOCK. Node checks use CLUSTER and DOCKER_HOST.
# Arguments: None.
# Outputs: Diagnostics on STDERR.
# Returns: 0 when private paths and nodes are vacant. Exits 1 on refusal.
check_vacancy() {
  local path
  while IFS= read -r path; do
    [[ "$path" == "$LOCK" ]] || ! path_exists "$path" ||
      refuse 'A create plan requires vacant state, kubeconfig and backend sidecar paths.'
  done <<< "$(record_paths "$INPUT")"
  check_nodes_absent 'The reserved kind name is already in use.'
}

# Check Docker labels and exact names so a missing label cannot hide a conflict.
# Globals: Reads CLUSTER and DOCKER_HOST.
# Arguments: $1 is the diagnostic for an occupied name.
# Outputs: Diagnostics on STDERR.
# Returns: 0 when both searches are empty. Exits 1 on refusal.
check_nodes_absent() {
  local filter containers roles='control-plane|worker'
  if [[ "$PROFILE" == kind-perfeng-checkout ]]; then roles+='|worker2'; fi
  for filter in "label=io.x-k8s.kind.cluster=$CLUSTER" "name=^/$CLUSTER-($roles)$"; do
    containers=$(timeout --kill-after=5s 15s docker --host "$DOCKER_HOST" ps -a \
      --filter "$filter" --format '{{.Names}}') || refuse 'Could not verify Docker node absence.'
    [[ -z "$containers" ]] || refuse "$1"
  done
}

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

# Project a dedicated kubeconfig to its validated loopback endpoint and CA.
# Globals: Reads CONTEXT. The kubectl wrapper uses PATH and RUNTIME.
# Arguments: $1 is a kubeconfig path or /dev/stdin.
# Outputs: Identity JSON on STDOUT. Parser diagnostics on STDERR.
# Returns: 0 if the context and TLS identity are valid, nonzero otherwise.
config_identity() {
  run_kubectl 15s "$1" config view --minify --raw -o json 2>/dev/null |
    jq -ce --arg context "$CONTEXT" '
      select(.contexts | length == 1 and .[0].name == $context)
      | .contexts[0].context as $selected
      | select(.clusters | length == 1 and .[0].name == $selected.cluster)
      | select(.users | length == 1 and .[0].name == $selected.user
          and (.[0].user | keys == ["client-certificate-data", "client-key-data"]))
      | .clusters[0].cluster
      | select(.server | strings | test("^https://127\\.0\\.0\\.1:[0-9]+$"))
      | select(."certificate-authority-data" | strings | test("^[A-Za-z0-9+/]+={0,2}$"))
      | select((."insecure-skip-tls-verify" // false) == false and ."proxy-url" == null
               and ."tls-server-name" == null and ."certificate-authority" == null)
      | {server, ca: ."certificate-authority-data"}
    '
}

# Read attributes only for the expected single baseline instance.
# Globals: Reads STATE, CLUSTER, and PROVIDER_ADDRESS.
# Arguments: None.
# Outputs: Private attributes JSON, including kubeconfig, on STDOUT for internal capture.
# Returns: 0 on success. Exits 1 if the state identity differs.
state_attributes() {
  private_file "$STATE"
  jq -ce --arg cluster "$CLUSTER" --arg provider "provider[\"$PROVIDER_ADDRESS\"]" '
    select(.resources | type == "array" and length == 1) | .resources[0]
    | select(.mode == "managed" and .type == "kind_cluster" and .name == "baseline"
             and .module == null and .provider == $provider and (.instances | length == 1))
    | .instances[0] | select(.index_key == null and .deposed == null and .attributes.name == $cluster)
    | .attributes | select(.kubeconfig | strings | length > 0)
  ' "$STATE" || refuse 'The registered state must contain only the expected baseline kind cluster.'
}

# Match the dedicated kubeconfig's endpoint and CA to the state-bound identity.
# Globals: Uses CONTEXT, PATH, and RUNTIME through config_identity.
# Arguments: $1 is private state attributes JSON and $2 is the dedicated kubeconfig path.
# Outputs: Diagnostics on STDERR.
# Returns: 0 on match. Exits nonzero on refusal or invalid input.
check_config() {
  local attributes=$1 config=$2 state_config dedicated endpoint
  endpoint=$(jq -er '.endpoint | strings' <<< "$attributes")
  state_config=$(jq -er .kubeconfig <<< "$attributes" | config_identity /dev/stdin) &&
    dedicated=$(config_identity "$config") &&
    [[ "$state_config" == "$dedicated" && "$(jq -r .server <<< "$dedicated")" == "$endpoint" ]] ||
    refuse 'The dedicated kubeconfig context, endpoint or CA differs from the registered state.'
}

# Read the live kube-system namespace UID through the dedicated kubeconfig.
# Globals: Reads KUBECONFIG_PATH. The kubectl wrapper uses CONTEXT, PATH, and RUNTIME.
# Arguments: None.
# Outputs: UID on STDOUT. Diagnostics on STDERR.
# Returns: 0 on success. Exits 1 if the UID is unavailable or invalid.
live_uid() {
  local uid
  uid=$(run_kubectl 15s "$KUBECONFIG_PATH" --request-timeout=10s \
    get namespace kube-system -o 'jsonpath={.metadata.uid}') || refuse 'Could not read the live kube-system UID.'
  [[ "$uid" =~ ^[a-zA-Z0-9][a-zA-Z0-9-]*$ ]] || refuse 'The live kube-system UID is invalid.'
  printf '%s\n' "$uid"
}

# Compare live Kubernetes identity to the registered UID.
# Globals: Reads EXPECTED_UID and uses the live_uid connection inputs.
# Arguments: None.
# Outputs: Diagnostics on STDERR.
# Returns: 0 on match. Exits 1 on mismatch.
check_uid() {
  [[ "$(live_uid)" == "$EXPECTED_UID" ]] || refuse 'The live kube-system UID differs from the registration.'
}

# Require the registered UID, daemon, state, and kubeconfig to agree.
# Globals: Reads EXPECTED_UID and KUBECONFIG_PATH. Delegates daemon and state checks.
# Arguments: None.
# Outputs: Diagnostics on STDERR.
# Returns: 0 on match. Exits nonzero if any check fails.
check_managed_identity() {
  local attributes
  [[ -n "$EXPECTED_UID" ]] || refuse 'This operation requires a registered live kube-system UID.'
  check_daemon
  attributes=$(state_attributes)
  private_file "$KUBECONFIG_PATH"
  check_config "$attributes" "$KUBECONFIG_PATH"
  check_uid
}

# Read a private registration candidate and resolve its reserved paths.
# Globals: Reads REGISTRY and TARGET. Sets ENVIRONMENT, CANDIDATE, INPUT, STATE, LOCK, and
#   KUBECONFIG_PATH.
# Arguments: $1 is the environment checkout and $2 is the private candidate file.
# Outputs: Diagnostics on STDERR.
# Returns: 0 on success. Exits nonzero if candidate validation fails.
load_candidate() {
  ENVIRONMENT=$(realpath -e -- "$1")
  outside_checkouts "$REGISTRY"
  private_file "$2"
  CANDIDATE=$(canonical_private_path "$2")
  INPUT=$(read_record "$CANDIDATE")
  jq -e --arg target "$TARGET" '
    keys == ["declaration", "dockerHost", "kubeconfig", "lock", "state", "target"] and .target == $target
    and ([.declaration, .dockerHost, .state, .lock, .kubeconfig]
      | all(.[]; strings | length > 0 and (test("[[:cntrl:]]") | not)))
    ' <<< "$INPUT" >/dev/null || refuse 'Invalid registration candidate.'
  STATE=$(canonical_private_path "$(jq -r .state <<< "$INPUT")")
  LOCK=$(canonical_private_path "$(jq -r .lock <<< "$INPUT")")
  KUBECONFIG_PATH=$(canonical_private_path "$(jq -r .kubeconfig <<< "$INPUT")")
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
  if [[ ( "$OPERATION" == plan || "$OPERATION" == plan-destroy || "$OPERATION" == bootstrap || "$OPERATION" == collect-audit || "$OPERATION" == delegation ) &&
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
  if [[ ( "$OPERATION" == plan || "$OPERATION" == apply ) && -n "$EXPECTED_UID" ]]; then
    refuse 'The reserved cluster already has a registered UID. Use verify with its applied plan.'
  fi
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

# Resolve the reviewed disposable profile and bind its immutable capability inputs.
select_profile() {
  local policy_size
  PROFILE=$(jq -r .profile <<< "$DECLARATION")
  MODULE="clusters/local-kind/$PROFILE"
  QUALIFICATION=null APPROVED_TEMPLATES='[]' AUDIT_POLICY_PATH='' AUDIT_POLICY_SHA256='' DATABASE_CAPABILITY=false DELEGATION_CLOSURE=false
  if [[ "$PROFILE" == kind-recovery-qualification ]]; then
    HTTPS_PORT=$(jq -r .httpsPort <<< "$DECLARATION")
    CONSUMER=$(jq -r .consumer <<< "$DECLARATION")
    APPROVED_TEMPLATES=$(jq -c '.approvedTemplates // []' <<< "$DECLARATION")
    DELEGATION_CLOSURE=$(jq -r '.audit.delegationClosure // false' <<< "$DECLARATION")
    AUDIT_POLICY=$(jq -cS --arg consumer "$CONSUMER" '.audit | {
      apiVersion: "audit.k8s.io/v1",
      kind: "Policy",
      omitManagedFields: true,
      rules: ((if .delegationClosure then [{
        level: "RequestResponse", verbs: ["create", "patch"],
        namespaces: [$consumer + "-data"],
        resources: [{group: "batch", resources: ["jobs"]}]
      }] else [] end) + [
        {level: "Metadata", users: (.metadataUsers | sort)},
        {level: "RequestResponse", verbs: ["create"], namespaces: [.namespace],
         userGroups: ["system:serviceaccounts:" + .jobCreatorNamespace],
         resources: [{group: "batch", resources: ["jobs"]}]},
        {level: "None"}
      ])
    }' <<< "$DECLARATION")
    policy_size=$(printf '%s\n' "$AUDIT_POLICY" | wc -c)
    (( policy_size <= 65536 )) || refuse 'The reviewed qualification audit policy exceeds its byte bound.'
    AUDIT_POLICY_SHA256=$(digest <<< "$AUDIT_POLICY")
    AUDIT_POLICY_PATH="$PLAN_ROOT/audit-policy.$AUDIT_POLICY_SHA256.json"
    QUALIFICATION=$(jq -cnS --arg digest "$AUDIT_POLICY_SHA256" --arg consumer "$CONSUMER" \
      --argjson port "$HTTPS_PORT" --argjson templates "$APPROVED_TEMPLATES" '
      {auditPolicySha256: $digest, consumer: $consumer, httpsPort: $port}
      + (if $templates == [] then {} else {approvedTemplates: $templates} end)')
  elif [[ "$PROFILE" == kind-perfeng-checkout ]]; then
    HTTPS_PORT=$(jq -r .httpsPort <<< "$DECLARATION")
    CONSUMER=perfeng-checkout
    DATABASE_CAPABILITY=$(jq -r '.databaseCapability // false' <<< "$DECLARATION")
    if [[ $(jq -r '.metadataAudit // false' <<< "$DECLARATION") == true ]]; then
      AUDIT_POLICY=$(jq -cnS '{apiVersion:"audit.k8s.io/v1",kind:"Policy",rules:[
        {level:"Metadata",verbs:["create","patch","update","delete","deletecollection"],
         resources:[{group:"",resources:["secrets","configmaps"]}]},{level:"None"}]}')
      AUDIT_POLICY_SHA256=$(digest <<< "$AUDIT_POLICY")
      AUDIT_POLICY_PATH="$PLAN_ROOT/audit-policy.$AUDIT_POLICY_SHA256.json"
    fi
    QUALIFICATION=$(jq -cnS --arg audit "${AUDIT_POLICY_SHA256:-}" --arg consumer "$CONSUMER" --argjson port "$HTTPS_PORT" \
      --argjson database "$DATABASE_CAPABILITY" '
      {consumer: $consumer, httpsPort: $port}
      + (if $database then {databaseCapability: true} else {} end)
      + (if $audit != "" then {auditPolicySha256:$audit} else {} end)')
  fi
}

# Read the declaration and provider pin from their reviewed Git objects.
# Globals: Reads ENVIRONMENT, ENV_REVISION, DECLARATION_PATH, INTENT, EXPECTED_UID,
#   RELATIVE_JSON_PATH, PROVIDER, MODULE, PROFILE_FILES, and OPERATION. Sets DECLARATION,
#   CLUSTER, PIN_PATH, PIN, and PROVIDER_REVISION.
# Arguments: None.
# Outputs: Diagnostics on STDERR.
# Returns: 0 on success. Exits nonzero if the inputs are unavailable or incompatible.
read_reviewed_inputs() {
  local file
  DECLARATION=$(stage_blob "$ENVIRONMENT" "$ENV_REVISION" "$DECLARATION_PATH")
  jq -es '
    def synthetic_namespace: strings
      | test("^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
      and . != "default" and (startswith("kube-") | not);
    def user: strings | length > 0 and (test("[[:cntrl:]*]|^[[:space:]]+$") | not) and . != "system:anonymous";
    def consumer: strings | length >= 2 and length <= 32
      and test("^[a-z][a-z0-9]*(-[a-z0-9]+)*$") and . != "perfeng" and . != "perfeng-local";
    length == 1 and (.[0] | .consumer as $consumerName |
      (if .profile == "kind-baseline" then
        keys == ["clusterName", "disposable", "profile", "providerPin"] and (.disposable | type == "boolean")
      elif .profile == "kind-perfeng-checkout" then
        (del(.databaseCapability, .metadataAudit) | keys == ["clusterName", "disposable", "httpsPort", "profile", "providerPin"])
        and (if has("databaseCapability") then (.databaseCapability | type == "boolean") else true end)
        and (if has("metadataAudit") then (.metadataAudit | type == "boolean") else true end)
        and (if .metadataAudit then (.clusterName | endswith("-disposable")) else true end)
        and .disposable == true and .clusterName != "perfeng-local"
        and (if .databaseCapability == true then .clusterName != "perfeng-checkout-439" else true end)
        and (.httpsPort | numbers | . == floor and . >= 11000 and . <= 29999)
      elif .profile == "kind-recovery-qualification" then
        (del(.approvedTemplates) | keys == ["audit", "clusterName", "consumer", "disposable", "httpsPort", "profile", "providerPin"])
        and .disposable == true
        and (.consumer | consumer)
        and (.httpsPort | numbers | . == floor and . >= 1024 and . <= 65535)
        and (if has("approvedTemplates") then (.approvedTemplates | arrays | length >= 1 and length <= 15
          and length == (unique | length) and all(.[]; strings
            | test("^[a-z][a-z0-9-]{0,61}[a-z0-9]$") and . != "provider-qualification-v1")) else true end)
        and (.audit as $audit | $audit
          | (del(.delegationClosure) | keys == ["jobCreatorNamespace", "metadataUsers", "namespace"])
          and (if has("delegationClosure") then (.delegationClosure | type == "boolean") else true end)
          and (if .delegationClosure then
            ([$audit.namespace, $audit.jobCreatorNamespace] -
             (["apps", "data", "demo-support", "demo-operations"] | map($consumerName + "-" + .)))
            == [$audit.namespace, $audit.jobCreatorNamespace]
          else true end)
          and (.namespace | synthetic_namespace) and (.jobCreatorNamespace | synthetic_namespace)
          and (.metadataUsers | arrays | length > 0 and length == (unique | length)
            and all(.[]; user)
            and index("system:serviceaccount:\($audit.namespace):neutral-reader") != null
            and index("system:serviceaccount:\($audit.jobCreatorNamespace):neutral-creator") == null))
      else false end)
      and (.clusterName | strings | test("^[a-z]([a-z0-9-]{0,47}[a-z0-9])?$"))
      and (.providerPin | type == "string" and (test("[[:cntrl:]]") | not)))
    ' <<< "$DECLARATION" >/dev/null || refuse 'Invalid declaration or unsupported kind-baseline inputs.'
  select_profile
  CLUSTER=$(jq -r .clusterName <<< "$DECLARATION")
  if [[ "$INTENT" == destroy ]]; then
    jq -e '.disposable == true' <<< "$DECLARATION" >/dev/null || refuse 'Only a reviewed disposable target can be destroyed.'
    [[ -n "$EXPECTED_UID" ]] || refuse 'Destroy requires a registered live kube-system UID.'
  fi
  PIN_PATH=$(jq -r .providerPin <<< "$DECLARATION")
  [[ "$PIN_PATH" =~ $RELATIVE_JSON_PATH ]] || refuse 'Select a repository-relative JSON provider pin.'
  PIN=$(stage_blob "$ENVIRONMENT" "$ENV_REVISION" "$PIN_PATH")
  PROVIDER_REVISION=$(jq -esr '
    select(length == 1) | .[0] |
    select(.schemaVersion == 1 and .source.repository == "https://github.com/stanimirivanov/k8s-infrastructure.git") |
    .source.revision | strings | select(test("^([a-f0-9]{40}|[a-f0-9]{64})$"))
    ' <<< "$PIN") || refuse 'The provider pin must select an exact k8s-infrastructure commit.'
  [[ "$(git_at "$PROVIDER" rev-parse --verify "$PROVIDER_REVISION^{commit}")" == "$PROVIDER_REVISION" ]] ||
    refuse 'The exact pinned provider commit is unavailable in this checkout.'
  # Refuse pins whose deployed root would differ from the staged root.
  git_at "$PROVIDER" ls-tree -z --name-only "$PROVIDER_REVISION:$MODULE" |
    while IFS= read -r -d '' file; do
      case "$file" in
        main.tf) ;;
        *.tf|*.tf.json|*.tofu|*.tofu.json|terraform.tfvars|terraform.tfvars.json|*.auto.tfvars|*.auto.tfvars.json)
          refuse 'Unsupported configuration in the pinned baseline root. Review the profile before using this pin.' ;;
      esac
    done
  for file in "${PROFILE_FILES[@]}"; do
    stage_blob "$PROVIDER" "$PROVIDER_REVISION" "$MODULE/$file" >/dev/null
  done
  if [[ "$DATABASE_CAPABILITY" == true ]]; then
    [[ "$TARGET" != perfeng/checkout-439 ]] || refuse 'Use a separate disposable target for the database capability.'
    stage_blob "$PROVIDER" "$PROVIDER_REVISION" "$MODULE/database.json" >/dev/null
    stage_blob "$PROVIDER" "$PROVIDER_REVISION" "$DATABASE_RELEASE_PATH" >/dev/null
  fi
  if [[ "$OPERATION" == register || "$OPERATION" == plan || "$OPERATION" == plan-destroy || "$OPERATION" == bootstrap || "$OPERATION" == collect-audit || "$OPERATION" == delegation ]]; then
    [[ "$(clean_revision)" == "$ENV_REVISION" ]] || refuse 'The environment changed while staging its inputs.'
  fi
}

# Publish a reservation under the registry lock after checking cross-target collisions.
# Globals: Reads ENVIRONMENT, CLUSTER, DAEMON, STATE, LOCK, KUBECONFIG_PATH, INPUT, REGISTRY,
#   OWNER, REGISTRATION, and DESTROY_PENDING. Sets temporary for EXIT cleanup and enables
#   nullglob.
# Arguments: None.
# Outputs: Registration path on STDOUT. Diagnostics on STDERR.
# Returns: Exits 0 after publishing or confirming the reservation, nonzero on failure.
register_target() {
  local proposed proposed_paths path owner_dir file key row paths
  proposed=$(jq -cS --arg environment "$ENVIRONMENT" --arg cluster "$CLUSTER" --arg daemon "$DAEMON" --arg state "$STATE" \
    --arg lock "$LOCK" --arg kubeconfig "$KUBECONFIG_PATH" --argjson qualification "$QUALIFICATION" '
    . + {schemaVersion: 1, clusterName: $cluster, context: ("kind-" + $cluster),
      daemonId: $daemon, environment: $environment, state: $state, lock: $lock, kubeconfig: $kubeconfig}
    + (if $qualification == null then {} else {qualification: $qualification} end)
    ' <<< "$INPUT")
  proposed_paths=$(record_paths "$proposed")
  while IFS= read -r path; do canonical_private_path "$path" >/dev/null; done <<< "$proposed_paths"

  # Serialize the collision scan and publication across every owner in this registry.
  lock_registry
  check_no_pending_destroy

  shopt -s nullglob
  for owner_dir in "$REGISTRY"/*/; do
    owner_dir=${owner_dir%/}
    private_dir "$owner_dir"
    for file in "$owner_dir"/*.json; do
      key=${file#"$REGISTRY/"}
      row=$(load_registration "$file" "${key%.json}")
      if [[ "$file" == "$REGISTRATION" ]]; then
        [[ "$(jq -cS 'del(.kubeSystemUid)' <<< "$row")" == "$proposed" ]] || refuse 'The target key already has a different registration.'
        continue
      fi
      jq -e --arg daemon "$DAEMON" --arg cluster "$CLUSTER" \
        '.daemonId != $daemon or .clusterName != $cluster' <<< "$row" >/dev/null ||
        refuse 'This Docker daemon and cluster name are already reserved.'
      jq -e --arg daemon "$DAEMON" --argjson qualification "$QUALIFICATION" '
        .daemonId != $daemon or $qualification == null or .qualification.httpsPort != $qualification.httpsPort
      ' <<< "$row" >/dev/null || refuse 'This Docker daemon and qualification HTTPS port are already reserved.'
      paths=$(record_paths "$row")
      if grep -Fxq -f <(printf '%s\n' "$paths") <<< "$proposed_paths"; then
        refuse 'Another target already reserves a canonical path.'
      fi
    done
  done
  if [[ -e "$REGISTRATION" ]]; then printf '%s\n' "$REGISTRATION"; exit 0; fi
  mkdir -p -- "$REGISTRY/$OWNER"
  private_dir "$REGISTRY/$OWNER"
  # The EXIT trap can run after this function unwinds, so the path stays in script scope.
  temporary=$(mktemp "$REGISTRY/$OWNER/.reservation.XXXXXX")
  trap 'rm -f -- "$temporary"' EXIT
  printf '%s\n' "$proposed" > "$temporary"
  mv -T -- "$temporary" "$REGISTRATION"
  printf '%s\n' "$REGISTRATION"
  exit 0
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
