#!/usr/bin/env bash
#
# Purpose: Source from run.sh to reconcile the pinned Argo CD overlay and
# retain rollout and ownership evidence for the registered cluster.
# Dependencies: Bash, kubectl, jq, Git, awk, GNU coreutils.
# Author: k8s-infrastructure contributors
# Version: Git revision of this checkout

# Read the reviewed, rendered manifest while preserving its exact trailing bytes.
# Globals: Reads MANIFEST, PLAN_DIR, and MANIFEST_SHA.
# Arguments: None.
# Outputs: Manifest bytes on STDOUT for internal capture. Diagnostics on STDERR.
# Returns: 0 on match. Exits 1 if the manifest cannot be read or the checksum differs.
checked_manifest() {
  local bytes
  private_file "$MANIFEST"
  private_file "$PLAN_DIR/SHA256SUMS"
  bytes=$(cat -- "$MANIFEST" && printf '.') || refuse 'Could not read the rendered Argo CD manifest.'
  bytes=${bytes%.}
  [[ "$(cat -- "$PLAN_DIR/SHA256SUMS")" == "$MANIFEST_SHA  argocd.yaml" &&
     "$(printf '%s' "$bytes" | digest)" == "$MANIFEST_SHA" ]] ||
    refuse 'The rendered Argo CD manifest differs from its recorded SHA-256.'
  # Preserve the hashed bytes, even if the file changes while kubectl reads its input.
  printf '%s' "$bytes"
}

# Reconcile only owned Argo CD resources and record converged rollout evidence.
# Globals: Reads PLAN_DIR, PROVIDER, PROVIDER_REVISION, PROFILE, PATH, RUNTIME, KUBECONFIG_PATH,
#   TARGET, ENV_REVISION, DAEMON, and EXPECTED_UID. Sets MANIFEST and MANIFEST_SHA.
# Arguments: None. The caller holds the target lock.
# Outputs: Private bootstrapped.json path on STDOUT. Diagnostics on STDERR and tool output in
#   logs.
# Returns: 0 after rollout, empty diff, and final identity checks. Exits nonzero on failure.
bootstrap_argocd() {
  local file ownership owner_path manifest_bytes
  check_managed_identity
  mkdir -m 700 -- "$PLAN_DIR/overlay"
  for file in kustomization.yaml namespace.yaml redis-pull-policy.yaml; do
    stage_blob "$PROVIDER" "$PROVIDER_REVISION" "clusters/local-kind/kind-baseline/addons/argocd/$file" > "$PLAN_DIR/overlay/$file"
  done
  MANIFEST="$PLAN_DIR/argocd.yaml"
  timeout --kill-after=5s 120s env -i PATH="$PATH" HOME="$RUNTIME" \
    kubectl kustomize "$PLAN_DIR/overlay" > "$MANIFEST" 2> "$PLAN_DIR/render.log"
  [[ -s "$MANIFEST" ]] || refuse 'The Argo CD render is empty.'
  MANIFEST_SHA=$(digest < "$MANIFEST")
  printf '%s  argocd.yaml\n' "$MANIFEST_SHA" > "$PLAN_DIR/SHA256SUMS"

  owner_path='{.metadata.name}{" "}{.metadata.labels.app\.kubernetes\.io/name}{" "}{.metadata.labels.app\.kubernetes\.io/managed-by}{" "}{.metadata.labels.app\.kubernetes\.io/part-of}'
  ownership=$(run_kubectl 15s "$KUBECONFIG_PATH" --request-timeout=10s \
    get namespace argocd --ignore-not-found -o "jsonpath=$owner_path" 2> "$PLAN_DIR/ownership.log")
  [[ -z "$ownership" || "$ownership" == 'argocd argocd k8s-infrastructure kubernetes-substrate' ]] ||
    refuse 'The argocd namespace lacks the infrastructure ownership labels.'
  manifest_bytes=$(checked_manifest && printf '.')
  # Project only the ownership label, including for Secret and cluster-scoped objects.
  ownership=$(printf '%s' "${manifest_bytes%.}" | run_kubectl 90s "$KUBECONFIG_PATH" --request-timeout=10s \
    get -f - --ignore-not-found --no-headers -o 'custom-columns=OWNER:.metadata.labels.infra\.k8s-infrastructure\.io/owner' \
    2>/dev/null && printf '.') || refuse 'Could not verify existing Argo CD object ownership.'
  printf '%s' "${ownership%.}" | awk '$0 != "registered-kind-argocd" { exit 1 }' ||
    refuse 'An existing Argo CD object lacks the registered baseline ownership label.'
  check_managed_identity
  printf '%s' "${manifest_bytes%.}" | run_kubectl 120s "$KUBECONFIG_PATH" --request-timeout=30s \
    apply --server-side --field-manager=k8s-infrastructure -f - > "$PLAN_DIR/apply.log" 2>&1

  run_kubectl 250s "$KUBECONFIG_PATH" --request-timeout=240s -n argocd rollout status --timeout=240s \
    deployment/argocd-applicationset-controller deployment/argocd-dex-server \
    deployment/argocd-notifications-controller deployment/argocd-redis \
    deployment/argocd-repo-server deployment/argocd-server statefulset/argocd-application-controller \
    > "$PLAN_DIR/rollout.log" 2>&1 || refuse 'An expected Argo CD rollout failed. See rollout.log.'

  manifest_bytes=$(checked_manifest && printf '.')
  printf '%s' "${manifest_bytes%.}" | run_kubectl 120s "$KUBECONFIG_PATH" --request-timeout=30s \
    diff --server-side --field-manager=k8s-infrastructure -f - > "$PLAN_DIR/diff.log" 2> "$PLAN_DIR/diff.stderr.log" ||
    refuse 'The Argo CD server-side diff found changes or failed. See diff.log and diff.stderr.log.'
  [[ ! -s "$PLAN_DIR/diff.log" ]] || refuse 'The Argo CD server-side diff is not empty.'
  checked_manifest >/dev/null
  check_managed_identity
  write_record "$PLAN_DIR/bootstrapped.json" "$(jq -nS --arg target "$TARGET" \
    --arg environment "$ENV_REVISION" --arg provider "$PROVIDER_REVISION" --arg daemon "$DAEMON" \
    --arg uid "$EXPECTED_UID" --arg manifest "$MANIFEST_SHA" --arg profile "$PROFILE" \
    '{schemaVersion: 1, target: $target, profile: $profile, environmentRevision: $environment,
      providerRevision: $provider, daemonId: $daemon, kubeSystemUid: $uid, manifestSha256: $manifest,
      controllerRollouts: 7, emptyServerSideDiff: true}')"
  printf '%s\n' "$PLAN_DIR/bootstrapped.json"
}

# Allocate a private attempt and runtime before reconciling Argo CD.
# Globals: Reads PLAN_ROOT. Sets PLAN_DIR and RUNTIME. Installs runtime cleanup traps.
# Arguments: None. The caller holds the target lock.
# Outputs: Bootstrap receipt path on STDOUT. Diagnostics on STDERR.
# Returns: 0 on success. Exits nonzero for a pending apply, setup failure, or refusal.
bootstrap_target() {
  check_no_pending_apply
  if [[ "$DATABASE_CAPABILITY" == true ]]; then require_database_apply; fi
  prepare_plan_root
  PLAN_DIR=$(mktemp -d "$PLAN_ROOT/bootstrap.XXXXXX")
  RUNTIME=$(mktemp -d "$PLAN_DIR/.runtime.XXXXXX")
  arm_runtime_cleanup
  if requires_cni_bootstrap; then run_registered_qualification; fi
  bootstrap_argocd
}
