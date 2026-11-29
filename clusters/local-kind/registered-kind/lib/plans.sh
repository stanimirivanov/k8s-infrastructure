# Stage bound plan snapshots, validate exact approvals, and manage private attempt evidence.

digest() { sha256sum | cut -d ' ' -f 1; }

prepare_plan_root() {
  local directory
  for directory in "$REGISTRY/.plans" "$REGISTRY/.plans/$OWNER" "$PLAN_ROOT"; do
    mkdir -p -- "$directory"
    private_dir "$directory"
  done
}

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

check_plan_shape() {
  run_tofu 60s show -json "$PLAN" |
    jq -ce --arg cluster "$CLUSTER" --arg binding "$BINDING_SHA256" --arg provider "$PROVIDER_ADDRESS" '
      select(.variables.cluster_name.value == $cluster and .variables.plan_binding_sha256.value == $binding)
      | select(.configuration.provider_config ==
          {kind: {name: "kind", full_name: $provider, version_constraint: "0.0.4"}})
      | select(any(.configuration.root_module.resources[]?;
          .address == "kind_cluster.baseline" and .provider_config_key == "kind"))
      | select((.resource_drift // []) == [] and (.deferred_changes // []) == [])
      | .resource_changes | select(type == "array" and length == 1) | .[0]
      | select(.address == "kind_cluster.baseline" and .mode == "managed" and .provider_name == $provider
        and .previous_address == null and .deposed == null and .change.importing == null
        and .change.after.name == $cluster
        and .change.after.networking.api_server_address == "127.0.0.1"
        and .change.actions == ["create"])
      | .change.after.node
      | select(map(.role) == ["control-plane", "worker"])
      | map({name: ($cluster + "-" + .role), role: .role,
             labels: ((.labels // {}) + (if .role == "control-plane"
               then {"node-role.kubernetes.io/control-plane": ""} else {} end))})
  '
}

check_backend() {
  # OpenTofu 1.13.10 graph checks the embedded plan backend and state freshness read-only.
  local checked_plan=${1:-$PLAN} trace backend
  backend=$(printf 'backend/local: state manager for workspace "default" will:\n - read initial snapshot from %s\n - write new snapshots to %s\n - create any backup at %s.backup' \
    "$STATE" "$STATE" "$STATE")
  trace=$(TRACE_PLAN_BACKEND=yes run_tofu 60s graph -no-color -plan="$checked_plan" 2>&1 >/dev/null) ||
    refuse 'OpenTofu could not validate the saved backend and state. Check for a stale plan.'
  jq -eRn --arg backend "$backend" '
    [inputs | fromjson? | select(."@level" == "trace") | ."@message"] as $messages
    | ($messages | index("Meta.BackendForLocalPlan: instantiated backend of type *local.Local")) != null
      and ($messages | index($backend)) != null
  ' <<< "$trace" >/dev/null || refuse 'The saved plan backend differs from the registered local state.'
}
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
  jq -e --arg cluster "$CLUSTER" --arg binding "$BINDING_SHA256" '
    . == {cluster_name: $cluster, plan_binding_sha256: $binding}
  ' "$PLAN_DIR/target.auto.tfvars.json" >/dev/null || refuse 'The staged inputs differ from the saved binding.'
  local mirror
  mirror=$(jq -er --arg provider "$PROVIDER_ADDRESS" '
    .provider_installation[0].filesystem_mirror[0].path as $path
    | select(. == {provider_installation: [{filesystem_mirror: [{path: $path, include: [$provider]}]}]})
    | $path | strings
  ' "$TOFU_CONFIG") || refuse 'The saved CLI configuration must install only the locked kind provider from its mirror.'
  [[ -d "$mirror" && "$(realpath -e -- "$mirror")" == "$mirror" && "$mirror" != *[[:cntrl:]]* ]] ||
    refuse 'The saved provider mirror is redirected or unavailable.'
}

check_digest() {
  local plan=$1 approved_digest=$2 checksums="${1%/*}/SHA256SUMS"
  # The approval covers the exact saved plan bytes and the attempt's recorded checksum.
  private_file "$plan"
  private_file "$checksums"
  [[ "$approved_digest" =~ ^[a-f0-9]{64}$ && "$(digest < "$plan")" == "$approved_digest" &&
     "$(cat -- "$checksums")" == "$approved_digest  saved.tfplan" ]] ||
    refuse 'The saved plan SHA-256 does not match the exact approved file.'
}

read_plan_archive() {
  timeout --kill-after=5s 15s env -i PATH="$PATH" unzip "$@"
}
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
write_record() {
  local file=$1 contents=$2 temporary
  [[ -n "$contents" ]] || refuse 'Could not prepare the private operation record.'
  temporary=$(mktemp "${file%/*}/.record.XXXXXX")
  printf '%s\n' "$contents" > "$temporary"
  mv -T -- "$temporary" "$file"
  sync -f -- "$file"
}
operation_record() {
  jq -nS --arg target "$TARGET" --arg plan "$PLAN" --arg digest "$PLAN_SHA256" \
    --arg binding "$BINDING_SHA256" --arg daemon "$DAEMON" --arg state "$STATE" '
    {schemaVersion: 1, target: $target, plan: $plan, planSha256: $digest,
      bindingSha256: $binding, daemonId: $daemon, state: $state}'
}
evidence() {
  private_file "$1"
  read_record "$1"
}
may_write_log() {
  if path_exists "$1"; then private_file "$1"; fi
}

check_approval() {
  local approver=$1 approval_utc=$2
  [[ "$approver" =~ [^[:space:]] && "$approver" != *[[:cntrl:]]* ]] ||
    refuse 'Use a single-line approver name from the approval record.'
  [[ "$approval_utc" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$ &&
     "$(date -u -d "$approval_utc" +%Y-%m-%dT%H:%M:%SZ)" == "$approval_utc" ]] ||
    refuse 'Use the UTC approval time in YYYY-MM-DDTHH:MM:SSZ form.'
}

approved_operation() {
  operation_record | jq -cS --arg approver "$APPROVER" --arg time "$APPROVAL_UTC" \
    '. + {approver: $approver, approvalUtc: $time}'
}

clean_runtime() {
  local status=$?
  if [[ -n "${RUNTIME:-}" ]]; then rm -rf -- "$RUNTIME"; fi
  if [[ -n "${EXPORTED_CONFIG:-}" ]]; then rm -f -- "$EXPORTED_CONFIG"; fi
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
    and .schemaVersion == 1 and .target == $target and .profile == "kind-baseline"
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

prepare_saved_operation() {
  local staged_registration current_registration
  [[ "$(jq -r .providerRevision <<< "$BINDING")" == "$PROVIDER_REVISION" ]] ||
    refuse 'The saved provider revision differs from the reviewed environment pin.'
  check_snapshot
  staged_registration=$(load_registration "$PLAN_DIR/registration.json" "$TARGET")
  current_registration=$(jq -cS --arg intent "$INTENT" 'if $intent == "create" then del(.kubeSystemUid) else . end' <<< "$INPUT")
  [[ "$current_registration" == "$(jq -cS . <<< "$staged_registration")" ]] ||
    refuse 'The current registration differs from the saved target binding or UID.'
  RUNTIME=$(mktemp -d "$PLAN_DIR/.runtime.XXXXXX")
  arm_runtime_cleanup
}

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
    --arg intent "$INTENT" --arg state_sha "$STATE_SHA256" \
    --arg registration "$(digest < "$PLAN_DIR/registration.json")" \
    --arg declaration "$(digest < "$PLAN_DIR/declaration.json")" \
    --arg pin "$(digest < "$PLAN_DIR/provider-pin.json")" \
    '{schemaVersion: 1, target: $target, profile: "kind-baseline", intent: $intent,
      environmentRevision: $environment, providerRevision: $provider, registrationSha256: $registration,
      declarationSha256: $declaration, providerPinSha256: $pin}
    + (if $intent == "destroy" then {priorStateSha256: $state_sha} else {} end)' > "$PLAN_DIR/binding.json"
  BINDING_SHA256=$(digest < "$PLAN_DIR/binding.json")
  jq -n --arg name "$CLUSTER" --arg digest "$BINDING_SHA256" \
    '{cluster_name: $name, plan_binding_sha256: $digest}' > "$PLAN_DIR/target.auto.tfvars.json"

  PLAN="$PLAN_DIR/saved.tfplan"
  if [[ "$INTENT" == destroy ]]; then
    save_destroy_plan
  else
    run_tofu 120s init -no-color -input=false -get=false -lockfile=readonly -backend-config="path=$STATE" > "$PLAN_DIR/init.log" 2>&1
    run_tofu 180s plan -no-color -input=false -refresh=false -lock-timeout=30s -out="$PLAN" > "$PLAN_DIR/plan.log" 2>&1
    check_plan_shape >/dev/null 2>"$PLAN_DIR/show.log" || refuse 'The saved plan differs from the selected profile. See show.log.'
    run_tofu 60s show -no-color "$PLAN" > "$PLAN_DIR/plan.txt" 2>>"$PLAN_DIR/show.log"
  fi
  PLAN_SHA256=$(digest < "$PLAN")
  printf '%s  saved.tfplan\n' "$PLAN_SHA256" > "$PLAN_DIR/SHA256SUMS"
  printf '# Plan review\n\n- Target %s\n- Profile kind-baseline\n- Intent %s\n- Environment revision %s\n- Provider revision %s\n- Binding SHA-256 %s\n- Plan %s\n- SHA-256 %s\n' \
    "$TARGET" "$INTENT" "$ENV_REVISION" "$PROVIDER_REVISION" "$BINDING_SHA256" "$PLAN" "$PLAN_SHA256" > "$PLAN_DIR/.review"
  mv -T -- "$PLAN_DIR/.review" "$PLAN_DIR/REVIEW.md"
  printf '%s\n' "$PLAN_DIR/REVIEW.md"
}
