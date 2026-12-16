"""Exercise the optional local kind recipes with disposable fixtures."""

import hashlib
import io
import json
import multiprocessing
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from jsonschema import Draft202012Validator
from markdown_it import MarkdownIt

REPO = Path(__file__).resolve().parents[1]
JUST = os.environ.get("KIND_TEST_JUST")
MODULE = Path("clusters/local-kind/iac-pilot")
RUNBOOK = Path("docs/local-kind-opentofu.md")
LEGACY_REVISION = "86ddee734de4903136459f7c6369d3610c1f7242"
BASELINE = Path("clusters/local-kind/kind-baseline")
QUALIFICATION = Path("clusters/local-kind/kind-recovery-qualification")
PERFENG_CHECKOUT = Path("clusters/local-kind/kind-perfeng-checkout")
REGISTERED_LIFECYCLE = Path("clusters/local-kind/registered-kind")
REGISTERED_LAUNCHER = REGISTERED_LIFECYCLE / "run.sh"
DELEGATION_CLI = Path("scripts/providers/local_kind/minimal_demo/delegation/cli.py")
DELEGATION_REFRESH = DELEGATION_CLI.with_name("refresh.py")
QUALIFIED_PROVIDER_REVISION = "4366ea8bafea40fb61ef585da5da012c54ef407e"
PRE_EXTRACTION_REVISION = "192d18d457fb898fdd47a5ac5463f90aadb89d4b"
REGISTERED_TOOLS = (
    "awk",
    "base64",
    "bash",
    "cat",
    "cmp",
    "cp",
    "cut",
    "date",
    "dirname",
    "env",
    "flock",
    "git",
    "grep",
    "jq",
    "mkdir",
    "mktemp",
    "mv",
    "od",
    "python3",
    "realpath",
    "rm",
    "sed",
    "sha256sum",
    "sort",
    "stat",
    "sync",
    "tar",
    "tee",
    "timeout",
    "touch",
    "tr",
    "true",
    "unzip",
    "wc",
)
PROFILE_FILES = (
    "main.tf",
    ".terraform.lock.hcl",
    "profiles/pilot-74/target.auto.tfvars",
    "profiles/retained-434/target.auto.tfvars",
    "profiles/retained-434/retained-lifecycle.tf",
)

DOCKER = """#!/bin/bash
set -eu
[[ $1 == --host && $2 == unix:///var/run/docker.sock ]]
case "$3 $4" in
  'info --format') printf '%s\\n' "$FIXTURE_DAEMON" ;;
  'ps -a')
    case "$6" in
      "label=io.x-k8s.kind.cluster=$FIXTURE_CLUSTER") printf '%s' "$FIXTURE_LABEL" ;;
      "name=^/$FIXTURE_CLUSTER-") printf '%s' "$FIXTURE_NAME" ;;
      *) exit 99 ;;
    esac ;;
  *) exit 99 ;;
esac
"""

TOFU = """#!/bin/bash
set -eu
[[ ! -v TF_LOG && ! -v TF_LOG_PATH && ! -v TF_LOG_CORE && ! -v TF_LOG_PROVIDER ]]
plan_dir=${1#-chdir=}
shift
case "$1" in
  init)
    [[ $* == *'-lockfile=readonly'* && $* == *"-backend-config=path=$FIXTURE_STATE/cluster.tfstate"* ]]
    [[ $TF_CLI_CONFIG_FILE == "$FIXTURE_STATE/opentofu.tfrc" ]]
    ;;
  state)
    [[ $2 == list ]]
    if [[ $# == 2 && ${TF_CLI_ARGS_state_list:-} == -state=* ]]; then
      exit 0
    fi
    [[ $3 == "-state=$FIXTURE_STATE/cluster.tfstate" && ! -v TF_CLI_ARGS_state_list ]]
    if [[ -s "$FIXTURE_STATE/cluster.tfstate" ]]; then
      printf 'kind_cluster.pilot\\n'
    else
      printf '%s\\n' "$FIXTURE_RESOURCES"
    fi
    ;;
  console)
    read -r expression
    [[ "$expression" == *"var.cluster_name == \\"$FIXTURE_CLUSTER\\"" ]]
    printf '%s\\n' "$FIXTURE_NAME_MATCH"
    ;;
  apply)
    [[ ! -v TF_CLI_ARGS_apply && $KUBECONFIG == "$plan_dir/provider.kubeconfig" ]]
    [[ $2 == -no-color && $3 == -input=false && $4 == -lock-timeout=30s ]]
    [[ $5 == "-state=$FIXTURE_STATE/cluster.tfstate" && $6 == "-state-out=$FIXTURE_STATE/cluster.tfstate" ]]
    [[ $7 == "-backup=$FIXTURE_STATE/cluster.tfstate.backup" && $8 == "$plan_dir/saved.tfplan" && $# == 8 ]]
    if flock -n "$FIXTURE_STATE/operation.lock" true; then exit 99; fi
    printf 'apply\\n' >> "$FIXTURE_APPLY_ATTEMPTS"
    if [[ $FIXTURE_APPLY_ERROR == stale ]]; then
      printf 'Error: Saved plan is stale\\n' >&2
      exit 1
    fi
    config=$(jq -cn --arg server "$FIXTURE_STATE_CONFIG_SERVER" --arg ca "$FIXTURE_STATE_CONFIG_CA" \
      '{clusters: [{cluster: {server: $server, "certificate-authority-data": $ca}}]}')
    jq -cn --arg name "$FIXTURE_CLUSTER" --arg endpoint "$FIXTURE_STATE_ENDPOINT" --arg config "$config" \
      '{resources: [{mode: "managed", type: "kind_cluster", name: "pilot",
        provider: "provider[\\"registry.terraform.io/elioseverojunior/kind\\"]",
        instances: [{attributes: {name: $name, endpoint: $endpoint, kubeconfig: $config}}]}]}' \
      > "$FIXTURE_STATE/cluster.tfstate"
    printf 'fixture apply complete\\n'
    ;;
  plan)
    [[ $KUBECONFIG == "$plan_dir/provider.kubeconfig" && $* == *'-lock-timeout=30s'* ]]
    if flock -n "$FIXTURE_STATE/operation.lock" true; then exit 99; fi
    if [[ $* == *'-detailed-exitcode'* ]]; then
      [[ $* == *"-state=$FIXTURE_STATE/cluster.tfstate"* ]]
      printf 'fixture repeat plan\\n'
      exit "$FIXTURE_REPEAT_EXIT"
    fi
    touch "$FIXTURE_PLAN_ATTEMPTED"
    printf 'fixture saved plan\\n' > "$plan_dir/saved.tfplan"
    if [[ $FIXTURE_PLAN_ERROR == yes ]]; then
      printf 'fixture plan failure\\n' >&2
      exit 1
    fi
    if [[ $FIXTURE_PLAN_ERROR == timeout ]]; then
      [[ -e $FIXTURE_TOFU_DEADLINES ]] || exit 99
      printf 'fixture plan waiting\\n' >&2
      trap '' TERM
      exec sleep 10
    fi
    ;;
  show)
    [[ $3 == "$plan_dir/saved.tfplan" ]]
    if [[ $2 == -json ]]; then
      if [[ -e "$FIXTURE_STATE/kubeconfig" ]]; then actions='["no-op"]'; else actions='["create"]'; fi
      changes=$(printf '[{"address":"kind_cluster.pilot","mode":"managed","provider_name":"registry.terraform.io/elioseverojunior/kind","change":{"actions":%s,"after":{"name":"%s"}}}]' \
        "$actions" "$FIXTURE_PLAN_CLUSTER")
      printf '{"variables":{"cluster_name":{"value":"%s"}},"resource_changes":%s}\\n' \
        "$FIXTURE_PLAN_CLUSTER" "${FIXTURE_PLAN_RESOURCE_CHANGES:-$changes}"
    else
      printf 'fixture readable plan\\n'
    fi
    ;;
  *) exit 99 ;;
esac
"""

TIMEOUT = """#!/bin/bash
set -eu
if [[ $1 == --verbose && $2 == --kill-after=5s && $4 == tofu ]]; then
  printf '%s %s\\n' "$3" "$6" >> "$FIXTURE_TOFU_DEADLINES"
  if [[ $6 == plan && $FIXTURE_PLAN_ERROR == timeout ]]; then
    shift 3
    exec "$FIXTURE_REAL_TIMEOUT" --verbose --kill-after=0.2s 0.2s "$@"
  fi
fi
exec "$FIXTURE_REAL_TIMEOUT" "$@"
"""

KUBECTL = """#!/bin/bash
set -eu
[[ $1 == --kubeconfig ]]
config=$2
case "$2" in
  "$FIXTURE_STATE/kubeconfig"|"$FIXTURE_STATE/plans/"*/kubeconfig|/dev/stdin) ;;
  *) exit 99 ;;
esac
[[ $3 == --context && $4 == "kind-$FIXTURE_CLUSTER" ]]
if flock -n "$FIXTURE_STATE/operation.lock" true; then exit 99; fi
shift 4
if [[ $1 == --request-timeout=* ]]; then shift; fi
case "$1 $2" in
  'config view')
    [[ $3 == --minify ]]
    if [[ $4 == --raw ]]; then
      [[ $5 == -o && $6 == 'jsonpath={.clusters[0].cluster.server}{" "}{.clusters[0].cluster.certificate-authority-data}' ]]
      jq -er '.clusters[0].cluster | .server + " " + .["certificate-authority-data"]' "$config"
    else
      jq -er '.clusters[0].cluster.server' "$config"
    fi
    ;;
  'get namespace')
    [[ $3 == kube-system ]]
    touch "$FIXTURE_UID_READ"
    printf '%s' "$FIXTURE_LIVE_UID"
    ;;
  'wait --for=condition=Ready')
    [[ $3 == --timeout=90s && $# == 6 ]]
    [[ $4 == "node/$FIXTURE_CLUSTER-control-plane" &&
       $5 == "node/$FIXTURE_CLUSTER-worker" && $6 == "node/$FIXTURE_CLUSTER-worker2" ]]
    if [[ $FIXTURE_READINESS != ready ]]; then
      printf '%s\\n' "$FIXTURE_READINESS" >&2
      exit 124
    fi
    ;;
  'get nodes')
    case "$3" in
      -o)
        printf 'node/%s\\n' "$FIXTURE_CLUSTER-worker" "$FIXTURE_CLUSTER-control-plane"
        if [[ $FIXTURE_INVENTORY != missing ]]; then printf 'node/%s\\n' "$FIXTURE_CLUSTER-worker2"; fi
        if [[ $FIXTURE_INVENTORY == extra ]]; then printf 'node/%s\\n' "$FIXTURE_CLUSTER-extra"; fi
        ;;
      -L) printf 'fixture node inventory\\n' ;;
      -l)
        case "$4" in
          'workload=control-plane,node-role.kubernetes.io/control-plane') node=control-plane ;;
          'workload=performance-generator,perfeng.io/node-type=generator') node=worker ;;
          'workload=sut,perfeng.io/node-type=sut') node=worker2 ;;
          *) exit 99 ;;
        esac
        if [[ $FIXTURE_INVENTORY == placement && $node == worker2 ]]; then node=worker; fi
        printf 'node/%s\\n' "$FIXTURE_CLUSTER-$node"
        ;;
      *) exit 99 ;;
    esac
    ;;
  "wait "--for=jsonpath*)
    [[ $4 == namespace/kube-system && $2 == "--for=jsonpath={.metadata.uid}=$FIXTURE_LIVE_UID" ]]
    ;;
  *) exit 99 ;;
esac
"""

KIND = """#!/bin/bash
set -eu
[[ $1 == get && $2 == kubeconfig && $3 == --name && $4 == "$FIXTURE_CLUSTER" ]]
if flock -n "$FIXTURE_STATE/operation.lock" true; then exit 99; fi
jq -cn --arg server "$FIXTURE_DEDICATED_SERVER" --arg ca "$FIXTURE_DEDICATED_CA" \
  '{fixture: "fixture dedicated kubeconfig", clusters: [{cluster: {server: $server, "certificate-authority-data": $ca}}]}'
"""

REGISTERED_TOFU = """#!/bin/bash
set -eu
[[ ! -v TF_CLI_ARGS && ! -v TF_VAR_cluster_name ]]
plan_dir=${1#-chdir=}
shift
[[ $1 == graph || ! -v TF_LOG ]]
[[ $TF_WORKSPACE == default ]]
[[ $TF_CLI_CONFIG_FILE == "$plan_dir/opentofu.tfrc" ]]
lock=$(jq -er .lock "$plan_dir/registration.json")
state=$(jq -er .state "$plan_dir/registration.json")
cluster=$(jq -er .clusterName "$plan_dir/registration.json")
intent=$(jq -er .intent "$plan_dir/binding.json")
if [[ $intent == destroy ]]; then
  [[ ${TF_ENCRYPTION:-} == *'method = method.aes_gcm.destroy'* && $TF_ENCRYPTION == *'enforced = true'* ]]
  encoded=$(awk -F '"' '/passphrase.*base64decode/ {print $6}' <<< "$TF_ENCRYPTION")
  key_path=$(printf '%s' "$encoded" | base64 -d)
  [[ -f $key_path && $key_path != "$plan_dir"/* && $(stat -c '%a' "$key_path") == 600 ]]
  key=$(cat "$key_path")
  [[ $key =~ ^[a-f0-9]{64}$ && $TF_ENCRYPTION != *"$key"* ]]
  key_id=$(sha256sum < "$key_path" | cut -d ' ' -f 1 | base64 -w0)
else
  [[ ! -v TF_ENCRYPTION ]]
fi
if flock -n "$lock" true; then exit 99; fi
write_provider_config() {
  local config=${KUBECONFIG:-$HOME/.kube/config}
  mkdir -p -- "${config%/*}"
  printf 'fixture provider kubeconfig\\n' > "$config"
}
case "$1" in
  init)
    [[ $# == 6 && $* == *-lockfile=readonly* && $* == *-get=false* && $6 == "-backend-config=path=$state" ]]
    mkdir -p -- "$TF_DATA_DIR"
    touch -- "$TF_DATA_DIR/fixture-provider-installed"
    ;;
  plan)
    if [[ $intent == destroy ]]; then
      [[ $2 == -destroy && $# == 7 && $* == *-refresh=false* && $7 == "-out=$plan_dir/saved.tfplan" && -s $state ]]
      tofu_saved_vars=$(base64 -w0 < "$plan_dir/target.auto.tfvars.json")
      jq -n --arg marker "$tofu_saved_vars" --arg key "$key_id" \
        '{encrypted_data: $marker, encryption_version: "v0", meta: {"key_provider.pbkdf2.destroy": $key}}' \
          > "$plan_dir/saved.tfplan"
      printf 'fixture raw native plan contains sensitive-sentinel\\n'
      exit
    fi
    if [[ $* == *-detailed-exitcode* ]]; then
      [[ $* == *"-state=$state"* && -s $state ]]
      write_provider_config
      printf '%s\\n' 'fixture repeat plan'
      if [[ -f "$0.repeat-exit" ]]; then exit "$(cat "$0.repeat-exit")"; fi
      if [[ -f "$0.repeat-lose-readiness" ]]; then touch "${0%/*}/kubectl.worker-unready"; fi
      exit 0
    fi
    [[ $# == 6 && $* == *-refresh=false* && $* == *-lock-timeout=30s* && $6 == "-out=$plan_dir/saved.tfplan" ]]
    python3 - "$plan_dir" <<'PY'
from pathlib import Path

from jsonschema import Draft202012Validator
from markdown_it import MarkdownIt
from sys import argv
from zipfile import ZipFile

root = Path(argv[1])
with ZipFile(root / "saved.tfplan", "w") as archive:
    archive.write(root / "main.tf", "tfconfig/m-/main.tf")
    archive.write(root / "target.auto.tfvars.json", "tfplan")
    archive.writestr("tfconfig/modules.json", '[{"Key":"","Dir":"."}]')
    archive.writestr(
        ".terraform.lock.hcl",
        (root / ".terraform.lock.hcl").read_text().replace('"terraform init"', '"tofu init"', 1),
    )
    for member in ("tfstate", "tfstate-prev", "tfschemas"):
        archive.writestr(member, "{}")
PY
    ;;
  show)
    [[ $# == 3 && ( $3 == "$plan_dir/saved.tfplan" ||
      ( $intent == destroy && $3 == "$plan_dir"/.runtime.??????/saved.tfplan ) ) ]]
    if [[ $2 == -json ]]; then
      provider=registry.terraform.io/elioseverojunior/kind
      host='' api_address=127.0.0.1
      if [[ -f "$0.show-provider-host" ]]; then host=unix:///fixture/other.sock; fi
      if [[ -f "$0.show-public-api" ]]; then api_address=0.0.0.0; fi
      if [[ $intent == destroy ]]; then
        jq -er --arg key "$key_id" 'select(.meta["key_provider.pbkdf2.destroy"] == $key) | .encrypted_data | @base64d' "$3"
      else
        unzip -p "$3" tfplan
      fi | jq --arg provider "$provider" --arg host "$host" --arg api "$api_address" --arg intent "$intent" '{
        variables: (with_entries(.value |= {value: .})),
        configuration: {
          provider_config: {kind: ({name: "kind", full_name: $provider, version_constraint: "0.0.4"}
            + (if $host == "" then {} else {expressions: {host: {constant_value: $host}}} end))},
          root_module: {resources: [{address: "kind_cluster.baseline", provider_config_key: "kind"}]}
        },
        resource_changes: [{
          address: "kind_cluster.baseline", mode: "managed", provider_name: $provider,
          change: {actions: ["create"], after: {name: .cluster_name,
            networking: {api_server_address: $api},
            node: [{role: "control-plane", labels: null}, {role: "worker", labels: null}]}}
        }]
      } | if .variables.https_port and (.variables.audit_policy_path | not) then
        .variables.https_port.value as $https
        | .resource_changes[0].change.after |= (
          .networking += {disable_default_cni: true, kube_proxy_mode: "none"}
          | .wait_for_ready = 0 | .wait_for_nodes_ready = false
          | .node = [
            {role: "control-plane", labels: {workload: "control-plane", "k8s-infrastructure.io/role": "control-plane"}},
            {role: "worker", labels: {workload: "performance-generator", "perfeng.io/node-type": "generator"}},
            {role: "worker", labels: {workload: "sut", "perfeng.io/node-type": "sut"},
              extra_port_mappings: [{container_port:$https, host_port:$https, listen_address:"127.0.0.1", protocol:"TCP"}]}
          ]
          | .node |= map(.labels += {"k8s-infrastructure.io/consumer": "perfeng-checkout", "k8s-infrastructure.io/role": .role}))
      else . end' | if [[ -f "$0.checkout-invalid" ]]; then
        jq '.resource_changes[0].change.after.node[2].extra_port_mappings[0].listen_address = "0.0.0.0"'
      else cat; fi | if [[ $intent == destroy ]]; then
        jq '.resource_changes[0].change |= {actions: ["delete"], after: null,
          before: (.after + {kubeconfig: "sensitive-sentinel"})}'
      else cat; fi
    else
      printf 'fixture readable baseline plan\\n'
    fi
    ;;
  graph)
    [[ $TF_LOG == JSON && $TF_LOG_PROVIDER == OFF && $# == 3 && $2 == -no-color ]]
    [[ $3 == "-plan=$plan_dir/saved.tfplan" ||
      ( $intent == destroy && $3 == "-plan=$plan_dir"/.runtime.??????/saved.tfplan ) ]]
    if [[ -f "$0.graph-stale" ]]; then exit 1; fi
    if [[ -f "$0.graph-state" ]]; then state=$(cat "$0.graph-state"); fi
    if [[ -f "$0.graph-occupy" ]]; then
      printf '%s %s\\n' "$cluster-worker" "$cluster" > "${0%/*}/docker.containers"
    fi
    backend=$(printf 'backend/local: state manager for workspace "default" will:\\n - read initial snapshot from %s\\n - write new snapshots to %s\\n - create any backup at %s.backup' \\
      "$state" "$state" "$state")
    jq -n -c --arg path "$backend" '
      {"@level": "trace", "@message": "Meta.BackendForLocalPlan: instantiated backend of type *local.Local"},
      {"@level": "trace", "@message": $path}' >&2
    ;;
  apply)
    [[ $# == 8 && $2 == -no-color && $3 == -input=false && $4 == -lock-timeout=30s ]]
    [[ $5 == "-state=$state" && $6 == "-state-out=$state" && $7 == "-backup=$state.backup" ]]
    [[ $8 == "$plan_dir/saved.tfplan" ||
      ( $intent == destroy && $8 == "$plan_dir"/.runtime.??????/saved.tfplan ) ]]
    printf '%s\\n' "$8" >> "$0.applies"
    if [[ $intent == destroy ]]; then
      if [[ -f "$0.replace-original" ]]; then
        printf 'replaced ciphertext\\n' > "$plan_dir/saved.tfplan"
      fi
      sha256sum < "$8" | cut -d ' ' -f 1 >> "$0.destroy-applies"
    fi
    write_provider_config
    if [[ -f "$0.apply-error" ]]; then exit 1; fi
    if [[ $intent == destroy ]]; then
      printf '%s\\n' '{"lineage":"fixture-lineage","serial":2,"resources":[],"outputs":{}}' > "$state"
      if [[ ! -f "$0.leave-nodes" ]]; then rm -f "${0%/*}/docker.containers"; fi
      printf 'fixture raw native apply contains sensitive-sentinel\\n'
      exit
    fi
    if [[ -s $state ]]; then exit 0; fi
    config=$(FIXTURE_TOFU_STATE_CONFIG=1 "$(dirname "$0")/kind" get kubeconfig --name "$cluster")
    jq -n --arg cluster "$cluster" --arg config "$config" '
      {lineage: "fixture-lineage", serial: 1, resources: [{mode: "managed", type: "kind_cluster",
        name: "baseline", provider: "provider[\\"registry.terraform.io/elioseverojunior/kind\\"]",
        instances: [{attributes: {name: $cluster, endpoint: "https://127.0.0.1:6443", kubeconfig: $config}}]}]}
      ' > "$state"
    ;;
  *) exit 99 ;;
esac
"""

REGISTERED_KIND = """#!/bin/bash
set -eu
[[ $# == 4 && $1 == get && $2 == kubeconfig && $3 == --name && $DOCKER_HOST == unix:///fixture/* ]]
ca=Zml4dHVyZS1jYQ==
if [[ -z ${FIXTURE_TOFU_STATE_CONFIG:-} && -f "$0.ca" ]]; then ca=$(cat "$0.ca"); fi
jq -n --arg context "kind-$4" --arg ca "$ca" '{
  "current-context": $context,
  contexts: [{name: $context, context: {cluster: $context, user: $context}}],
  clusters: [{name: $context, cluster: {server: "https://127.0.0.1:6443", "certificate-authority-data": $ca}}],
  users: [{name: $context, user: {"client-certificate-data": "Y2VydA==", "client-key-data": "a2V5"}}]
}'
"""

REGISTERED_KUBECTL = """#!/bin/bash
set -eu
rewrite_manifest_and_checksum() {
  local manifest
  manifest=$(cat "$0.latest-manifest")
  printf 'changed\\n' >> "$manifest"
  (cd -- "${manifest%/*}" && sha256sum -- argocd.yaml > SHA256SUMS)
}
if [[ $1 == kustomize ]]; then
  [[ $# == 2 && ! -v KUBECONFIG ]]
  [[ -f "$2/kustomization.yaml" && -f "$2/redis-pull-policy.yaml" ]]
  printf '%s\\n' "${2%/*}/argocd.yaml" > "$0.latest-manifest"
  cat -- "$2/namespace.yaml"
  if [[ -f "$0.cluster-resource" ]]; then cat -- "$0.cluster-resource"; fi
  exit
fi
[[ $1 == --kubeconfig && $3 == --context && $4 == kind-* ]]
config=$2
context=$4
cluster=${context#kind-}
shift 4
if [[ $1 == --request-timeout=* ]]; then shift; fi
case "$1 $2" in
  'config view')
    [[ $3 == --minify && $4 == --raw && $5 == -o && $6 == json ]]
    cat -- "$config"
    ;;
  'get namespace')
    if [[ $3 == argocd ]]; then
      [[ $4 == --ignore-not-found && $5 == -o && $6 == jsonpath=* ]]
      if [[ -f "$0.argocd-owner" ]]; then cat "$0.argocd-owner"; fi
      if [[ -f "$0.change-manifest" ]]; then printf 'changed\\n' >> "$(cat "$0.latest-manifest")"; fi
      if [[ -f "$0.rewrite-before-apply" ]]; then rewrite_manifest_and_checksum; fi
      exit
    fi
    [[ $3 == kube-system && $4 == -o && $5 == 'jsonpath={.metadata.uid}' ]]
    [[ $config != /dev/stdin && -f $config ]]
    printf '%s\\n' "$config" >> "$0.uid-reads"
    if [[ -f "$0.uid" ]]; then cat "$0.uid"; else printf '%s\\n' fixture-kube-system-uid; fi
    ;;
  'get -f')
    [[ $# == 7 && $3 == - && $4 == --ignore-not-found && $5 == --no-headers && $6 == -o &&
      $7 == 'custom-columns=OWNER:.metadata.labels.infra\\.k8s-infrastructure\\.io/owner' ]]
    cat > "$0.preflight-manifest"
    if [[ -f "$0.existing-owner" ]]; then cat "$0.existing-owner"; fi
    ;;
  'wait --for=condition=Ready')
    [[ $3 == --timeout=90s && $4 == "node/$cluster-control-plane" && $5 == "node/$cluster-worker" ]]
    if [[ $cluster == perfeng-fixture ]]; then
      [[ $# == 6 && $6 == "node/$cluster-worker2" ]]
    else
      [[ $# == 5 ]]
    fi
    if [[ -f "$0.not-ready" ]]; then exit 1; fi
    ;;
  'get nodes')
    [[ $3 == -o && $4 == json ]]
    if [[ -f "$0.nodes" ]]; then cat "$0.nodes"; else
      worker_ready=True
      if [[ -f "$0.worker-unready" ]]; then worker_ready=False; fi
      jq -n --arg cluster "$cluster" --arg worker_ready "$worker_ready" '{items: [
        {metadata: {name: ($cluster + "-worker"), labels: {}},
          status: {conditions: [{type: "Ready", status: $worker_ready}]}},
        {metadata: {name: ($cluster + "-control-plane"), labels: {"node-role.kubernetes.io/control-plane": ""}},
          status: {conditions: [{type: "Ready", status: "True"}]}}
      ]}'
    fi
    ;;
  'apply --server-side'|'diff --server-side')
    [[ $# == 5 && $3 == --field-manager=k8s-infrastructure && $4 == -f && $5 == - ]]
    if flock -n "${config%/*}/operation.lock" true; then exit 99; fi
    cat > "$0.$1-manifest"
    if [[ $1 == apply ]]; then
      printf '%s\\n' 'argocd argocd k8s-infrastructure kubernetes-substrate' > "$0.argocd-owner"
      printf '%s\\n' 'registered-kind-argocd' > "$0.existing-owner"
    else
      if [[ -f "$0.diff-changes" ]]; then printf 'drift\\n'; fi
      if [[ -f "$0.change-final-uid" ]]; then printf 'changed-uid\\n' > "$0.uid"; fi
    fi
    ;;
  '-n argocd')
    [[ $* == '-n argocd rollout status --timeout=240s deployment/argocd-applicationset-controller deployment/argocd-dex-server deployment/argocd-notifications-controller deployment/argocd-redis deployment/argocd-repo-server deployment/argocd-server statefulset/argocd-application-controller' ]]
    if [[ -f "$0.rollout-error" ]]; then exit 1; fi
    if [[ -f "$0.rewrite-before-diff" ]]; then rewrite_manifest_and_checksum; fi
    printf '%s\\n' 'fixture controller rollouts passed'
    ;;
  *) exit 99 ;;
esac
"""


@unittest.skipUnless(JUST, "set KIND_TEST_JUST to the pinned Linux AMD64 just binary")
class KindJustTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        legacy_fixture = os.environ.get("KIND_TEST_LEGACY_JUSTFILE")
        if legacy_fixture:
            cls.legacy_justfile = Path(legacy_fixture).read_bytes()
        else:
            cls.legacy_justfile = subprocess.check_output(
                ["git", "show", f"{LEGACY_REVISION}:justfile"], cwd=REPO, timeout=20
            )

    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="kind-just-fixture-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.home = self.root / "operator home"
        self.home.mkdir(mode=0o700)
        self.env = {"HOME": str(self.home), "PATH": os.defpath, "GIT_CONFIG_NOSYSTEM": "1"}
        (self.root / "justfile").write_bytes(self.legacy_justfile)

    def test_bare_just_lists_supported_tasks(self):
        result = self.command(JUST or "just", cwd=self.root)
        self.assertEqual(result.returncode, 0, result.stderr)
        for signature in (
            "plan PROFILE INTENT",
            "apply PROFILE INTENT ABSOLUTE_PLAN_PATH SHA256 APPROVER APPROVAL_UTC",
            "verify PROFILE ABSOLUTE_PLAN_PATH",
        ):
            with self.subTest(recipe=signature):
                self.assertRegex(result.stdout, rf"(?m)^\s+{signature}\b")

    def test_plan_refuses_unregistered_profile_and_intent(self):
        result = self.command(JUST or "just", "plan", "pilot-74", cwd=self.root)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.home / ".local").exists())
        marker = self.root / "substitution-ran"
        for profile, intent, message in (
            (f"$(touch {marker})", "create", "Unknown kind profile"),
            ("pilot-74", "apply", "Plan intent must be create or managed"),
        ):
            with self.subTest(profile=profile, intent=intent):
                result = self.command(JUST or "just", "plan", profile, intent, cwd=self.root)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertFalse(marker.exists())
                self.assertFalse((self.home / ".local").exists())

    def command(self, *args: str, cwd: Path, input_text: str | None = None):
        return subprocess.run(
            args,
            cwd=cwd,
            env=self.env,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )

    def git(self, *args: str):
        result = self.command("git", *args, cwd=self.checkout)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def prepare_checkout(self, profile: str):
        self.checkout = self.root / "checkout"
        self.checkout.mkdir()
        (self.checkout / "justfile").write_bytes(self.legacy_justfile)
        for path in (RUNBOOK, *(MODULE / name for name in PROFILE_FILES)):
            destination = self.checkout / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / path, destination)
        self.git("init", "--quiet")
        self.git("add", ".")
        self.git(
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "-qm",
            "Reviewed inputs",
        )
        self.revision = self.git("rev-parse", "HEAD")

        self.state = (
            self.home
            / ".local/state/perfeng"
            / ("kind-74" if profile == "pilot-74" else "kind-434")
        )
        self.state.mkdir(mode=0o700, parents=True)
        tools = self.home / ".local/state/perfeng/kind-74/bin"
        tools.mkdir(mode=0o700, parents=True)
        for name, contents in (
            ("docker", DOCKER),
            ("tofu", TOFU),
            ("kubectl", KUBECTL),
            ("kind", KIND),
            ("timeout", TIMEOUT),
        ):
            tool = tools / name
            tool.write_text(contents, encoding="utf-8")
            tool.chmod(0o700)
        (self.state / "opentofu.tfrc").touch(mode=0o600)
        self.plan_attempted = self.root / "plan-attempted"
        self.tofu_deadlines = self.root / "tofu-deadlines"
        self.apply_attempts = self.root / "apply-attempts"
        self.uid_read = self.root / "uid-read"
        real_timeout = shutil.which("timeout", path=os.defpath)
        if real_timeout is None:
            self.fail("timeout is required for the local kind planning fixtures")
        self.env.update(
            EXPECTED_DAEMON="fixture-daemon",
            FIXTURE_DAEMON="fixture-daemon",
            FIXTURE_CLUSTER="perfeng-iac-pilot-74"
            if profile == "pilot-74"
            else "perfeng-retained-434",
            FIXTURE_PLAN_CLUSTER="perfeng-iac-pilot-74"
            if profile == "pilot-74"
            else "perfeng-retained-434",
            FIXTURE_APPLY_ATTEMPTS=str(self.apply_attempts),
            FIXTURE_APPLY_ERROR="none",
            FIXTURE_INVENTORY="correct",
            FIXTURE_READINESS="ready",
            FIXTURE_REPEAT_EXIT="0",
            FIXTURE_LABEL="",
            FIXTURE_NAME="",
            FIXTURE_STATE=str(self.state),
            FIXTURE_RESOURCES="",
            FIXTURE_NAME_MATCH="true",
            FIXTURE_LIVE_UID="fixture-uid",
            FIXTURE_UID_READ=str(self.uid_read),
            FIXTURE_STATE_ENDPOINT="https://127.0.0.1:12345",
            FIXTURE_STATE_CONFIG_SERVER="https://127.0.0.1:12345",
            FIXTURE_STATE_CONFIG_CA="Zml4dHVyZS1jYQ==",
            FIXTURE_DEDICATED_SERVER="https://127.0.0.1:12345",
            FIXTURE_DEDICATED_CA="Zml4dHVyZS1jYQ==",
            FIXTURE_PLAN_ATTEMPTED=str(self.plan_attempted),
            FIXTURE_PLAN_ERROR="no",
            FIXTURE_TOFU_DEADLINES=str(self.tofu_deadlines),
            FIXTURE_REAL_TIMEOUT=real_timeout,
        )

    def plan(self, interface: str, profile: str, intent: str):
        if interface == "just":
            return self.command(JUST or "just", "plan", profile, intent, cwd=self.checkout)
        self.env.update(PROFILE=profile, INTENT=intent)
        runbook = (self.checkout / RUNBOOK).read_text(encoding="utf-8")
        native_section = runbook.split("### Plan with native commands\n", 1)[1]
        source = native_section.split("~~~bash\n", 1)[1].split("~~~", 1)[0]
        return self.command("bash", "--noprofile", "--norc", cwd=self.checkout, input_text=source)

    def saved_plan(self, interface: str, profile: str, intent: str):
        plans = self.state / "plans"
        previous = set(plans.glob("plan.*/saved.tfplan"))
        result = self.plan(interface, profile, intent)
        self.assertEqual(result.returncode, 0, result.stderr)
        (saved,) = set(plans.glob("plan.*/saved.tfplan")) - previous
        return saved

    def apply(self, profile: str, intent: str, saved: Path | str, digest: str):
        return self.command(
            JUST or "just",
            "apply",
            profile,
            intent,
            str(saved),
            digest,
            "Fixture Approver",
            "2026-11-28T01:02:03Z",
            cwd=self.checkout,
        )

    def register_existing_cluster(self, uid: str = "fixture-uid", daemon: str = "fixture-daemon"):
        (self.state / "identity.json").write_text(
            json.dumps({"daemon": daemon, "uid": uid}) + "\n", encoding="utf-8"
        )
        (self.state / "kubeconfig").touch(mode=0o600)
        (self.state / "cluster.tfstate").touch(mode=0o600)
        self.env.update(FIXTURE_RESOURCES="kind_cluster.pilot")

    def test_applies_a_native_managed_plan_and_verifies_with_staged_inputs(self):
        profile = "pilot-74"
        self.prepare_checkout(profile)
        self.register_existing_cluster()
        saved = self.saved_plan("native", profile, "managed")
        digest = hashlib.sha256(saved.read_bytes()).hexdigest()
        (self.checkout / MODULE / "main.tf").unlink()
        self.env["TF_CLI_ARGS_apply"] = "-lock=false"
        result = self.apply(profile, "managed", saved, digest)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("zero changes", result.stdout)
        self.assertEqual((saved.parent / "apply.log").read_text(), "fixture apply complete\n")
        self.assertEqual((saved.parent / "nodes.txt").read_text(), "fixture node inventory\n")
        self.assertEqual((saved.parent / "repeat.log").read_text(), "fixture repeat plan\n")
        self.assertEqual(self.apply_attempts.read_text(), "apply\n")
        retried = self.apply(profile, "managed", saved, digest)
        self.assertNotEqual(retried.returncode, 0)
        self.assertIn("already attempted", retried.stderr)
        self.assertEqual(self.apply_attempts.read_text(), "apply\n")
        self.assert_lock_released()

    def native_block(self, heading: str, index: int = 0):
        runbook = (self.checkout / RUNBOOK).read_text(encoding="utf-8")
        section = runbook.split(f"{heading}\n", 1)[1].split("\n## ", 1)[0]
        return re.findall(r"^~~~sh\n(.*?)^~~~$", section, re.MULTILINE | re.DOTALL)[index]

    def native_operation(self, *headings: str):
        session = "## Open a locked session"
        source = [self.native_block(session, 1)]
        if self.env.get("INTENT") != "create":
            source.append(self.native_block(session, 2))
        source.extend(self.native_block(heading) for heading in headings)
        return self.command(
            "bash",
            "--noprofile",
            "--norc",
            "-e",
            "-o",
            "pipefail",
            "-c",
            self.native_block(session),
            cwd=self.checkout,
            input_text="\n".join(source),
        )

    def native_apply(self, intent: str, saved: Path, digest: str, *after_apply: str):
        self.env.update(
            INTENT=intent,
            APPROVED_PLAN=str(saved),
            APPROVED_SHA256=digest,
            APPROVED_BY="Fixture Approver",
            APPROVED_AT="2026-11-28T01:02:03Z",
        )
        target = "### Vacant target" if intent == "create" else "### Managed target"
        return self.native_operation(
            "### Locate the approved plan",
            "## Check the plan target",
            target,
            "### Run the saved apply",
            *after_apply,
        )

    def verify(self, profile: str, saved: Path):
        return self.command(JUST or "just", "verify", profile, str(saved), cwd=self.checkout)

    def native_verify(self, saved: Path):
        self.env.update(INTENT="managed", APPROVED_PLAN=str(saved))
        return self.native_operation(
            "### Locate the approved plan",
            "### Resume verification",
            "## Check the plan target",
            "### Managed target",
            "## Verify the apply",
        )

    def test_native_apply_of_a_recipe_plan_can_resume_with_the_recipe(self):
        profile = "pilot-74"
        self.prepare_checkout(profile)
        self.register_existing_cluster()
        saved = self.saved_plan("just", profile, "managed")
        digest = hashlib.sha256(saved.read_bytes()).hexdigest()
        result = self.native_apply("managed", saved, digest)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.verify(profile, saved)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("zero changes", result.stdout)
        self.assertEqual(self.apply_attempts.read_text(), "apply\n")
        self.assert_lock_released()

    def test_apply_refuses_resource_actions_outside_the_approved_target_and_intent(self):
        profile = "pilot-74"
        self.prepare_checkout(profile)
        self.register_existing_cluster()
        saved = self.saved_plan("just", profile, "managed")
        digest = hashlib.sha256(saved.read_bytes()).hexdigest()
        cluster_change = {
            "address": "kind_cluster.pilot",
            "mode": "managed",
            "provider_name": "registry.terraform.io/elioseverojunior/kind",
            "change": {"actions": ["no-op"], "after": {"name": self.env["FIXTURE_CLUSTER"]}},
        }
        unrelated_change = {**cluster_change, "address": "kind_cluster.unrelated"}
        for changes in (
            [],
            [cluster_change, unrelated_change],
            [unrelated_change],
            [{**cluster_change, "mode": "data"}],
            [{**cluster_change, "provider_name": "registry.example.invalid/other/kind"}],
            *(
                [{**cluster_change, "change": {**cluster_change["change"], "actions": actions}}]
                for actions in (["delete"], ["delete", "create"], ["create", "delete"], ["create"])
            ),
        ):
            self.env["FIXTURE_PLAN_RESOURCE_CHANGES"] = json.dumps(changes)
            for interface in ("just", "native"):
                with self.subTest(changes=changes, interface=interface):
                    if interface == "just":
                        result = self.apply(profile, "managed", saved, digest)
                    else:
                        result = self.native_apply("managed", saved, digest)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("unexpected resource changes", result.stderr)
                    self.assertFalse(self.apply_attempts.exists())
                    self.assert_lock_released()

    def test_native_verification_resumes_an_interrupted_recipe_apply(self):
        profile = "pilot-74"
        self.prepare_checkout(profile)
        self.register_existing_cluster()
        saved = self.saved_plan("native", profile, "managed")
        digest = hashlib.sha256(saved.read_bytes()).hexdigest()
        self.env["FIXTURE_READINESS"] = "fixture wait interrupted"
        result = self.apply(profile, "managed", saved, digest)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("verification phase", result.stderr)
        log = saved.parent / "verify.log"
        self.assertIn("fixture wait interrupted", log.read_text())
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        self.assert_lock_released()

        self.env["FIXTURE_READINESS"] = "ready"
        result = self.native_verify(saved)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("zero changes", result.stdout)
        self.assertEqual(self.apply_attempts.read_text(), "apply\n")
        self.assert_lock_released()

    def test_native_verification_records_private_evidence_for_readiness_and_placement(self):
        profile = "pilot-74"
        self.prepare_checkout(profile)
        self.register_existing_cluster()
        saved = self.saved_plan("just", profile, "managed")
        digest = hashlib.sha256(saved.read_bytes()).hexdigest()
        result = self.native_apply("managed", saved, digest)
        self.assertEqual(result.returncode, 0, result.stderr)
        log = saved.parent / "verify.log"

        self.env["FIXTURE_READINESS"] = "fixture wait interrupted"
        result = self.native_verify(saved)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("did not all become Ready", result.stderr)
        self.assertIn("fixture wait interrupted", log.read_text())
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        self.assertFalse((saved.parent / "repeat.log").exists())

        self.env.update(FIXTURE_READINESS="ready", FIXTURE_INVENTORY="placement")
        result = self.native_verify(saved)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unexpected placement", result.stderr)
        self.assertIn(
            f"Selector workload=sut,perfeng.io/node-type=sut returned node/{self.env['FIXTURE_CLUSTER']}-worker",
            log.read_text(),
        )
        self.assertFalse((saved.parent / "repeat.log").exists())
        self.assert_lock_released()

    def test_verify_refuses_a_coherent_replacement_registration(self):
        profile = "pilot-74"
        self.prepare_checkout(profile)
        self.register_existing_cluster()
        saved = self.saved_plan("just", profile, "managed")
        digest = hashlib.sha256(saved.read_bytes()).hexdigest()
        self.env["FIXTURE_READINESS"] = "one node unready"
        result = self.apply(profile, "managed", saved, digest)
        self.assertIn("did not all become Ready", result.stderr)
        self.env["FIXTURE_READINESS"] = "ready"
        for uid, daemon in (("replacement-uid", "fixture-daemon"), ("fixture-uid", "other-daemon")):
            self.register_existing_cluster(uid=uid, daemon=daemon)
            self.env.update(FIXTURE_LIVE_UID=uid, FIXTURE_DAEMON=daemon)
            for interface in ("just", "native"):
                with self.subTest(interface=interface, uid=uid, daemon=daemon):
                    result = (
                        self.verify(profile, saved)
                        if interface == "just"
                        else self.native_verify(saved)
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("apply receipt differs from the registered target", result.stderr)
                    self.assertFalse((saved.parent / "repeat.log").exists())
                    self.assert_lock_released()

    def test_apply_and_verify_refuse_altered_or_extra_staged_inputs(self):
        profile = "pilot-74"
        self.prepare_checkout(profile)
        self.register_existing_cluster()
        saved = self.saved_plan("native", profile, "managed")
        digest = hashlib.sha256(saved.read_bytes()).hexdigest()
        for operation in ("apply", "verify"):
            if operation == "verify":
                self.env["FIXTURE_READINESS"] = "one node unready"
                result = self.apply(profile, "managed", saved, digest)
                self.assertIn("did not all become Ready", result.stderr)
                self.env["FIXTURE_READINESS"] = "ready"
                self.assertFalse((saved.parent / "repeat.log").exists())
            for filename, message in (
                ("main.tf", "differs from the reviewed source"),
                (".terraform.lock.hcl", "differs from the reviewed source"),
                ("target.auto.tfvars", "differs from the reviewed source"),
                ("source-revision.txt", "source revision does not match"),
                ("injected.tf", "Unexpected OpenTofu input"),
                ("injected.tofu", "Unexpected OpenTofu input"),
                ("injected.auto.tfvars", "Unexpected OpenTofu input"),
                ("injected.tf.json", "Unexpected OpenTofu input"),
                ("injected.tofu.json", "Unexpected OpenTofu input"),
                ("injected.auto.tfvars.json", "Unexpected OpenTofu input"),
            ):
                path = saved.parent / filename
                original = path.read_bytes() if path.exists() else None
                path.write_bytes(b"fixture account data must stay private\n")
                try:
                    for interface in ("just", "native"):
                        with self.subTest(
                            operation=operation, interface=interface, filename=filename
                        ):
                            if operation == "apply" and interface == "just":
                                result = self.apply(profile, "managed", saved, digest)
                            elif operation == "apply":
                                result = self.native_apply("managed", saved, digest)
                            elif interface == "just":
                                result = self.verify(profile, saved)
                            else:
                                result = self.native_verify(saved)
                            self.assertNotEqual(result.returncode, 0)
                            self.assertIn(message, result.stderr)
                            self.assertNotIn("fixture account data", result.stderr + result.stdout)
                            self.assertFalse((saved.parent / "repeat.log").exists())
                            self.assert_lock_released()
                finally:
                    if original is None:
                        path.unlink()
                    else:
                        path.write_bytes(original)
            if operation == "apply":
                self.assertFalse(self.apply_attempts.exists())

    def test_native_legacy_verification_requires_the_original_approved_digest(self):
        profile = "pilot-74"
        self.prepare_checkout(profile)
        self.register_existing_cluster()
        saved = self.saved_plan("native", profile, "managed")
        digest = hashlib.sha256(saved.read_bytes()).hexdigest()
        result = self.native_verify(saved)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("original approved digest", result.stderr)
        self.env["APPROVED_SHA256"] = digest
        result = self.native_verify(saved)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("zero changes", result.stdout)
        self.assert_lock_released()

    def test_create_records_the_uid_from_the_dedicated_kubeconfig(self):
        profile = "pilot-74"
        self.prepare_checkout(profile)
        saved = self.saved_plan("native", profile, "create")
        digest = hashlib.sha256(saved.read_bytes()).hexdigest()
        result = self.apply(profile, "create", saved, digest)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("zero changes", result.stdout)
        for filename, expected in (
            ("kubeconfig", "fixture dedicated kubeconfig"),
            ("identity.json", "fixture-uid"),
        ):
            registered = self.state / filename
            self.assertEqual(registered.read_bytes(), (saved.parent / filename).read_bytes())
            self.assertIn(expected, registered.read_text())
            self.assertEqual(registered.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.apply_attempts.read_text(), "apply\n")
        self.assert_lock_released()

    def test_create_refuses_to_read_a_uid_when_the_kubeconfig_differs_from_state(self):
        profile = "pilot-74"
        self.prepare_checkout(profile)
        for interface in ("just", "native"):
            for variable, wrong in (
                ("FIXTURE_STATE_ENDPOINT", "https://127.0.0.1:43210"),
                ("FIXTURE_STATE_CONFIG_SERVER", "https://127.0.0.1:43210"),
                ("FIXTURE_DEDICATED_CA", "b3RoZXItY2E="),
            ):
                with self.subTest(interface=interface, variable=variable):
                    saved = self.saved_plan("just", profile, "create")
                    digest = hashlib.sha256(saved.read_bytes()).hexdigest()
                    previous = self.env[variable]
                    self.env[variable] = wrong
                    if interface == "just":
                        result = self.apply(profile, "create", saved, digest)
                    else:
                        result = self.native_apply(
                            "create", saved, digest, "## Register a new cluster"
                        )
                    self.env[variable] = previous
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("saved kubeconfig differs", result.stderr)
                    self.assertFalse(self.uid_read.exists())
                    self.assertFalse((self.state / "kubeconfig").exists())
                    self.assertFalse((self.state / "identity.json").exists())
                    self.assert_lock_released()
                    (self.state / "cluster.tfstate").unlink()

    def test_incomplete_create_registration_preserves_evidence_for_recovery(self):
        profile = "pilot-74"
        self.prepare_checkout(profile)
        saved = self.saved_plan("just", profile, "create")
        digest = hashlib.sha256(saved.read_bytes()).hexdigest()
        self.env["FIXTURE_LIVE_UID"] = ""
        result = self.apply(profile, "create", saved, digest)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("registration phase", result.stderr)
        self.assertIn("has no UID", result.stderr)
        self.assertTrue((saved.parent / "kubeconfig").exists())
        self.assertFalse((self.state / "identity.json").exists())
        self.assertFalse((saved.parent / "repeat.log").exists())
        self.assertEqual(
            (saved.parent / "apply.status").read_text(), f"applied {digest} fixture-daemon\n"
        )
        result = self.verify(profile, saved)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no completed apply receipt", result.stderr)
        self.assertEqual(self.apply_attempts.read_text(), "apply\n")
        self.assert_lock_released()

        self.env.update(INTENT="create", APPROVED_PLAN=str(saved), FIXTURE_LIVE_UID="fixture-uid")
        result = self.native_operation(
            "### Locate the approved plan",
            "## Check the plan target",
            "## Register a new cluster",
            "## Verify the apply",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("zero changes", result.stdout)
        self.assertEqual(
            (saved.parent / "apply.status").read_text(),
            f"complete {digest} fixture-uid fixture-daemon\n",
        )
        self.assertEqual(self.apply_attempts.read_text(), "apply\n")
        self.assert_lock_released()

    def test_apply_refuses_a_wrong_daemon_uid_or_saved_plan_cluster(self):
        profile = "retained-434"
        self.prepare_checkout(profile)
        self.register_existing_cluster()
        saved = self.saved_plan("just", profile, "managed")
        digest = hashlib.sha256(saved.read_bytes()).hexdigest()
        for variable, wrong, message in (
            ("FIXTURE_DAEMON", "other-daemon", "Docker daemon ID differs"),
            ("FIXTURE_LIVE_UID", "other-uid", "live kube-system UID"),
            (
                "FIXTURE_PLAN_CLUSTER",
                "perfeng-iac-pilot-74",
                "saved plan names a different cluster",
            ),
        ):
            with self.subTest(variable=variable):
                previous = self.env[variable]
                self.env[variable] = wrong
                result = self.apply(profile, "managed", saved, digest)
                self.env[variable] = previous
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertFalse(self.apply_attempts.exists())
                self.assertFalse((saved.parent / "apply.status").exists())
                self.assert_lock_released()

    def test_stale_apply_keeps_backend_refusal_and_never_plans_or_verifies(self):
        profile = "pilot-74"
        self.prepare_checkout(profile)
        saved = self.saved_plan("native", profile, "create")
        digest = hashlib.sha256(saved.read_bytes()).hexdigest()
        self.env["FIXTURE_APPLY_ERROR"] = "stale"
        self.plan_attempted.unlink()
        result = self.apply(profile, "create", saved, digest)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("apply phase", result.stderr)
        self.assertIn("Saved plan is stale", (saved.parent / "apply.log").read_text())
        self.assertFalse(self.plan_attempted.exists())
        self.assertFalse((self.state / "identity.json").exists())
        result = self.verify(profile, saved)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no completed apply receipt", result.stderr)
        self.assertEqual(self.apply_attempts.read_text(), "apply\n")
        self.assert_lock_released()

    def test_verify_requires_ready_nodes_exact_inventory_placement_and_zero_changes(self):
        profile = "pilot-74"
        self.prepare_checkout(profile)
        self.register_existing_cluster()
        saved = self.saved_plan("just", profile, "managed")
        digest = hashlib.sha256(saved.read_bytes()).hexdigest()
        result = self.apply(profile, "managed", saved, digest)
        self.assertEqual(result.returncode, 0, result.stderr)
        for variable, wrong, message in (
            ("FIXTURE_READINESS", "one node unready", "did not all become Ready"),
            ("FIXTURE_INVENTORY", "missing", "Unexpected node inventory"),
            ("FIXTURE_INVENTORY", "extra", "Unexpected node inventory"),
            ("FIXTURE_INVENTORY", "placement", "Unexpected placement"),
            ("FIXTURE_REPEAT_EXIT", "2", "Repeat plan exited 2"),
        ):
            with self.subTest(variable=variable, wrong=wrong):
                previous = self.env[variable]
                self.env[variable] = wrong
                result = self.verify(profile, saved)
                self.env[variable] = previous
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertIn("verification phase", result.stderr)
                self.assert_lock_released()
        result = self.verify(profile, saved)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("zero changes", result.stdout)
        self.assertEqual(self.apply_attempts.read_text(), "apply\n")

    def test_apply_refuses_an_unapproved_digest_and_noncanonical_plan(self):
        profile = "pilot-74"
        self.prepare_checkout(profile)
        saved = self.saved_plan("native", profile, "create")
        digest = hashlib.sha256(saved.read_bytes()).hexdigest()
        alias = saved.with_name("link.tfplan")
        alias.symlink_to(saved)
        outside = self.root / "saved.tfplan"
        shutil.copy2(saved, outside)
        for path, sha, message in (
            (saved, "0" * 64, "approved SHA-256"),
            (saved.relative_to(self.root), digest, "canonical saved plan"),
            (f"{saved.parent}/../{saved.parent.name}/saved.tfplan", digest, "canonical saved plan"),
            (outside, digest, "canonical saved plan"),
            (alias, digest, "canonical saved plan"),
        ):
            with self.subTest(path=path, digest=sha):
                result = self.apply(profile, "create", path, sha)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertFalse((saved.parent / "apply.log").exists())
                self.assertFalse((saved.parent / "apply.status").exists())
                self.assert_lock_released()

    def test_directs_each_interface_to_reviewed_inputs_and_compatible_artifacts(self):
        profile = "retained-434"
        self.prepare_checkout(profile)
        inputs = {
            "main.tf": MODULE / "main.tf",
            ".terraform.lock.hcl": MODULE / ".terraform.lock.hcl",
            "target.auto.tfvars": MODULE / "profiles" / profile / "target.auto.tfvars",
            "retained_override.tf": MODULE / "profiles" / profile / "retained-lifecycle.tf",
        }
        expected_blobs = {
            name: self.git("rev-parse", f"{self.revision}:{path}") for name, path in inputs.items()
        }
        # Change only file metadata so a normal Git status would refresh the index.
        runbook = self.checkout / RUNBOOK
        metadata = runbook.stat()
        os.utime(runbook, ns=(metadata.st_atime_ns, metadata.st_mtime_ns - 1_000_000_000))
        self.assertEqual(self.git("--no-optional-locks", "status", "--porcelain"), "")
        index_before = (self.checkout / ".git/index").read_bytes()
        self.env.update(
            TF_LOG="TRACE",
            TF_LOG_PATH=str(self.root / "outside-plan.log"),
            TF_LOG_CORE="TRACE",
            TF_LOG_PROVIDER="TRACE",
        )

        for interface in ("just", "native"):
            with self.subTest(interface=interface):
                result = self.plan(interface, profile, "create")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((self.checkout / ".git/index").read_bytes(), index_before)
                reviews = set((self.state / "plans").glob("plan.*/REVIEW.md"))
                self.assertEqual(len(reviews), 1)
                review = reviews.pop()
                directory = review.parent
                self.assertEqual(
                    {
                        name: self.git("hash-object", "--no-filters", str(directory / name))
                        for name in inputs
                    },
                    expected_blobs,
                )
                self.assertEqual(
                    (directory / "source-revision.txt").read_text().strip(), self.revision
                )
                self.assertEqual((directory / "plan.txt").read_text(), "fixture readable plan\n")
                saved = directory / "saved.tfplan"
                digest = hashlib.sha256(b"fixture saved plan\n").hexdigest()
                self.assertEqual((directory / "SHA256SUMS").read_text(), f"{digest}  {saved}\n")
                evidence = review.read_text(encoding="utf-8")
                for field in (profile, self.revision, "create", str(saved), digest):
                    self.assertIn(field, evidence)
                self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
                self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
                self.assert_lock_released()
                shutil.rmtree(directory)

    def assert_lock_released(self):
        lock = self.command(
            "flock", "-n", str(self.state / "operation.lock"), "true", cwd=self.checkout
        )
        self.assertEqual(lock.returncode, 0, lock.stderr)

    def assert_refused(self, interface: str, intent: str, message: str):
        result = self.plan(interface, "pilot-74", intent)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(message, result.stderr)
        self.assertFalse(self.plan_attempted.exists())
        self.assertFalse(list((self.state / "plans").glob("plan.*/REVIEW.md")))

    def test_create_refuses_a_wrong_daemon_or_either_docker_collision(self):
        self.prepare_checkout("pilot-74")
        for interface in ("just", "native"):
            for variable, value, message in (
                ("EXPECTED_DAEMON", "", "Set the registered Docker daemon ID"),
                ("FIXTURE_DAEMON", "other-daemon", "Docker daemon ID differs"),
                ("FIXTURE_LABEL", "occupied-label", "kind name is already in use"),
                ("FIXTURE_NAME", "occupied-name", "kind name is already in use"),
                ("FIXTURE_NAME_MATCH", "false", "staged cluster name differs"),
            ):
                with self.subTest(interface=interface, variable=variable):
                    original = self.env[variable]
                    self.env[variable] = value
                    try:
                        self.assert_refused(interface, "create", message)
                    finally:
                        self.env[variable] = original

    def test_create_refuses_existing_state_and_registration(self):
        self.prepare_checkout("pilot-74")
        (self.state / "cluster.tfstate").touch(mode=0o600)
        self.env["FIXTURE_RESOURCES"] = "kind_cluster.pilot"
        for interface in ("just", "native"):
            with self.subTest(interface=interface):
                self.assert_refused(interface, "create", "state already contains resources")
        (self.state / "identity.json").touch(mode=0o600)
        for interface in ("just", "native"):
            with self.subTest(interface=interface):
                self.assert_refused(interface, "create", "already has a registration file")

    def test_refuses_dirty_checkout_and_redirected_plan_directory(self):
        self.prepare_checkout("pilot-74")
        untracked = self.checkout / "work-in-progress"
        untracked.touch()
        for interface in ("just", "native"):
            with self.subTest(interface=interface):
                self.assert_refused(interface, "create", "clean, reviewed checkout")
        untracked.unlink()
        redirected = self.root / "redirected"
        redirected.mkdir()
        (self.state / "plans").symlink_to(redirected)
        for interface in ("just", "native"):
            with self.subTest(interface=interface):
                self.assert_refused(
                    interface, "create", "state file or plan directory is invalid or redirected"
                )
        self.assertFalse(list(redirected.iterdir()))

    def test_refuses_git_flags_that_hide_planning_files(self):
        self.prepare_checkout("pilot-74")
        for flag, path in (
            ("assume-unchanged", MODULE / "main.tf"),
            ("skip-worktree", Path("justfile")),
        ):
            with self.subTest(flag=flag):
                file = self.checkout / path
                reviewed = file.read_bytes()
                self.git("update-index", f"--{flag}", str(path))
                file.write_bytes(reviewed + b"\n# Unreviewed local change\n")
                self.assertEqual(self.git("--no-optional-locks", "status", "--porcelain"), "")
                for interface in ("just", "native"):
                    with self.subTest(interface=interface):
                        self.assert_refused(interface, "create", flag)
                file.write_bytes(reviewed)
                self.git("update-index", f"--no-{flag}", str(path))

    def test_create_checks_occupied_state_despite_ambient_state_list_arguments(self):
        self.prepare_checkout("pilot-74")
        (self.state / "cluster.tfstate").touch(mode=0o600)
        alternate_state = self.root / "vacant.tfstate"
        alternate_state.touch(mode=0o600)
        self.env.update(
            FIXTURE_RESOURCES="kind_cluster.pilot",
            TF_CLI_ARGS_state_list=f"-state={alternate_state}",
        )
        for interface in ("just", "native"):
            with self.subTest(interface=interface):
                self.assert_refused(interface, "create", "state already contains resources")

    def test_managed_requires_matching_registration_state_and_live_uid(self):
        self.prepare_checkout("pilot-74")
        for interface in ("just", "native"):
            with self.subTest(interface=interface):
                self.assert_refused(
                    interface, "managed", "kubeconfig or identity record is missing"
                )

        (self.state / "identity.json").write_text(
            '{"daemon":"fixture-daemon","uid":"fixture-uid"}\n', encoding="utf-8"
        )
        (self.state / "kubeconfig").touch(mode=0o600)
        (self.state / "cluster.tfstate").touch(mode=0o600)
        self.env.update(
            FIXTURE_RESOURCES="kind_cluster.pilot", EXPECTED_DAEMON="ignored-for-managed"
        )
        for interface in ("just", "native"):
            for variable, value, message in (
                ("FIXTURE_DAEMON", "other-daemon", "Docker daemon ID differs"),
                (
                    "FIXTURE_RESOURCES",
                    "kind_cluster.foreign",
                    "state must contain only kind_cluster.pilot",
                ),
                ("FIXTURE_NAME_MATCH", "false", "state or staged cluster name differs"),
                ("FIXTURE_LIVE_UID", "other-uid", "live kube-system UID could not be matched"),
            ):
                with self.subTest(interface=interface, variable=variable):
                    original = self.env[variable]
                    self.env[variable] = value
                    try:
                        self.assert_refused(interface, "managed", message)
                    finally:
                        self.env[variable] = original

        for interface in ("just", "native"):
            with self.subTest(interface=interface):
                self.tofu_deadlines.unlink(missing_ok=True)
                result = self.plan(interface, "pilot-74", "managed")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    self.tofu_deadlines.read_text().splitlines(),
                    ["120s init", "60s state", "60s console", "180s plan", "60s show"],
                )
        self.assertEqual(len(list((self.state / "plans").glob("plan.*/REVIEW.md"))), 2)

    def test_failed_plan_keeps_diagnostics_without_successful_review(self):
        self.prepare_checkout("pilot-74")
        self.env["FIXTURE_PLAN_ERROR"] = "yes"
        for interface in ("just", "native"):
            with self.subTest(interface=interface):
                result = self.plan(interface, "pilot-74", "create")
                self.assertNotEqual(result.returncode, 0)
                self.assert_lock_released()
        self.assertTrue(self.plan_attempted.exists())
        plans = self.state / "plans"
        self.assertFalse(list(plans.glob("plan.*/REVIEW.md")))
        logs = sorted(plans.glob("plan.*/plan.log"))
        self.assertEqual([log.read_text() for log in logs], ["fixture plan failure\n"] * 2)

    def test_timed_out_plan_keeps_diagnostics_and_releases_the_lock(self):
        self.prepare_checkout("pilot-74")
        self.env["FIXTURE_PLAN_ERROR"] = "timeout"
        for interface in ("just", "native"):
            with self.subTest(interface=interface):
                result = self.plan(interface, "pilot-74", "create")
                self.assertIn(result.returncode, (124, 137), result.stderr)
                self.assert_lock_released()
        plans = self.state / "plans"
        self.assertFalse(list(plans.glob("plan.*/REVIEW.md")))
        self.assertFalse(list(plans.glob("plan.*/SHA256SUMS")))
        logs = sorted(plans.glob("plan.*/plan.log"))
        self.assertEqual(len(logs), 2)
        for log in logs:
            evidence = log.read_text()
            self.assertIn("fixture plan waiting", evidence)
            self.assertIn("sending signal KILL", evidence)


@unittest.skipUnless(JUST and os.geteuid() == 0, "needs pinned Just and Linux test UIDs")
class DelegationRefreshTests(unittest.TestCase):
    operator = 22601
    service = 22602
    target = "neutral/sandbox"
    digest = "a" * 64
    identity = {
        "version": 1,
        "target": target,
        "kubeSystemUid": "neutral-cluster-uid",
        "attemptDigest": digest,
    }
    execution = {
        "verdict": "exited-zero",
        "reason": "job-terminal",
        "observedAt": "2026-12-01T22:00:00Z",
    }
    projection = {
        "verdict": "verified",
        "reason": "projection-verified",
        "observedAt": "2026-12-01T22:00:01Z",
    }

    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="kr-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.root.chmod(0o755)
        self.checkout = self.root / "provider"
        self.checkout.mkdir()
        shutil.copyfile(REPO / "justfile", self.checkout / "justfile")
        shutil.copytree(REPO / REGISTERED_LIFECYCLE, self.checkout / REGISTERED_LIFECYCLE)
        self.registry = self.root / "private-registry"
        self.registry.mkdir(mode=0o700)
        self.tools = self.root / "tools"
        self.tools.mkdir()
        self.just = self.tools / "just"
        shutil.copyfile(JUST or "just", self.just)
        self.just.chmod(0o755)
        for tool in ("bash", "python3", "realpath", "timeout"):
            self.tools.joinpath(tool).symlink_to(shutil.which(tool) or "")
        handoff_root = self.root / "handoff"
        if os.environ.get("KIND_REFRESH_PROOF") == "isolated-run":
            handoff_root = Path("/run/registered-kind/delegation-refresh")
            self.target = f"neutral-{self.root.name.replace('_', '')}/sandbox"
            self.identity = {**self.identity, "target": self.target}
        self.handoff = handoff_root / self.target
        self.handoff.mkdir(parents=True, exist_ok=False)
        if handoff_root.is_relative_to(Path("/run")):
            self.addCleanup(shutil.rmtree, self.handoff.parent)
        if (REPO / DELEGATION_REFRESH).is_file():
            shutil.copytree(
                REPO / "scripts",
                self.checkout / "scripts",
                ignore=shutil.ignore_patterns("__pycache__"),
            )
            if not handoff_root.is_relative_to(Path("/run")):
                refresh = self.checkout / DELEGATION_REFRESH
                source = refresh.read_text(encoding="utf-8")
                refresh.write_text(
                    source.replace("/run/registered-kind/delegation-refresh", str(handoff_root)),
                    encoding="utf-8",
                )
        self.endpoint = self.root / "runtime" / "s"
        self.endpoint.parent.mkdir(mode=0o755)
        os.chown(self.endpoint.parent, self.service, self.operator)
        self.receipt = self.root / "receipt.json"
        self.current = self.handoff / "current.json"
        self.attempt = self.handoff / f"{self.digest}.json"
        self.publish(self.current, {k: v for k, v in self.identity.items() if k != "attemptDigest"})
        self.publish(
            self.attempt,
            {
                **self.identity,
                "operatorUid": self.operator,
                "serviceUid": self.service,
                "socket": str(self.endpoint),
                "receipt": str(self.receipt),
            },
        )

    def publish(self, path: Path, value: dict):
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(value), encoding="utf-8")
        os.chown(temporary, 0, self.operator)
        temporary.chmod(0o640)
        temporary.replace(path)

    def invoke(self, *, uid=None, digest=None, extra=()):
        user = self.operator if uid is None else uid
        registry = str(self.registry)
        # An empty supplementary group list drops all host group authority.
        return subprocess.run(
            [
                str(self.just),
                "kind",
                "delegation",
                self.target,
                "refresh",
                digest or self.digest,
                *extra,
            ],
            cwd=self.checkout,
            env={"PATH": str(self.tools), "HOME": str(self.root), "KIND_REGISTRATIONS": registry},
            user=user,
            group=self.operator,
            extra_groups=[],
            capture_output=True,
            encoding="utf-8",
            timeout=17,
            check=False,
        )

    def serve(self, reply, *, wait=None):
        context = multiprocessing.get_context("fork")
        events, outgoing = context.Pipe(duplex=False)
        self.addCleanup(events.close)

        def listen():
            os.setgroups([])
            os.setgid(self.operator)
            os.setuid(self.service)
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                listener.bind(str(self.endpoint))
                self.endpoint.chmod(0o660)
                listener.listen(1)
                listener.settimeout(16)
                outgoing.send("ready")
                conn, _ = listener.accept()
                with conn:
                    conn.settimeout(16)
                    _, caller_uid, _ = struct.unpack(
                        "3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
                    )
                    # Match the caller the same way a status endpoint must.
                    if caller_uid != self.operator:
                        outgoing.send((caller_uid, None))
                        return
                    with conn.makefile("rb") as request:
                        line = request.readline(8194)
                    if len(line) > 8193 or not line.endswith(b"\n"):
                        return
                    try:
                        payload = json.loads(line.decode("utf-8"))
                    except (ValueError, RecursionError):
                        return
                    outgoing.send((caller_uid, payload))
                    if (
                        not isinstance(payload, dict)
                        or payload.keys() != self.identity.keys() | {"budgetMs"}
                        or type(payload["version"]) is not int
                        or any(payload[key] != value for key, value in self.identity.items())
                        or type(payload["budgetMs"]) is not int
                        or not 0 < payload["budgetMs"] <= 14_000
                    ):
                        conn.sendall(b'{"version":1,"refusal":"binding-mismatch"}\n')
                        return
                    if wait is not None:
                        wait.wait(16)
                    if reply is not None:
                        conn.sendall(json.dumps(reply).encode() + b"\n")

        process = context.Process(target=listen, daemon=True)
        process.start()
        self.addCleanup(self.stop_service, process)
        outgoing.close()
        self.assertTrue(events.poll(3), "neutral refresh endpoint did not become ready")
        self.assertEqual(events.recv(), "ready")
        return events, process

    @staticmethod
    def stop_service(process):
        process.join(timeout=0.1)
        if process.is_alive():
            process.terminate()
            process.join(timeout=3)
        process.close()

    def receipt_for(self, **changes):
        self.publish(
            self.receipt,
            {
                **self.identity,
                "execution": self.execution,
                "projection": self.projection,
                "withdrawnAt": None,
                **changes,
            },
        )

    def live_reply(self, **changes):
        return {
            **self.identity,
            "execution": self.execution,
            "projection": self.projection,
            "custody": "recorded",
            **changes,
        }

    def assert_refused(self, result):
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")

    def call_endpoint_directly(self, uid, payload=None):
        return subprocess.run(
            [
                str(self.tools / "python3"),
                "-I",
                "-B",
                "-c",
                """
import socket
import sys

with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
    conn.settimeout(3)
    conn.connect(sys.argv[1])
    request = sys.stdin.buffer.read()
    if request:
        conn.sendall(request + b"\\n")
    with conn.makefile("rb") as response:
        sys.stdout.buffer.write(response.readline(8194))
""",
                str(self.endpoint),
            ],
            input="" if payload is None else json.dumps(payload),
            user=uid,
            group=self.operator,
            extra_groups=[],
            capture_output=True,
            encoding="utf-8",
            timeout=4,
            check=True,
        ).stdout

    def test_endpoint_refuses_unapproved_uid_with_socket_access(self):
        events, _ = self.serve(self.live_reply())
        unauthorized_uid = self.operator + 2
        self.assertEqual(self.call_endpoint_directly(unauthorized_uid), "")
        self.assertTrue(events.poll(2), "endpoint saw no kernel caller")
        self.assertEqual(events.recv(), (unauthorized_uid, None))

    def test_endpoint_refuses_wrong_binding_from_approved_uid(self):
        for changes in (
            {"target": "other/sandbox"},
            {"kubeSystemUid": "different-uid"},
            {"attemptDigest": "b" * 64},
        ):
            with self.subTest(changes=changes):
                events, service = self.serve(self.live_reply())
                request = {**self.identity, "budgetMs": 1000, **changes}
                try:
                    self.assertEqual(
                        json.loads(self.call_endpoint_directly(self.operator, request)),
                        {"version": 1, "refusal": "binding-mismatch"},
                    )
                    self.assertTrue(events.poll(2), "endpoint saw no binding request")
                    self.assertEqual(events.recv(), (self.operator, request))
                finally:
                    service.join(timeout=3)
                    self.endpoint.unlink()
                self.assertEqual(service.exitcode, 0)

    def test_refuses_missing_redirected_or_mismatched_handoff_and_wrong_operator(self):
        self.receipt_for()
        original = json.loads(self.attempt.read_text(encoding="utf-8"))
        self.assert_refused(self.invoke(uid=self.operator + 2))
        self.assert_refused(self.invoke(digest="b" * 64))
        self.assert_refused(self.invoke(extra=(str(self.receipt),)))

        self.attempt.unlink()
        self.assert_refused(self.invoke())
        redirected = self.handoff / "redirected.json"
        self.publish(redirected, original)
        self.attempt.symlink_to(redirected)
        self.assert_refused(self.invoke())
        self.attempt.unlink()

        for changes in (
            {"target": "other/sandbox"},
            {"kubeSystemUid": "different-uid"},
            {"attemptDigest": "b" * 64},
        ):
            with self.subTest(changes=changes):
                self.publish(self.attempt, {**original, **changes})
                self.assert_refused(self.invoke())
        self.publish(self.attempt, original)
        self.attempt.chmod(0o660)
        self.assert_refused(self.invoke())

    def test_unavailable_endpoint_leaves_only_matching_retained_execution_resolved(self):
        self.receipt_for()
        original = self.receipt.read_bytes()

        started = time.monotonic()
        result = self.invoke()
        self.assertLess(time.monotonic() - started, 15)
        self.assertEqual(result.returncode, 0, result.stderr)
        verdicts = json.loads(result.stdout)
        self.assertEqual(verdicts["execution"], self.execution)
        self.assertEqual(verdicts["projection"]["verdict"], "unresolved")
        self.assertEqual(verdicts["observation"], "unavailable")
        self.assertEqual(self.receipt.read_bytes(), original)

        self.receipt_for(attemptDigest="b" * 64)
        for missing in (False, True):
            with self.subTest(missing=missing):
                if missing:
                    self.receipt.unlink()
                result = self.invoke()
                self.assertEqual(result.returncode, 0, result.stderr)
                verdicts = json.loads(result.stdout)
                self.assertEqual(verdicts["execution"]["verdict"], "unresolved")
                self.assertEqual(verdicts["projection"]["verdict"], "unresolved")

    def test_verified_withdrawal_ends_live_observation(self):
        withdrawn = "2026-12-01T22:02:00Z"
        self.receipt_for(withdrawnAt=withdrawn)
        # A stale path must not be used once withdrawal has been verified.
        self.endpoint.symlink_to("/non-existent")
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        verdicts = json.loads(result.stdout)
        self.assertEqual(verdicts["execution"], self.execution)
        self.assertEqual(verdicts["projection"]["verdict"], "unresolved")
        self.assertEqual(verdicts["observation"], "withdrawn")
        self.assertEqual(verdicts["withdrawnAt"], withdrawn)

    def test_refuses_endpoint_mismatch_despite_matching_retained_execution(self):
        self.receipt_for()
        for changes in (
            {"kubeSystemUid": "replacement-cluster-uid"},
            {"attemptDigest": "b" * 64},
            {"execution": {**self.execution, "reason": "unrecognized-payload"}},
        ):
            with self.subTest(changes=changes):
                _, service = self.serve(self.live_reply(**changes))
                self.assert_refused(self.invoke())
                service.join(timeout=3)
                self.assertEqual(service.exitcode, 0)
                self.endpoint.unlink()

    def test_refuses_fallback_when_operations_invalidates_current_binding(self):
        self.receipt_for()
        self.current.unlink()
        self.assert_refused(self.invoke())

    def test_refuses_replaced_cluster_even_without_an_endpoint(self):
        self.receipt_for()
        current = json.loads(self.current.read_text(encoding="utf-8"))
        self.publish(self.current, {**current, "kubeSystemUid": "replacement-cluster-uid"})
        self.assert_refused(self.invoke())

    def test_refuses_cluster_replacement_during_a_live_refresh(self):
        current = json.loads(self.current.read_text(encoding="utf-8"))
        release = multiprocessing.get_context("fork").Event()
        events, _ = self.serve(self.live_reply(), wait=release)
        with ThreadPoolExecutor(max_workers=1) as executor:
            invocation = executor.submit(self.invoke)
            try:
                self.assertTrue(events.poll(3), "endpoint saw no approved caller")
                self.publish(self.current, {**current, "kubeSystemUid": "replacement-cluster-uid"})
            finally:
                release.set()
            self.assert_refused(invocation.result())

    def test_endpoint_lost_before_reply_uses_the_retained_execution(self):
        self.receipt_for()
        self.serve(None)

        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        verdicts = json.loads(result.stdout)
        self.assertEqual(verdicts["execution"], self.execution)
        self.assertEqual(verdicts["projection"]["verdict"], "unresolved")
        self.assertEqual(verdicts["observation"], "unavailable")

    def test_silent_endpoint_returns_retained_execution_within_the_refresh_budget(self):
        self.receipt_for()
        release = multiprocessing.get_context("fork").Event()
        self.serve(None, wait=release)
        started = time.monotonic()
        try:
            result = self.invoke()
        finally:
            release.set()
        self.assertLess(time.monotonic() - started, 15)
        self.assertEqual(result.returncode, 0, result.stderr)
        verdicts = json.loads(result.stdout)
        self.assertEqual(verdicts["execution"], self.execution)
        self.assertEqual(verdicts["projection"]["verdict"], "unresolved")

    def assert_live_refresh(self, reply):
        events, service = self.serve(reply)
        started = time.monotonic()
        result = self.invoke()
        self.assertLess(time.monotonic() - started, 15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        verdicts = json.loads(result.stdout)
        self.assertEqual(verdicts, {**reply, "observation": "live"})
        self.assertTrue(events.poll(2), "endpoint saw no approved caller")
        caller, request = events.recv()
        self.assertEqual(caller, self.operator)
        time_budget = request.pop("budgetMs")
        self.assertGreater(time_budget, 0)
        self.assertLess(time_budget, 15_000)
        self.assertEqual(request, self.identity)
        service.join(timeout=3)
        self.assertEqual(service.exitcode, 0)
        self.endpoint.unlink()

    def test_approved_restricted_caller_gets_separate_verdicts(self):
        self.assert_live_refresh(self.live_reply(custody="write-failed"))

    def test_approved_restricted_caller_retains_verified_running_execution(self):
        running = {
            "verdict": "in-progress",
            "reason": "job-running",
            "observedAt": "2026-12-01T22:00:00Z",
        }
        pending = {
            "verdict": "unresolved",
            "reason": "projection-pending",
            "observedAt": None,
        }
        self.receipt_for(execution=running, projection=pending)
        receipt = self.receipt.read_bytes()
        self.assert_live_refresh(self.live_reply(execution=running, projection=pending))

        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(result.stdout),
            {
                **self.identity,
                "execution": running,
                "projection": {
                    "verdict": "unresolved",
                    "reason": "endpoint-unavailable",
                    "observedAt": None,
                },
                "observation": "unavailable",
            },
        )
        self.assertEqual(self.receipt.read_bytes(), receipt)

        withdrawn = "2026-12-01T22:02:00Z"
        self.receipt_for(execution=running, projection=pending, withdrawnAt=withdrawn)
        receipt = self.receipt.read_bytes()
        # A stale path must not be used once withdrawal has been verified.
        self.endpoint.symlink_to("/non-existent")
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(result.stdout),
            {
                **self.identity,
                "execution": running,
                "projection": {
                    "verdict": "unresolved",
                    "reason": "observation-withdrawn",
                    "observedAt": None,
                },
                "observation": "withdrawn",
                "withdrawnAt": withdrawn,
            },
        )
        self.assertEqual(self.receipt.read_bytes(), receipt)


class RegisteredDeclarationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runbook = (REPO / "docs/registered-kind-targets.md").read_text(encoding="utf-8")
        cls.examples = {}
        for token in MarkdownIt().parse(runbook):
            if token.type == "fence" and token.info == "json":
                value = json.loads(token.content)
                if "profile" in value:
                    cls.examples[value["profile"]] = value

    def validate(self, source: str):
        return subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                str(REPO / REGISTERED_LIFECYCLE / "lib/validate_declaration.py"),
            ],
            input=source,
            capture_output=True,
            encoding="utf-8",
            timeout=10,
            check=False,
        )

    def test_examples_conform_to_the_published_schema_and_launcher_worker(self):
        schema = json.loads(
            (REPO / REGISTERED_LIFECYCLE / "declaration-v1.schema.json").read_bytes()
        )
        Draft202012Validator.check_schema(schema)
        self.assertEqual(
            self.examples.keys(),
            {"kind-baseline", "kind-perfeng-checkout", "kind-recovery-qualification"},
        )
        for profile, declaration in self.examples.items():
            with self.subTest(profile=profile):
                source = json.dumps(declaration)
                result = self.validate(source)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, source, ""))

    def invalid_declarations(self):
        baseline = self.examples["kind-baseline"]
        checkout = self.examples["kind-perfeng-checkout"]
        recovery = self.examples["kind-recovery-qualification"]
        audit = recovery["audit"]
        for declaration, changes in (
            (
                baseline,
                (
                    ({"profile": "unknown"}, "profile"),
                    ({"schemaVersion": 2}, "$"),
                    ({"$schema": "https://example.invalid/declaration"}, "$"),
                    ({"disposable": "true"}, "disposable"),
                    ({"clusterName": "Uppercase"}, "clusterName"),
                    ({"clusterName": "a" * 50}, "clusterName"),
                    ({"clusterName": "ends-with-"}, "clusterName"),
                    ({"providerPin": "../outside.json"}, "providerPin"),
                    ({"providerPin": 12}, "providerPin"),
                    ({"httpsPort": 18455}, "$"),
                ),
            ),
            (
                checkout,
                (
                    ({"disposable": False}, "disposable"),
                    ({"clusterName": "perfeng-local"}, "clusterName"),
                    ({"httpsPort": True}, "httpsPort"),
                    ({"httpsPort": 18455.5}, "httpsPort"),
                    ({"httpsPort": 10999}, "httpsPort"),
                    ({"httpsPort": 30000}, "httpsPort"),
                    ({"databaseCapability": 1}, "databaseCapability"),
                    ({"metadataAudit": "true"}, "metadataAudit"),
                    ({"clusterName": "wrong-audit-name", "metadataAudit": True}, "clusterName"),
                    (
                        {"clusterName": "perfeng-checkout-439", "databaseCapability": True},
                        "clusterName",
                    ),
                ),
            ),
            (
                recovery,
                (
                    ({"consumer": "a"}, "consumer"),
                    ({"consumer": "perfeng"}, "consumer"),
                    ({"httpsPort": 65536}, "httpsPort"),
                    ({"approvedTemplates": []}, "approvedTemplates"),
                    ({"approvedTemplates": ["example-a"] * 2}, "approvedTemplates"),
                    ({"approvedTemplates": ["provider-qualification-v1"]}, "approvedTemplates.0"),
                    ({"audit": audit | {"metadataUsers": []}}, "audit.metadataUsers"),
                    ({"audit": audit | {"metadataUsers": ["*"]}}, "audit.metadataUsers.0"),
                    (
                        {"audit": audit | {"metadataUsers": ["system:anonymous"]}},
                        "audit.metadataUsers.0",
                    ),
                    (
                        {"audit": audit | {"metadataUsers": ["reviewed-owner"]}},
                        "audit.metadataUsers",
                    ),
                    ({"audit": audit | {"namespace": "kube-public"}}, "audit.namespace"),
                    ({"audit": audit | {"additionalField": True}}, "audit"),
                    (
                        {
                            "audit": audit
                            | {
                                "delegationClosure": True,
                                "namespace": recovery["consumer"] + "-apps",
                            }
                        },
                        "audit.namespace",
                    ),
                    (
                        {
                            "audit": audit
                            | {
                                "metadataUsers": [
                                    *audit["metadataUsers"],
                                    f"system:serviceaccount:{audit['jobCreatorNamespace']}:neutral-creator",
                                ]
                            }
                        },
                        "audit.metadataUsers",
                    ),
                ),
            ),
        ):
            for change, field in changes:
                yield json.dumps(declaration | change), field
        yield (
            json.dumps({key: value for key, value in baseline.items() if key != "providerPin"}),
            "providerPin",
        )
        yield json.dumps(baseline) + "\n" + json.dumps(baseline), "$"
        yield "[ ]", "$"
        yield "", "$"
        yield '{"not-closed":', "$"

    def test_declaration_refusals_identify_the_field(self):
        for source, field in self.invalid_declarations():
            with self.subTest(source=source):
                result = self.validate(source)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "")
                self.assertIn(f"Invalid declaration at {field}:", result.stderr)


@unittest.skipUnless(JUST, "set KIND_TEST_JUST to the pinned Linux AMD64 just binary")
class RegisteredKindTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="kind-registration-fixture-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.registrations = self.root / "registrations"
        self.registrations.mkdir(mode=0o700)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        # The fixture calls Just by absolute path. Native commands see only the
        # fixture tools and these system utilities, even if the host has Just.
        for tool in REGISTERED_TOOLS:
            executable = shutil.which(tool, path=os.defpath)
            self.assertIsNotNone(executable, f"Missing required fixture tool {tool}")
            (self.bin / tool).symlink_to(executable or "")
        self.home = self.root / "home"
        self.home.mkdir(mode=0o700)
        self.config = self.root / "opentofu.tfrc"
        self.config.touch(mode=0o600)
        self.mirror = self.root / 'provider "mirror"'
        self.mirror.mkdir(mode=0o700)
        self.env = {
            "HOME": str(self.home),
            "PATH": str(self.bin),
            "GIT_CONFIG_NOSYSTEM": "1",
            "KIND_REGISTRATIONS": str(self.registrations),
            "KIND_TOFU_CONFIG": str(self.config),
            "KIND_PROVIDER_MIRROR": str(self.mirror),
            "TF_CLI_CONFIG_FILE": str(self.config),
            "TF_CLI_ARGS": "would redirect tofu",
            "TF_LOG": "TRACE",
            "TF_VAR_cluster_name": "unexpected-cluster",
        }
        self.write_tool(
            "docker",
            """#!/bin/bash
set -eu
[[ $1 == --host && $2 == unix:///fixture/* ]]
case "$3 $4" in
  'info --format')
    [[ $5 == '{{.ID}}' ]]
    if [[ -f "$0.id" ]]; then cat "$0.id"; else printf '%s\\n' fixture-daemon; fi ;;
  'ps -a')
    [[ $5 == --filter && $7 == --format && $8 == '{{.Names}}' ]]
    if [[ -f "$0.containers" ]]; then
      while read -r name cluster_label; do
        case "$6" in
          label=io.x-k8s.kind.cluster=*) [[ "$cluster_label" == "${6##*=}" ]] || continue ;;
          name=*) [[ /$name =~ ${6#name=} ]] || continue ;;
          *) exit 99 ;;
        esac
        printf '%s\\n' "$name"
      done < "$0.containers"
    fi ;;
  *) exit 99 ;;
esac
""",
        )
        self.write_tool("tofu", REGISTERED_TOFU)
        self.write_tool("kind", REGISTERED_KIND)
        self.write_tool("kubectl", REGISTERED_KUBECTL)
        self.write_tool(
            "mv",
            """#!/bin/bash
set -eu
if [[ ${4:-} == */retired-registration.json && -f "$0.fail-retirement" ]]; then exit 1; fi
exec /usr/bin/mv "$@"
""",
        )
        self.provider = self.root / "provider checkout"
        self.provider.mkdir()
        self.git(self.provider, "init", "-q")
        for path in (
            Path("justfile"),
            PERFENG_CHECKOUT / "database.json",
            Path("clusters/local-kind/isolated-network-local/database/releases.json"),
            Path("clusters/local-kind/isolated-network-local/releases.json"),
            Path("scripts/capabilities/database/pins.py"),
            *(
                module / name
                for module in (BASELINE, QUALIFICATION, PERFENG_CHECKOUT)
                for name in ("main.tf", ".terraform.lock.hcl")
            ),
        ):
            destination = self.provider / path
            destination.parent.mkdir(exist_ok=True, parents=True)
            shutil.copy2(REPO / path, destination)
        shutil.copytree(REPO / REGISTERED_LIFECYCLE, self.provider / REGISTERED_LIFECYCLE)
        shutil.copytree(
            REPO / BASELINE / "addons/argocd",
            self.provider / BASELINE / "addons/argocd",
        )
        self.provider_revision = self.commit(self.provider)
        (self.provider / ".git/info/exclude").write_text(".venv\n", encoding="utf-8")
        (self.provider / ".venv").symlink_to(sys.prefix, target_is_directory=True)

    def write_tool(self, name: str, body: str):
        executable = self.bin / name
        if executable.is_symlink():
            executable.unlink()
        executable.write_text(body, encoding="utf-8")
        executable.chmod(0o700)

    def command(self, *args: str, cwd: Path = REPO):
        return subprocess.run(
            args,
            cwd=cwd,
            env=self.env,
            capture_output=True,
            encoding="utf-8",
            timeout=20,
            check=False,
        )

    def git(self, directory: Path, *args: str):
        result = self.command("git", "-C", str(directory), *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def write_json(self, path: Path, value: dict):
        path.write_text(json.dumps(value), encoding="utf-8")
        path.chmod(0o600)

    def commit(self, directory: Path):
        self.git(directory, "add", ".")
        self.git(
            directory,
            "-c",
            "user.email=fixture@example.invalid",
            "-c",
            "user.name=Fixture",
            "commit",
            "-m",
            "Review fixture",
        )
        return self.git(directory, "rev-parse", "HEAD")

    def use_qualified_provider_pin(self):
        self.reviewed = self.root / "reviewed pre-extraction checkout"
        self.reviewed.mkdir()
        self.git(self.reviewed, "init", "-q")
        self.fetch_reviewed_revision(
            self.reviewed, "KIND_TEST_PRE_EXTRACTION_CHECKOUT", PRE_EXTRACTION_REVISION
        )
        self.git(self.reviewed, "checkout", "--quiet", "--detach", PRE_EXTRACTION_REVISION)
        for checkout in (self.provider, self.reviewed):
            self.fetch_reviewed_revision(
                checkout, "KIND_TEST_QUALIFIED_CHECKOUT", QUALIFIED_PROVIDER_REVISION
            )
        self.provider_revision = QUALIFIED_PROVIDER_REVISION

    def fetch_reviewed_revision(self, checkout: Path, environment_variable: str, revision: str):
        # Fetch real Git objects from the staged local fixture. The pin in the
        # environment declaration must resolve exactly in either checkout.
        source = Path(os.environ.get(environment_variable, str(REPO))).resolve(strict=True)
        self.git(
            checkout, "fetch", "--depth=1", "--update-shallow", "--no-tags", str(source), revision
        )

    def prepare_target(self, owner: str, cluster: str, *, environment_name: str | None = None):
        directory = self.root / (environment_name or f"{owner} environment")
        directory.mkdir()
        self.git(directory, "init", "-q")
        declaration = directory / "targets" / "sandbox.json"
        pin = directory / "deployments" / "infrastructure.json"
        for path in (declaration, pin):
            path.parent.mkdir()
        self.write_json(
            declaration,
            {
                "profile": "kind-baseline",
                "clusterName": cluster,
                "disposable": True,
                "providerPin": "deployments/infrastructure.json",
            },
        )
        self.write_json(
            pin,
            {
                "schemaVersion": 1,
                "source": {
                    "repository": "https://github.com/stanimirivanov/k8s-infrastructure.git",
                    "revision": self.provider_revision,
                },
                "compatibility": {"retainedProfile": "fixture-only"},
            },
        )
        self.commit(directory)

        target = f"{owner}/sandbox"
        private = self.root / f"{owner} private"
        private.mkdir(mode=0o700)
        candidate = private / "candidate.json"
        self.write_json(
            candidate,
            {
                "target": target,
                "declaration": "targets/sandbox.json",
                "dockerHost": "unix:///fixture/docker.sock",
                "state": str(private / "cluster.tfstate"),
                "lock": str(private / "operation.lock"),
                "kubeconfig": str(private / "kubeconfig"),
            },
        )
        return target, directory, candidate

    def register(self, interface: str, target: str, directory: Path, candidate: Path):
        return self.operation(interface, "register", target, str(directory), str(candidate))

    def plan(self, interface: str, target: str, directory: Path):
        return self.operation(interface, "plan", target, str(directory))

    def approved_plan(self, interface: str, target: str, directory: Path, candidate: Path):
        result = self.register(interface, target, directory, candidate)
        self.assertEqual(result.returncode, 0, result.stderr)
        registration = Path(result.stdout.strip())
        result = self.plan(interface, target, directory)
        self.assertEqual(result.returncode, 0, result.stderr)
        plan = Path(result.stdout.strip()).with_name("saved.tfplan")
        return registration, plan

    def apply(self, interface: str, target: str, plan: Path, digest: str | None = None):
        return self.operation(
            interface,
            "apply",
            target,
            str(plan),
            digest or hashlib.sha256(plan.read_bytes()).hexdigest(),
            "Fixture Approver",
            "2026-11-28T12:32:22Z",
        )

    def destroy(self, interface: str, target: str, plan: Path, digest: str | None = None):
        return self.operation(
            interface,
            "destroy",
            target,
            str(plan),
            digest or hashlib.sha256(plan.read_bytes()).hexdigest(),
            "Fixture Destroy Approver",
            "2026-11-28T12:45:00Z",
        )

    def operation(self, interface: str, *args: str, provider_checkout: Path | None = None):
        if interface == "just":
            return self.command(JUST or "just", *args, cwd=self.provider)
        if interface == "reviewed":
            return self.command(JUST or "just", *args, cwd=self.reviewed)
        return self.command(
            "bash",
            str((provider_checkout or self.provider) / REGISTERED_LAUNCHER),
            *args,
            cwd=self.root,
        )

    def test_discovers_grouped_recipes_without_invoking_lifecycle_tools(self):
        for tool in ("docker", "git", "jq", "kind", "kubectl", "tofu"):
            self.write_tool(
                tool,
                '#!/bin/bash\nprintf "%s\\n" "$0" >> "${0%/*}/unexpected-discovery-tool"\nexit 99\n',
            )

        bare = self.command(JUST or "just", cwd=self.provider)
        listed = self.command(JUST or "just", "--list", "kind", cwd=self.provider)

        self.assertEqual(bare.returncode, 0, bare.stderr)
        self.assertEqual(bare.stderr, "")
        self.assertRegex(bare.stdout, r"(?m)^\s+kind \.\.\.")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual(listed.stderr, "")
        groups = {}
        group = ""
        for line in listed.stdout.splitlines()[1:]:
            entry = line.strip()
            if entry.startswith("[") and entry.endswith("]"):
                group = entry[1:-1]
            elif entry and not entry.startswith("#"):
                groups.setdefault(group, set()).add(entry.split()[0])
        self.assertEqual(
            groups,
            {
                "Registration and planning": {"register", "plan"},
                "Provisioning and recovery": {"apply", "verify"},
                "Argo CD": {"bootstrap"},
                "Qualification evidence": {"qualify-baseline", "collect-audit"},
                "Delegation": {"delegation"},
                "Teardown": {"plan-destroy", "destroy"},
            },
        )
        self.assertFalse((self.bin / "unexpected-discovery-tool").exists())
        self.assertEqual(list(self.registrations.iterdir()), [])

    def test_root_aliases_forward_lifecycle_arguments_and_results(self):
        self.assert_just_lifecycle()

    def applied_delegation_target(
        self, source: str | None = None, *, environment_name: str | None = None
    ):
        shutil.copytree(
            REPO / "scripts",
            self.provider / "scripts",
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        (self.provider / ".gitignore").write_text("/.venv/\n")
        for name in (
            ".python-version",
            "pyproject.toml",
            "uv.lock",
            "clusters/local-kind/isolated-network-local/database/releases.json",
        ):
            destination = self.provider / name
            destination.parent.mkdir(exist_ok=True, parents=True)
            shutil.copy2(REPO / name, destination)
        if source is not None:
            (self.provider / DELEGATION_CLI).write_text(source)
        self.provider_revision = self.commit(self.provider)
        target, environment, candidate = self.prepare_target(
            "demo", "demo-sandbox", environment_name=environment_name
        )
        registration, plan = self.approved_plan("bash", target, environment, candidate)
        applied = self.apply("bash", target, plan)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        return registration, ("delegation", target, str(environment), "health", "demo")

    def test_delegation_refresh_refuses_without_entering_the_private_lifecycle(self):
        for tool in ("docker", "git", "kind", "kubectl", "tofu", "uv", "sudo", "systemctl"):
            self.write_tool(
                tool,
                '#!/bin/bash\nprintf "%s\\n" "$0" >> "${0%/*}/unexpected-refresh-tool"\nexit 99\n',
            )

        refresh = self.provider / DELEGATION_REFRESH
        refresh.parent.mkdir(parents=True)
        source = (REPO / DELEGATION_REFRESH).read_text(encoding="utf-8")
        refresh.write_text(
            source.replace(
                "/run/registered-kind/delegation-refresh", str(self.root / "missing-handoff")
            ),
            encoding="utf-8",
        )
        self.env.pop("KIND_REGISTRATIONS")
        self.env.pop("KIND_PROVIDER_MIRROR")
        for interface, arguments, message in (
            (
                "just",
                ("kind", "delegation", "demo/sandbox", "refresh", "a" * 64),
                "Operations refresh handoff",
            ),
            ("bash", ("delegation", "demo/sandbox", "refresh"), "reviewed attempt SHA256"),
            (
                "bash",
                ("delegation", "demo/sandbox", "refresh", "a" * 64, "/redirected"),
                "reviewed attempt SHA256",
            ),
        ):
            with self.subTest(interface=interface, arguments=arguments):
                result = self.operation(interface, *arguments)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertIn(message, result.stderr)
        self.assertFalse((self.bin / "unexpected-refresh-tool").exists())

    def test_delegation_preserves_watchdog_and_dependency_exit_status(self):
        _, arguments = self.applied_delegation_target()
        self.write_tool(
            "timeout",
            """#!/bin/bash
set -eu
if [[ ${2:-} == 620s && -e "$0.delegation-exit" ]]; then
  read -r status < "$0.delegation-exit"
  exit "$status"
fi
exec /usr/bin/timeout "$@"
""",
        )
        self.write_tool(
            "uv",
            """#!/bin/bash
set -eu
if [[ $1 == --no-config ]]; then shift; fi
if [[ $1 == lock ]]; then exit 0; fi
exit 37
""",
        )

        dependency = self.operation("bash", *arguments)
        self.assertEqual(dependency.returncode, 37, dependency.stderr)
        self.assertIn("did not complete", dependency.stderr)
        self.assertEqual(dependency.stdout, "")
        for status in (124, 137):
            with self.subTest(status=status):
                (self.bin / "timeout.delegation-exit").write_text(f"{status}\n")
                timed_out = self.operation("bash", *arguments)
                self.assertEqual(timed_out.returncode, status, timed_out.stderr)
                self.assertIn("watchdog", timed_out.stderr)
                self.assertEqual(timed_out.stdout, "")

    def test_delegation_qualification_watchdog_allows_receipt_publication(self):
        _, arguments = self.applied_delegation_target()
        self.write_tool(
            "timeout",
            """#!/bin/bash
set -eu
if [[ $1 == --kill-after=5s && " $* " == *" UV_PROJECT_ENVIRONMENT="* ]]; then
  printf '%s\\n' "$2" > "$0.delegation-bound"
fi
exec /usr/bin/timeout "$@"
""",
        )
        self.write_tool(
            "uv",
            """#!/bin/bash
set -eu
if [[ $1 == --no-config ]]; then shift; fi
if [[ $1 == sync ]]; then exit 0; fi
printf '{"outcome":"qualified"}\\n'
""",
        )

        result = self.operation("bash", *arguments[:3], "qualify", "qual-demo")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"outcome": "qualified"})
        self.assertEqual((self.bin / "timeout.delegation-bound").read_text().strip(), "940s")

    def test_gated_handoff_checks_cutoff_and_releases_the_target_lock_before_publication(self):
        registration, arguments = self.applied_delegation_target()
        record = json.loads(registration.read_text())
        self.write_tool(
            "uv",
            """#!/bin/bash
set -eu
if [[ $1 == --no-config ]]; then shift; fi
if [[ $1 == sync ]]; then exit 0; fi
read -r cutoff < "$0.cutoff"
printf '{"outcome":"configured","launchGate":{"handoffReady":true,"cutoff":"%s"}}\n' "$cutoff"
""",
        )
        self.write_tool(
            "cat",
            """#!/bin/bash
set -eu
if [[ ${*: -1} == */delegation.json ]]; then
  flock -n "$0.target-lock" true
fi
exec /usr/bin/cat "$@"
""",
        )
        (self.bin / "cat.target-lock").symlink_to(record["lock"])
        execute = (*arguments[:3], "configure", arguments[-1])
        cutoff_path = self.bin / "uv.cutoff"
        cutoff_path.write_text("2000-01-01T00:00:00Z\n", encoding="utf-8")
        expired = self.operation("bash", *execute)
        self.assertNotEqual(expired.returncode, 0)
        self.assertIn("cutoff passed before handoff", expired.stderr)
        self.assertEqual(expired.stdout, "")
        cutoff_path.write_text("2099-01-01T00:00:00Z\n", encoding="utf-8")
        ready = self.operation("bash", *execute)
        self.assertEqual(ready.returncode, 0, ready.stderr)
        self.assertTrue(json.loads(ready.stdout)["launchGate"]["handoffReady"])

    def test_delegation_executes_reviewed_source_when_the_checkout_changes_after_admission(self):
        # Use a local module that performs no Kubernetes operations. The drift is
        # introduced by the dependency launcher after the clean-HEAD check.
        _, arguments = self.applied_delegation_target(
            """def registered_main(*args):
    print('{"source":"reviewed"}')
    return 0
"""
        )
        source = self.provider / DELEGATION_CLI
        (self.bin / "uv.mutable-source").symlink_to(source)
        self.write_tool(
            "uv",
            """#!/bin/bash
set -eu
if [[ $1 == --no-config ]]; then shift; fi
if [[ $1 == sync ]]; then
  cat > "$0.mutable-source" <<'PYTHON'
def registered_main(*args):
    print('{"source":"unreviewed"}')
    return 0
PYTHON
  exit 0
fi
while [[ $1 != */.venv/bin/python ]]; do shift; done
exec "$@"
""",
        )
        attributes = self.provider / ".git/info/attributes"
        attributes.write_text(f"{DELEGATION_CLI} export-ignore\n")
        refused = self.operation("bash", *arguments)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("differ from the reviewed Git inputs", refused.stderr)
        self.assertIn("reviewed", source.read_text())
        self.assertNotIn("unreviewed", source.read_text())
        attributes.unlink()

        result = self.operation("bash", *arguments)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"source": "reviewed"})
        self.assertIn("unreviewed", source.read_text())

    def test_delegation_requires_the_registered_uid_and_runs_under_the_target_lock(self):
        registration, arguments = self.applied_delegation_target(environment_name="refresh")
        record = json.loads(registration.read_text())
        self.write_tool(
            "uv",
            """#!/bin/bash
set -eu
[[ ! -v KUBECONFIG && ! -v PYTHONPATH ]]
if [[ $1 == --no-config ]]; then shift; fi
if [[ $1 == lock ]]; then exit 0; fi
if [[ $1 == sync ]]; then
  [[ "$*" == 'sync --check --locked --offline --no-install-project' ]] || exit 99
  if [[ -e "$0.stale" ]]; then exit 41; fi
  exit 0
fi
[[ "$@" == *"--locked --offline"* ]]
[[ ${*: -2:1} == fixture-kube-system-uid ]]
if flock -n "$0.target-lock" true; then exit 99; fi
printf '{"outcome":"observed"}\n'
printf 'invoked\n' >> "$0.called"
""",
        )
        (self.bin / "uv.target-lock").symlink_to(record["lock"])
        (self.bin / "kubectl.uid").write_text("wrong-cluster\n")
        refused = self.operation("bash", *arguments)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("live kube-system UID differs", refused.stderr)
        self.assertFalse((self.bin / "uv.called").exists())

        (self.bin / "kubectl.uid").unlink()
        (self.bin / "uv.stale").touch()
        refused = self.operation("bash", *arguments)
        self.assertEqual(refused.returncode, 41, refused.stderr)
        self.assertFalse((self.bin / "uv.called").exists())
        (self.bin / "uv.stale").unlink()
        for interface in ("bash", "just"):
            with self.subTest(interface=interface):
                command = ("kind", *arguments) if interface == "just" else arguments
                result = self.operation(interface, *command)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), {"outcome": "observed"})

        relative = (*arguments[:2], "refresh", *arguments[3:])
        operation_file = self.root / "reviewed attempt with spaces.json"
        self.write_json(operation_file, {})
        for args in (relative, (*relative, str(operation_file))):
            result = self.command(
                JUST or "just",
                "--justfile",
                str(self.provider / "justfile"),
                "--working-directory",
                str(self.root),
                "kind",
                *args,
                cwd=self.root,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), {"outcome": "observed"})

    def test_namespaced_recipes_forward_lifecycle_arguments_and_results(self):
        self.assert_just_lifecycle("kind")

    def test_direct_help_needs_no_target_or_lifecycle_tools(self):
        tools = self.root / "help tools"
        tools.mkdir()
        (tools / "cat").symlink_to(self.bin / "cat")
        self.env = {"PATH": str(tools)}

        help_text = []
        for flag in ("-h", "--help"):
            with self.subTest(flag=flag):
                result = self.command(
                    "/bin/bash", str(self.provider / REGISTERED_LAUNCHER), flag, cwd=self.root
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                self.assertIn("Usage:", result.stdout)
                for verb in (
                    "register",
                    "plan",
                    "apply",
                    "verify",
                    "bootstrap",
                    "plan-destroy",
                    "destroy",
                ):
                    self.assertRegex(result.stdout, rf"(?m)^\s+{verb} TARGET\b")
                help_text.append(result.stdout)

        self.assertEqual(len(set(help_text)), 1)
        self.assertEqual(list(self.registrations.iterdir()), [])

    def test_direct_launcher_uses_caller_paths_without_just(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        self.assertIsNone(shutil.which("just", path=self.env["PATH"]))
        result = self.command(
            "bash",
            str(self.provider / REGISTERED_LAUNCHER),
            "register",
            target,
            os.path.relpath(environment, self.root),
            str(candidate),
            cwd=self.root,
        )

        registration = self.registrations / f"{target}.json"
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f"{registration}\n")
        self.assertEqual(json.loads(registration.read_bytes())["environment"], str(environment))

    def test_register_resolves_relative_environment_from_explicit_working_directory(self):
        working_directory = self.provider / "nested operator directory"
        working_directory.mkdir()
        for owner, prefix in (("stargazer", ()), ("second-owner", ("kind",))):
            with self.subTest(prefix=prefix):
                target, environment, candidate = self.prepare_target(owner, f"{owner}-sandbox")
                result = self.command(
                    JUST or "just",
                    "--justfile",
                    str(self.provider / "justfile"),
                    "--working-directory",
                    str(working_directory),
                    *prefix,
                    "register",
                    target,
                    os.path.relpath(environment, working_directory),
                    str(candidate),
                    cwd=self.root,
                )

                registration = self.registrations / f"{target}.json"
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, f"{registration}\n")
                self.assertEqual(
                    json.loads(registration.read_bytes())["environment"], str(environment)
                )

    def test_register_preserves_just_working_directory_after_bash_startup(self):
        self.use_qualified_provider_pin()
        startup_directory = self.root / "bash startup" / "nested"
        startup_directory.mkdir(parents=True)
        startup = startup_directory / "bash.env"
        startup.write_text('cd -- "${BASH_SOURCE[0]%/*}"\n', encoding="utf-8")
        self.env["BASH_ENV"] = str(startup)

        for owner, interface, checkout in (
            ("pre-extraction", "reviewed", self.reviewed),
            ("shared-launcher", "just", self.provider),
        ):
            with self.subTest(interface=interface):
                target, environment, candidate = self.prepare_target(owner, f"{owner}-sandbox")
                result = self.operation(
                    interface,
                    "register",
                    target,
                    os.path.relpath(environment, checkout),
                    str(candidate),
                )

                registration = self.registrations / f"{target}.json"
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, f"{registration}\n")
                self.assertEqual(
                    json.loads(registration.read_bytes())["environment"], str(environment)
                )

    def assert_just_lifecycle(self, *prefix: str):
        caller = self.provider / "nested operator directory"
        caller.mkdir()
        registry = self.root / "private registrations"
        registry.mkdir(mode=0o700)
        self.env["KIND_REGISTRATIONS"] = str(registry)
        approver = 'Reviewers\' "Operations" team'
        approval_utc = "2026-11-28T12:32:22Z"
        verified = "Repeat plan reports zero changes.\n"

        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        checkout = os.path.relpath(environment, self.provider)

        def invoke(*args: str):
            return self.command(JUST or "just", *prefix, *args, cwd=caller)

        def success(*args: str):
            result = invoke(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            return result.stdout

        registration = registry / f"{target}.json"
        self.assertEqual(success("register", target, checkout, str(candidate)), f"{registration}\n")
        review = Path(success("plan", target, checkout).strip())
        self.assertEqual(review.name, "REVIEW.md")
        self.assertEqual(review.parent.parent, registry / ".plans" / target)
        plan = review.with_name("saved.tfplan")
        digest = hashlib.sha256(plan.read_bytes()).hexdigest()
        self.assertEqual(
            success("apply", target, str(plan), digest, approver, approval_utc), verified
        )
        self.assertEqual(success("verify", target, str(plan)), verified)

        repeat_exit = self.bin / "tofu.repeat-exit"
        repeat_exit.write_text("2\n", encoding="utf-8")
        failed = invoke("verify", target, str(plan))
        repeat_exit.unlink()
        self.assertEqual(failed.returncode, 2, failed.stderr)
        self.assertEqual(failed.stdout, "")
        self.assertIn("Repeat plan exited 2", failed.stderr)

        bootstrapped = Path(success("bootstrap", target, checkout).strip())
        self.assertEqual(bootstrapped.name, "bootstrapped.json")
        self.assertEqual(bootstrapped.parent.parent, review.parent.parent)
        self.assertEqual(json.loads(bootstrapped.read_bytes())["target"], target)

        destroy_review = Path(success("plan-destroy", target, checkout).strip())
        self.assertEqual(destroy_review.name, "REVIEW.md")
        self.assertEqual(destroy_review.parent.parent, review.parent.parent)
        destroy_plan = destroy_review.with_name("saved.tfplan")
        destroy_digest = hashlib.sha256(destroy_plan.read_bytes()).hexdigest()
        retired = destroy_review.with_name("retired-registration.json")
        self.assertEqual(
            success("destroy", target, str(destroy_plan), destroy_digest, approver, approval_utc),
            f"{retired}\n",
        )
        self.assertTrue(retired.exists())
        self.assertFalse(registration.exists())

        for receipt, expected_plan, expected_digest in (
            (review.with_name("verified.json"), plan, digest),
            (destroy_review.with_name("destroy-verified.json"), destroy_plan, destroy_digest),
        ):
            proof = json.loads(receipt.read_bytes())
            self.assertEqual(proof["plan"], str(expected_plan))
            self.assertEqual(proof["planSha256"], expected_digest)
            self.assertEqual(proof["approver"], approver)
            self.assertEqual(proof["approvalUtc"], approval_utc)

    def test_bootstrap_twice_uses_the_reviewed_overlay_and_records_exact_bytes(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        _, plan = self.approved_plan("just", target, environment, candidate)
        result = self.apply("native", target, plan)
        self.assertEqual(result.returncode, 0, result.stderr)
        namespace = self.provider / BASELINE / "addons/argocd/namespace.yaml"
        expected = namespace.read_bytes()
        namespace.write_text("unreviewed overlay change\n", encoding="utf-8")

        evidence_paths = set()
        for interface in ("just", "native"):
            with self.subTest(interface=interface):
                result = self.operation(interface, "bootstrap", target, str(environment))
                self.assertEqual(result.returncode, 0, result.stderr)
                evidence = Path(result.stdout.strip())
                evidence_paths.add(evidence)
                self.assertEqual(evidence.stat().st_mode & 0o777, 0o600)
                proof = json.loads(evidence.read_text(encoding="utf-8"))
                self.assertEqual(proof["target"], target)
                self.assertEqual(proof["providerRevision"], self.provider_revision)
                self.assertEqual(proof["kubeSystemUid"], "fixture-kube-system-uid")
                self.assertEqual(proof["manifestSha256"], hashlib.sha256(expected).hexdigest())
                self.assertEqual((self.bin / "kubectl.apply-manifest").read_bytes(), expected)
                self.assertEqual((self.bin / "kubectl.diff-manifest").read_bytes(), expected)
                self.assertEqual((self.bin / "kubectl.preflight-manifest").read_bytes(), expected)
                self.assertEqual((evidence.parent / "diff.log").read_bytes(), b"")
                self.assertIn("rollouts passed", (evidence.parent / "rollout.log").read_text())
        self.assertEqual(len(evidence_paths), 2)

    def test_bootstrap_refuses_wrong_uid_foreign_namespace_and_changed_manifest_before_apply(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        _, plan = self.approved_plan("native", target, environment, candidate)
        result = self.apply("just", target, plan)
        self.assertEqual(result.returncode, 0, result.stderr)
        for marker, value, diagnosis in (
            ("uid", "different-uid\n", "UID differs"),
            ("argocd-owner", "argocd argocd other-owner other-project\n", "ownership labels"),
            ("change-manifest", "", "differs from its recorded SHA-256"),
            ("rewrite-before-apply", "", "differs from its recorded SHA-256"),
        ):
            with self.subTest(marker=marker):
                for interface in ("just", "native"):
                    fixture = self.bin / f"kubectl.{marker}"
                    fixture.write_text(value, encoding="utf-8")
                    result = self.operation(interface, "bootstrap", target, str(environment))
                    fixture.unlink()
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(diagnosis, result.stderr)
                    self.assertFalse((self.bin / "kubectl.apply-manifest").exists())
        self.assertFalse(list(plan.parent.parent.glob("bootstrap.*/bootstrapped.json")))

    def test_bootstrap_refuses_an_unowned_rendered_cluster_resource_before_apply(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        _, plan = self.approved_plan("native", target, environment, candidate)
        result = self.apply("just", target, plan)
        self.assertEqual(result.returncode, 0, result.stderr)
        cluster_role = "---\napiVersion: rbac.authorization.k8s.io/v1\nkind: ClusterRole\nmetadata:\n  name: argocd-server\n"
        (self.bin / "kubectl.cluster-resource").write_text(cluster_role, encoding="utf-8")
        for interface in ("just", "native"):
            with self.subTest(interface=interface):
                (self.bin / "kubectl.existing-owner").write_text(
                    "registered-kind-argocd\n<none>\n", encoding="utf-8"
                )
                result = self.operation(interface, "bootstrap", target, str(environment))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(
                    "An existing Argo CD object lacks the registered baseline ownership label",
                    result.stderr,
                )
                self.assertIn(cluster_role, (self.bin / "kubectl.preflight-manifest").read_text())
                self.assertFalse((self.bin / "kubectl.apply-manifest").exists())
        self.assertFalse(list(plan.parent.parent.glob("bootstrap.*/bootstrapped.json")))

    def test_bootstrap_requires_rollouts_empty_diff_and_final_uid_before_recording_success(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        _, plan = self.approved_plan("just", target, environment, candidate)
        result = self.apply("native", target, plan)
        self.assertEqual(result.returncode, 0, result.stderr)
        for marker, diagnosis in (
            ("rollout-error", "expected Argo CD rollout failed"),
            ("diff-changes", "server-side diff is not empty"),
            ("change-final-uid", "UID differs"),
        ):
            with self.subTest(marker=marker):
                for interface in ("just", "native"):
                    fixture = self.bin / f"kubectl.{marker}"
                    fixture.touch()
                    result = self.operation(interface, "bootstrap", target, str(environment))
                    fixture.unlink()
                    (self.bin / "kubectl.uid").unlink(missing_ok=True)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(diagnosis, result.stderr)
                    self.assertTrue((self.bin / "kubectl.apply-manifest").exists())
        self.assertFalse(list(plan.parent.parent.glob("bootstrap.*/bootstrapped.json")))

    def test_bootstrap_refuses_a_matching_rewrite_after_apply_before_diff(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        _, plan = self.approved_plan("native", target, environment, candidate)
        result = self.apply("native", target, plan)
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.bin / "kubectl.rewrite-before-diff").touch()
        for interface in ("just", "native"):
            with self.subTest(interface=interface):
                applied_manifest = self.bin / "kubectl.apply-manifest"
                applied_manifest.unlink(missing_ok=True)
                result = self.operation(interface, "bootstrap", target, str(environment))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("differs from its recorded SHA-256", result.stderr)
                self.assertTrue(applied_manifest.is_file())
                self.assertFalse((self.bin / "kubectl.diff-manifest").exists())
        self.assertFalse(list(plan.parent.parent.glob("bootstrap.*/bootstrapped.json")))

    def test_cross_interface_destroy_retires_registration_only_after_verified_removal(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        registration, create = self.approved_plan("native", target, environment, candidate)
        applied = self.apply("just", target, create)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        state = candidate.with_name("cluster.tfstate")
        prior = state.read_bytes()
        observed = self.bin / "docker.containers"
        observed.write_text("stargazer-sandbox-worker stargazer-sandbox\n", encoding="utf-8")

        planned = self.operation("native", "plan-destroy", target, str(environment))
        self.assertEqual(planned.returncode, 0, planned.stderr)
        review = Path(planned.stdout.strip())
        plan = review.with_name("saved.tfplan")
        self.assertNotEqual(plan.parent, create.parent)
        self.assertIn("Intent destroy", review.read_text(encoding="utf-8"))
        self.assertIn("kind_cluster.baseline", review.with_name("plan.txt").read_text())
        self.assertEqual(state.read_bytes(), prior)
        self.assertTrue(registration.exists())
        self.assertFalse(zipfile.is_zipfile(plan))

        marker = self.bin / "tofu.leave-nodes"
        marker.touch()
        stopped = self.destroy("just", target, plan)
        self.assertNotEqual(stopped.returncode, 0)
        self.assertIn("nodes remain", stopped.stderr)
        self.assertTrue(registration.exists())
        self.assertFalse(review.with_name("retired-registration.json").exists())
        marker.unlink()
        observed.unlink()

        result = self.destroy("native", target, plan)
        self.assertEqual(result.returncode, 0, result.stderr)
        retired = Path(result.stdout.strip())
        self.assertEqual(retired, review.with_name("retired-registration.json"))
        self.assertEqual(retired.stat().st_mode & 0o777, 0o600)
        self.assertEqual(
            json.loads(retired.read_text())["kubeSystemUid"], "fixture-kube-system-uid"
        )
        self.assertFalse(registration.exists())
        self.assertTrue(create.with_name("verified.json").exists())
        proof = json.loads(review.with_name("destroy-verified.json").read_text())
        self.assertEqual(proof["approver"], "Fixture Destroy Approver")
        self.assertEqual(proof["planSha256"], hashlib.sha256(plan.read_bytes()).hexdigest())
        self.assertEqual(
            (self.bin / "tofu.destroy-applies").read_text().splitlines(), [proof["planSha256"]]
        )
        for path in plan.parent.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"sensitive-sentinel", path.read_bytes(), path.name)

    def test_destroy_refuses_wrong_target_digest_live_uid_and_stale_state_before_apply(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        other, other_environment, other_candidate = self.prepare_target("fleet", "fleet-sandbox")
        for name, checkout, inputs in (
            (target, environment, candidate),
            (other, other_environment, other_candidate),
        ):
            _, create = self.approved_plan("just", name, checkout, inputs)
            applied = self.apply("native", name, create)
            self.assertEqual(applied.returncode, 0, applied.stderr)
        planned = self.operation("just", "plan-destroy", target, str(environment))
        self.assertEqual(planned.returncode, 0, planned.stderr)
        plan = Path(planned.stdout.strip()).with_name("saved.tfplan")

        for interface in ("just", "native"):
            with self.subTest(interface=interface):
                wrong_target = self.destroy(interface, other, plan)
                self.assertNotEqual(wrong_target.returncode, 0)
                self.assertIn("must belong to the selected registered target", wrong_target.stderr)
                wrong_digest = self.destroy(interface, target, plan, digest="a" * 64)
                self.assertNotEqual(wrong_digest.returncode, 0)
                self.assertIn("does not match the exact approved file", wrong_digest.stderr)
                for marker, content, diagnosis in (
                    ("kubectl.uid", "unrelated-uid\n", "UID differs"),
                    (
                        "tofu.graph-state",
                        "/wrong/cluster.tfstate\n",
                        "differs from the registered local state",
                    ),
                    ("tofu.graph-stale", "", "validate the saved backend and state"),
                ):
                    fixture = self.bin / marker
                    fixture.write_text(content, encoding="utf-8")
                    stopped = self.destroy(interface, target, plan)
                    fixture.unlink()
                    self.assertNotEqual(stopped.returncode, 0)
                    self.assertIn(diagnosis, stopped.stderr)
        self.assertFalse((self.bin / "tofu.destroy-applies").exists())
        self.assertFalse(plan.with_name("destroy-attempted.json").exists())

    def test_destroy_applies_the_reviewed_ciphertext_if_original_changes_at_apply(self):
        for interface, owner in (("just", "stargazer"), ("native", "fleet")):
            with self.subTest(interface=interface):
                target, environment, candidate = self.prepare_target(owner, f"{owner}-sandbox")
                _, create = self.approved_plan("just", target, environment, candidate)
                applied = self.apply("native", target, create)
                self.assertEqual(applied.returncode, 0, applied.stderr)
                planned = self.operation("native", "plan-destroy", target, str(environment))
                self.assertEqual(planned.returncode, 0, planned.stderr)
                plan = Path(planned.stdout.strip()).with_name("saved.tfplan")
                digest = hashlib.sha256(plan.read_bytes()).hexdigest()
                (self.bin / "tofu.replace-original").touch()
                result = self.destroy(interface, target, plan, digest=digest)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(plan.read_text(), "replaced ciphertext\n")
                self.assertEqual(
                    (self.bin / "tofu.destroy-applies").read_text().splitlines()[-1], digest
                )
                proof = json.loads(plan.with_name("destroy-verified.json").read_text())
                self.assertEqual(proof["plan"], str(plan))
                self.assertEqual(proof["planSha256"], digest)
                self.assertFalse(list(plan.parent.glob(".runtime.*")))

    def test_destroy_planning_and_execution_refuse_malformed_reused_key(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        _, create = self.approved_plan("just", target, environment, candidate)
        applied = self.apply("native", target, create)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        planned = self.operation("native", "plan-destroy", target, str(environment))
        self.assertEqual(planned.returncode, 0, planned.stderr)
        plan = Path(planned.stdout.strip()).with_name("saved.tfplan")
        key = self.registrations / ".destroy-keys" / f"{target}.key"
        secret = key.read_text().strip()
        key.write_text(secret + "\n\n", encoding="utf-8")
        for interface in ("just", "native"):
            with self.subTest(interface=interface):
                for result in (
                    self.operation(interface, "plan-destroy", target, str(environment)),
                    self.destroy(interface, target, plan),
                ):
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(
                        "The per-target destroy plan key has an invalid format", result.stderr
                    )
                    self.assertNotIn(secret, result.stdout + result.stderr)
        self.assertFalse((self.bin / "tofu.destroy-applies").exists())

    def test_destroy_keeps_pending_reservation_on_archive_failure_and_resumes(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        registration, create = self.approved_plan("just", target, environment, candidate)
        applied = self.apply("native", target, create)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        planned = self.operation("just", "plan-destroy", target, str(environment))
        self.assertEqual(planned.returncode, 0, planned.stderr)
        plan = Path(planned.stdout.strip()).with_name("saved.tfplan")
        failure = self.bin / "mv.fail-retirement"
        failure.touch()
        blocked = self.destroy("native", target, plan)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertTrue(registration.exists())
        pending = plan.parent.parent / "active-destroy.json"
        self.assertTrue(pending.exists())
        operation = self.operation("just", "plan-destroy", target, str(environment))
        self.assertIn("A destroy is pending", operation.stderr)
        reservation = self.register("native", target, environment, candidate)
        self.assertIn("A destroy is pending", reservation.stderr)
        failure.unlink()
        resumed = self.destroy("just", target, plan)
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        self.assertTrue(Path(resumed.stdout.strip()).exists())
        self.assertFalse(registration.exists())
        self.assertFalse(pending.exists())
        self.assertEqual(len((self.bin / "tofu.destroy-applies").read_text().splitlines()), 1)

    def test_destroy_refuses_a_reviewed_retained_target_and_invalidated_plan(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        registration, create = self.approved_plan("native", target, environment, candidate)
        applied = self.apply("just", target, create)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        planned = self.operation("native", "plan-destroy", target, str(environment))
        self.assertEqual(planned.returncode, 0, planned.stderr)
        plan = Path(planned.stdout.strip()).with_name("saved.tfplan")
        declaration = environment / "targets/sandbox.json"
        retained = json.loads(declaration.read_text()) | {"disposable": False}
        self.write_json(declaration, retained)
        self.commit(environment)
        for interface in ("just", "native"):
            with self.subTest(interface=interface):
                blocked = self.operation(interface, "plan-destroy", target, str(environment))
                self.assertNotEqual(blocked.returncode, 0)
                self.assertIn("Only a reviewed disposable target", blocked.stderr)
                blocked = self.destroy(interface, target, plan)
                self.assertNotEqual(blocked.returncode, 0)
                self.assertIn("The reviewed environment changed", blocked.stderr)
        self.assertTrue(registration.exists())
        self.assertFalse((self.bin / "tofu.destroy-applies").exists())

    def test_destroy_requires_recovery_after_ambiguous_attempt_and_blocks_new_operations(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        registration, create = self.approved_plan("just", target, environment, candidate)
        applied = self.apply("native", target, create)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        planned = self.operation("native", "plan-destroy", target, str(environment))
        self.assertEqual(planned.returncode, 0, planned.stderr)
        plan = Path(planned.stdout.strip()).with_name("saved.tfplan")
        fixture = self.bin / "tofu.apply-error"
        fixture.touch()
        stopped = self.destroy("just", target, plan)
        fixture.unlink()
        self.assertIn("did not confirm destroy success", stopped.stderr)
        self.assertTrue(registration.exists())
        retry = self.destroy("native", target, plan)
        self.assertNotEqual(retry.returncode, 0)
        self.assertIn("There is no confirmed destroy", retry.stderr)
        for operation in ("plan-destroy", "bootstrap"):
            blocked = self.operation("just", operation, target, str(environment))
            self.assertNotEqual(blocked.returncode, 0)
            self.assertIn("A destroy is pending", blocked.stderr)
        self.assertEqual(
            (self.bin / "tofu.destroy-applies").read_text().splitlines(),
            [hashlib.sha256(plan.read_bytes()).hexdigest()],
        )

    def test_baseline_qualification_checks_the_create_receipt_through_both_interfaces(self):
        for name in (
            ".python-version",
            "pyproject.toml",
            "uv.lock",
            "clusters/local-kind/iac-pilot/rehearsal/probes.yaml",
        ):
            destination = self.provider / name
            destination.parent.mkdir(exist_ok=True, parents=True)
            shutil.copy2(REPO / name, destination)
        shutil.copytree(
            REPO / "scripts",
            self.provider / "scripts",
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        self.provider_revision = self.commit(self.provider)
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        registration, plan = self.approved_plan("native", target, environment, candidate)
        applied = self.apply("native", target, plan)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        verified = plan.parent / "verified.json"
        original = json.loads(verified.read_text())
        record = json.loads(registration.read_text())
        (self.bin / "uv.target-lock").symlink_to(record["lock"])
        self.write_tool(
            "uv",
            """#!/bin/bash
set -eu
[[ $1 == --no-config ]]
shift
if [[ $1 == sync ]]; then
  [[ "$*" == 'sync --check --locked --offline --no-install-project' ]]
  [[ -f clusters/local-kind/iac-pilot/rehearsal/probes.yaml ]]
  [[ -f scripts/providers/local_kind/registered_qualification.py ]]
  exit 0
fi
[[ "$1 $2 $3 $4" == 'run --locked --offline --no-sync' ]]
[[ ${10} == kind-baseline && ${12} == stargazer-sandbox && ${13} == stargazer/sandbox ]]
if flock -n "$0.target-lock" true; then exit 99; fi
jq -n --arg sha "${11}" --arg uid "${17}" \
  '{outcome:"qualified", verifiedCreateSha256:$sha, target:{kubeSystemUid:$uid}}' \
  > "${15}/substrate-qualification.json"
touch -- "$0.called"
""",
        )

        self.write_json(verified, original | {"repeatPlanExit": 2})
        stale = self.operation("native", "qualify-baseline", target, str(verified))
        self.assertNotEqual(stale.returncode, 0)
        self.assertIn("verification receipt differs", stale.stderr)
        self.assertFalse((self.bin / "uv.called").exists())
        self.write_json(verified, original)
        (self.bin / "kubectl.uid").write_text("replacement-uid\n")
        changed = self.operation("native", "qualify-baseline", target, str(verified))
        self.assertNotEqual(changed.returncode, 0)
        self.assertIn("live kube-system UID differs", changed.stderr)
        self.assertFalse((self.bin / "uv.called").exists())
        (self.bin / "kubectl.uid").unlink()

        for interface, prefix in (("native", ()), ("just", ("kind",))):
            with self.subTest(interface=interface):
                result = self.operation(
                    interface, *prefix, "qualify-baseline", target, str(verified)
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                summary = Path(result.stdout.strip())
                self.assertEqual(summary.name, "baseline-qualification.json")
                self.assertEqual(summary.parent.parent, plan.parent)
                self.assertEqual(json.loads(summary.read_text())["outcome"], "qualified")
                self.assertTrue((self.bin / "uv.called").exists())

    def test_baseline_qualification_refuses_a_retained_declaration(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        declaration = environment / "targets/sandbox.json"
        self.write_json(declaration, json.loads(declaration.read_text()) | {"disposable": False})
        self.commit(environment)
        _, plan = self.approved_plan("native", target, environment, candidate)
        applied = self.apply("native", target, plan)
        self.assertEqual(applied.returncode, 0, applied.stderr)

        result = self.operation(
            "native", "qualify-baseline", target, str(plan.parent / "verified.json")
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("requires a reviewed disposable", result.stderr)
        self.assertEqual(list(plan.parent.glob("probes.*")), [])

    def test_registers_the_observed_docker_identity_and_retries_idempotently(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        registration = self.registrations / "stargazer" / "sandbox.json"
        result = self.register("just", target, environment, candidate)
        self.assertEqual(result.returncode, 0, result.stderr)
        observed = json.loads(registration.read_text(encoding="utf-8"))
        self.assertEqual(observed["target"], "stargazer/sandbox")
        self.assertEqual(observed["clusterName"], "stargazer-sandbox")
        self.assertEqual(observed["daemonId"], "fixture-daemon")
        self.assertEqual(registration.stat().st_mode & 0o777, 0o600)
        timestamp = registration.stat().st_mtime_ns
        result = self.register("native", target, environment, candidate)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(registration.stat().st_mtime_ns, timestamp)

    def test_applies_native_plan_and_records_baseline_identity_and_zero_change(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        registration, plan = self.approved_plan("native", target, environment, candidate)
        declaration = environment / "targets/sandbox.json"
        declaration.write_text("{}\n")
        self.commit(environment)

        result = self.apply("just", target, plan)

        self.assertEqual(result.returncode, 0, result.stderr)
        identity = json.loads(registration.read_text())
        self.assertEqual(identity["kubeSystemUid"], "fixture-kube-system-uid")
        kubeconfig = Path(identity["kubeconfig"])
        self.assertEqual(kubeconfig.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.bin / "tofu.applies").read_text().splitlines(), [str(plan)])
        self.assertEqual(
            set((self.bin / "kubectl.uid-reads").read_text().splitlines()), {str(kubeconfig)}
        )
        self.assertIn("zero changes", (plan.parent / "verify.log").read_text())
        receipt = json.loads((plan.parent / "verified.json").read_text())
        self.assertEqual(receipt["kubeSystemUid"], "fixture-kube-system-uid")
        self.assertEqual(receipt["repeatPlanExit"], 0)
        self.assertEqual(receipt["approver"], "Fixture Approver")
        self.assertEqual(receipt["planSha256"], hashlib.sha256(plan.read_bytes()).hexdigest())

    def test_provider_kubeconfig_isolated_from_old_plan_path_and_ambient_config(self):
        self.registrations = self.root / "registrations:local"
        self.registrations.mkdir(mode=0o700)
        self.env["KIND_REGISTRATIONS"] = str(self.registrations)
        unrelated_runtime = self.root / "unrelated runtime"
        unrelated_runtime.mkdir(mode=0o700)
        self.env["RUNTIME"] = str(unrelated_runtime)
        self.env["TRACE_PLAN_BACKEND"] = "yes"
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        _, plan = self.approved_plan("native", target, environment, candidate)
        old_config = self.root / "old provider config"
        old_config.write_text("keep old config\n")
        (plan.parent / "provider.kubeconfig").symlink_to(old_config)
        ambient_config = self.root / "ambient config"
        ambient_config.write_text("keep ambient config\n")
        self.env["KUBECONFIG"] = str(ambient_config)
        unowned_cleanup_file = self.root / "kubeconfig outside cleanup"
        unowned_cleanup_file.write_text("keep unowned config\n")
        self.env["EXPORTED_CONFIG"] = str(unowned_cleanup_file)

        result = self.apply("just", target, plan)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.operation("native", "verify", target, str(plan))
        self.assertEqual(result.returncode, 0, result.stderr)

        self.assertEqual(old_config.read_text(), "keep old config\n")
        self.assertEqual(ambient_config.read_text(), "keep ambient config\n")
        self.assertEqual(unowned_cleanup_file.read_text(), "keep unowned config\n")
        self.assertEqual(list(unrelated_runtime.iterdir()), [])
        self.assertEqual(list(plan.parent.glob(".runtime.*")), [])

    def test_refuses_wrong_approval_or_backend_before_apply(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        _, plan = self.approved_plan("just", target, environment, candidate)
        other, other_environment, other_candidate = self.prepare_target("observatory", "other-lab")
        self.approved_plan("native", other, other_environment, other_candidate)
        result = self.apply("native", other, plan)
        self.assertIn("belong to the selected registered target", result.stderr)
        self.assertNotEqual(result.returncode, 0)
        for interface in ("just", "native"):
            with self.subTest(interface=interface, approval="wrong digest"):
                self.env["SHELLOPTS"] = "xtrace"
                result = self.apply(interface, target, plan, "1" * 64)
                del self.env["SHELLOPTS"]
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "")
                self.assertIn(
                    "The saved plan SHA-256 does not match the exact approved file.", result.stderr
                )
                self.assertNotIn("Fixture Approver", result.stderr)
                self.assertFalse((plan.parent.parent / "active-apply.json").exists())

        module = plan.parent / "main.tf"
        original = module.read_bytes()
        module.write_bytes(original + b"\n# Unreviewed content\n")
        result = self.apply("native", target, plan)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("staged module differs", result.stderr)
        module.write_bytes(original)

        for interface, name, value, message in (
            ("just", "docker.id", "wrong-daemon", "Docker daemon ID differs"),
            ("native", "tofu.graph-state", str(self.root / "other.tfstate"), "backend differs"),
            ("just", "tofu.graph-stale", "", "stale plan"),
            ("native", "docker.containers", "stargazer-sandbox-worker", "already in use"),
        ):
            with self.subTest(name=name):
                override = self.bin / name
                override.write_text(f"{value}\n")
                result = self.apply(interface, target, plan)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                override.unlink()

        state = Path(json.loads(candidate.read_text())["state"])
        state.symlink_to(self.root / "other.tfstate")
        result = self.apply("native", target, plan)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("dedicated mode-0600 file", result.stderr)
        self.assertFalse((self.bin / "tofu.applies").exists())
        self.assertFalse((plan.parent / "apply-attempted.json").exists())
        self.assertFalse((self.bin / "kubectl.uid-reads").exists())

    def test_refuses_an_embedded_module_that_differs_from_reviewed_source(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        _, plan = self.approved_plan("just", target, environment, candidate)
        changed = io.BytesIO()
        with zipfile.ZipFile(plan) as original, zipfile.ZipFile(changed, "w") as altered:
            for member in original.namelist():
                contents = original.read(member)
                if member == "tfconfig/m-/main.tf":
                    contents = contents.replace(
                        b"wait_for_ready       = 180", b"wait_for_ready       = 12"
                    )
                altered.writestr(member, contents)
        approval_sha = hashlib.sha256(changed.getvalue()).hexdigest()
        plan.write_bytes(changed.getvalue())
        (plan.parent / "SHA256SUMS").write_text(f"{approval_sha}  saved.tfplan\n")

        result = self.apply("just", target, plan, approval_sha)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("embedded module differs", result.stderr)
        self.assertFalse((self.bin / "tofu.applies").exists())
        self.assertFalse((plan.parent / "apply-attempted.json").exists())

    def test_refuses_a_saved_plan_with_a_docker_host_override(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        _, plan = self.approved_plan("just", target, environment, candidate)
        (self.bin / "tofu.show-provider-host").touch()

        result = self.apply("native", target, plan)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("expected bound baseline create plan", result.stderr)
        self.assertFalse((self.bin / "tofu.applies").exists())
        self.assertFalse((plan.parent / "apply-attempted.json").exists())

    def test_refuses_to_publish_a_plan_that_exposes_the_api(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        result = self.register("native", target, environment, candidate)
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.bin / "tofu.show-public-api").touch()

        result = self.plan("just", target, environment)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("saved plan differs from the selected profile", result.stderr)
        self.assertEqual(
            list((self.registrations / ".plans" / target).glob("plan.*/REVIEW.md")), []
        )

    def test_refuses_a_cluster_created_during_saved_backend_validation(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        _, plan = self.approved_plan("just", target, environment, candidate)
        (self.bin / "tofu.graph-occupy").touch()

        result = self.apply("just", target, plan)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already in use", result.stderr)
        self.assertFalse((self.bin / "tofu.applies").exists())
        self.assertFalse((plan.parent / "apply-attempted.json").exists())
        self.assertFalse((plan.parent.parent / "active-apply.json").exists())

    def test_resumes_confirmed_apply_after_kubeconfig_mismatch_without_replaying(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        registration, plan = self.approved_plan("just", target, environment, candidate)
        ca_override = self.bin / "kind.ca"
        ca_override.write_text("d3JvbmctY2E=\n")

        result = self.apply("native", target, plan)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("context, endpoint or CA differs", result.stderr)
        self.assertTrue((plan.parent / "applied.json").is_file())
        self.assertNotIn("kubeSystemUid", json.loads(registration.read_text()))
        self.assertFalse((self.bin / "kubectl.uid-reads").exists())
        self.assertFalse(Path(json.loads(candidate.read_text())["kubeconfig"]).exists())
        ca_override.unlink()

        result = self.operation("just", "verify", target, str(plan))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(registration.read_text())["kubeSystemUid"], "fixture-kube-system-uid"
        )
        self.assertEqual((self.bin / "tofu.applies").read_text().splitlines(), [str(plan)])
        self.assertFalse((plan.parent.parent / "active-apply.json").exists())

    def test_resumes_exact_qualified_plan_and_original_receipts_across_versions(self):
        self.use_qualified_provider_pin()
        ca_override = self.bin / "kind.ca"
        apply_log = self.bin / "tofu.applies"
        expected_applies = []
        for owner, producer, verifier in (
            ("pre-extraction", "reviewed", "native"),
            ("shared-launcher", "native", "reviewed"),
        ):
            with self.subTest(producer=producer, verifier=verifier):
                target, environment, candidate = self.prepare_target(owner, f"{owner}-sandbox")
                registration, plan = self.approved_plan(producer, target, environment, candidate)
                self.assertEqual(
                    json.loads((plan.parent / "binding.json").read_bytes())["providerRevision"],
                    QUALIFIED_PROVIDER_REVISION,
                )
                ca_override.write_text("d3JvbmctY2E=\n", encoding="utf-8")
                interrupted = self.apply(producer, target, plan)
                self.assertNotEqual(interrupted.returncode, 0)
                self.assertIn("context, endpoint or CA differs", interrupted.stderr)
                self.assertNotIn("kubeSystemUid", json.loads(registration.read_bytes()))
                receipt = plan.with_name("applied.json")
                original_receipt = receipt.read_bytes()
                self.assertEqual(json.loads(original_receipt)["plan"], str(plan))
                ca_override.unlink()

                resumed = self.operation(verifier, "verify", target, str(plan))
                self.assertEqual(resumed.returncode, 0, resumed.stderr)
                self.assertEqual(resumed.stdout, "Repeat plan reports zero changes.\n")
                self.assertEqual(receipt.read_bytes(), original_receipt)
                verification = json.loads(plan.with_name("verified.json").read_bytes())
                self.assertEqual(
                    verification,
                    json.loads(original_receipt)
                    | {"kubeSystemUid": "fixture-kube-system-uid", "repeatPlanExit": 0},
                )
                self.assertFalse((plan.parent.parent / "active-apply.json").exists())
                expected_applies.append(str(plan))
                self.assertEqual(apply_log.read_text().splitlines(), expected_applies)

    def test_refuses_to_replay_an_ambiguous_apply_even_with_another_saved_plan(self):
        self.use_qualified_provider_pin()
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        registration, plan = self.approved_plan("reviewed", target, environment, candidate)
        _, other_plan = self.approved_plan("native", target, environment, candidate)
        (self.bin / "tofu.apply-error").touch()
        result = self.apply("reviewed", target, plan)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("explicit Operations recovery", result.stderr)
        attempted = (plan.parent / "apply-attempted.json").read_bytes()
        self.assertFalse((plan.parent / "applied.json").exists())
        self.assertNotIn("kubeSystemUid", json.loads(registration.read_text()))
        (self.bin / "tofu.apply-error").unlink()

        result = self.operation("native", "verify", target, str(plan))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no confirmed apply", result.stderr)
        result = self.apply("native", target, other_plan)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already attempted", result.stderr)
        self.assertEqual((plan.parent.parent / "active-apply.json").read_bytes(), attempted)
        self.assertEqual((self.bin / "tofu.applies").read_text().splitlines(), [str(plan)])

    def test_checks_ready_nodes_placement_and_repeat_plan_on_resume(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        _, plan = self.approved_plan("just", target, environment, candidate)
        nodes = self.bin / "kubectl.nodes"
        self.write_json(
            nodes,
            {
                "items": [
                    {
                        "metadata": {"name": "stargazer-sandbox-control-plane", "labels": {}},
                        "status": {"conditions": [{"type": "Ready", "status": "True"}]},
                    },
                    {
                        "metadata": {
                            "name": "stargazer-sandbox-worker",
                            "labels": {"node-role.kubernetes.io/control-plane": ""},
                        },
                        "status": {"conditions": [{"type": "Ready", "status": "True"}]},
                    },
                ]
            },
        )
        result = self.apply("just", target, plan)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("role placement", result.stderr)
        self.assertFalse((plan.parent / "verified.json").exists())
        nodes.unlink()

        readiness = self.bin / "kubectl.not-ready"
        readiness.touch()
        result = self.operation("native", "verify", target, str(plan))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("did not become Ready", result.stderr)
        readiness.unlink()

        repeat = self.bin / "tofu.repeat-exit"
        repeat.write_text("2\n")
        result = self.operation("just", "verify", target, str(plan))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse((plan.parent / "verified.json").exists())
        repeat.unlink()
        result = self.operation("native", "verify", target, str(plan))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((plan.parent / "verified.json").exists())
        self.assertEqual((self.bin / "tofu.applies").read_text().splitlines(), [str(plan)])

    def test_registered_cluster_refuses_new_saved_plans_and_requires_uid_to_verify(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        _, create_plan = self.approved_plan("just", target, environment, candidate)
        result = self.plan("native", target, environment)
        self.assertEqual(result.returncode, 0, result.stderr)
        other_plan = Path(result.stdout.strip()).with_name("saved.tfplan")
        result = self.apply("just", target, create_plan)
        self.assertEqual(result.returncode, 0, result.stderr)

        result = self.plan("native", target, environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already has a registered UID", result.stderr)
        self.assertEqual(
            set(create_plan.parent.parent.glob("plan.*")), {create_plan.parent, other_plan.parent}
        )

        result = self.apply("native", target, other_plan)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already has a registered UID", result.stderr)
        self.assertFalse((other_plan.parent / "operation-init.log").exists())
        self.assertFalse((other_plan.parent / "apply-attempted.json").exists())
        self.assertEqual((self.bin / "tofu.applies").read_text().splitlines(), [str(create_plan)])

        repeat_log = create_plan.parent / "repeat.log"
        original_repeat_log = repeat_log.read_bytes()
        (self.bin / "kubectl.uid").write_text("different-live-uid\n")
        result = self.operation("native", "verify", target, str(create_plan))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("UID differs", result.stderr)
        self.assertEqual(repeat_log.read_bytes(), original_repeat_log)

    def test_refuses_an_unready_final_inventory_after_the_repeat_plan(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        _, plan = self.approved_plan("native", target, environment, candidate)
        late_change = self.bin / "tofu.repeat-lose-readiness"
        late_change.touch()

        result = self.apply("just", target, plan)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("readiness", result.stderr)
        self.assertTrue((plan.parent / "applied.json").is_file())
        self.assertFalse((plan.parent / "verified.json").exists())
        self.assertTrue((plan.parent.parent / "active-apply.json").is_file())
        late_change.unlink()
        (self.bin / "kubectl.worker-unready").unlink()

        result = self.operation("native", "verify", target, str(plan))

        self.assertEqual(result.returncode, 0, result.stderr)
        nodes = json.loads((plan.parent / "nodes.json").read_text())
        self.assertEqual(
            {node["name"]: node["ready"] for node in nodes},
            {"stargazer-sandbox-control-plane": True, "stargazer-sandbox-worker": True},
        )
        self.assertEqual((self.bin / "tofu.applies").read_text().splitlines(), [str(plan)])

    def test_both_entry_points_save_independently_bound_plans_from_two_owners(self):
        module = self.provider / BASELINE / "main.tf"
        reviewed_module = module.read_bytes()
        module.write_bytes(reviewed_module + b"\n# A later provider revision\n")
        self.commit(self.provider)
        digests = set()
        for index, (owner, cluster) in enumerate(
            (("stargazer", "stargazer-sandbox"), ("observatory", "observatory-sandbox"))
        ):
            target, environment, candidate = self.prepare_target(owner, cluster)
            interfaces = ("just", "native") if index == 0 else ("native", "just")
            result = self.register(interfaces[0], target, environment, candidate)
            self.assertEqual(result.returncode, 0, result.stderr)
            registration = Path(result.stdout.strip())
            result = self.plan(interfaces[1], target, environment)
            self.assertEqual(result.returncode, 0, result.stderr)
            review = Path(result.stdout.strip())
            plan_dir = review.parent
            self.assertEqual(plan_dir.parent, self.registrations / ".plans" / target)
            self.assertEqual(plan_dir.stat().st_mode & 0o777, 0o700)
            expected = json.loads(candidate.read_text(encoding="utf-8"))
            self.assertFalse(Path(expected["state"]).exists())
            self.assertFalse(Path(expected["kubeconfig"]).exists())
            self.assertEqual((plan_dir / "main.tf").read_bytes(), reviewed_module)
            self.assertEqual(
                (plan_dir / "plan.txt").read_text(), "fixture readable baseline plan\n"
            )

            binding = plan_dir / "binding.json"
            binding_digest = hashlib.sha256(binding.read_bytes()).hexdigest()
            self.assertEqual(
                json.loads(binding.read_text(encoding="utf-8")),
                {
                    "schemaVersion": 1,
                    "target": target,
                    "profile": "kind-baseline",
                    "intent": "create",
                    "environmentRevision": self.git(environment, "rev-parse", "HEAD"),
                    "providerRevision": self.provider_revision,
                    "registrationSha256": hashlib.sha256(registration.read_bytes()).hexdigest(),
                    "declarationSha256": hashlib.sha256(
                        (environment / expected["declaration"]).read_bytes()
                    ).hexdigest(),
                    "providerPinSha256": hashlib.sha256(
                        (environment / "deployments/infrastructure.json").read_bytes()
                    ).hexdigest(),
                },
            )
            saved = plan_dir / "saved.tfplan"
            self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
            with zipfile.ZipFile(saved) as archive:
                self.assertEqual(
                    json.loads(archive.read("tfplan")),
                    {"cluster_name": cluster, "plan_binding_sha256": binding_digest},
                )
            plan_digest = hashlib.sha256(saved.read_bytes()).hexdigest()
            self.assertEqual(
                (plan_dir / "SHA256SUMS").read_text(), f"{plan_digest}  saved.tfplan\n"
            )
            self.assertIn(f"- SHA-256 {plan_digest}", review.read_text())
            digests.add(plan_digest)
        self.assertEqual(len(digests), 2)

    def test_refuses_to_publish_private_reservations_inside_a_checkout(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        registry = self.provider / ".local/registrations"
        registry.mkdir(mode=0o700, parents=True)
        self.env["KIND_REGISTRATIONS"] = str(registry)
        result = self.register("just", target, environment, candidate)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("outside both checkouts", result.stderr)
        self.assertEqual(list(registry.iterdir()), [])

    def test_native_requires_the_provider_checkout_root(self):
        subdirectory = self.provider / "nested"
        shutil.copytree(self.provider / REGISTERED_LIFECYCLE, subdirectory / REGISTERED_LIFECYCLE)
        self.provider_revision = self.commit(self.provider)
        registry = self.provider / "registrations"
        registry.mkdir(mode=0o700)
        self.env["KIND_REGISTRATIONS"] = str(registry)
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        result = self.operation(
            "native",
            "register",
            target,
            str(environment),
            str(candidate),
            provider_checkout=subdirectory,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Select the provider checkout root", result.stderr)
        self.assertEqual(list(registry.iterdir()), [])

    def test_concurrent_reservations_for_one_daemon_and_name_publish_one_record(self):
        targets = [
            self.prepare_target("stargazer", "shared-sandbox"),
            self.prepare_target("observatory", "shared-sandbox"),
        ]
        alias = targets[1][2]
        candidate = json.loads(alias.read_text())
        candidate["dockerHost"] = "unix:///fixture/docker-alias.sock"
        self.write_json(alias, candidate)

        with ThreadPoolExecutor(max_workers=2) as workers:
            jobs = [
                workers.submit(self.register, interface, *target)
                for interface, target in zip(("just", "native"), targets, strict=True)
            ]
            results = [job.result() for job in jobs]
        self.assertEqual(sorted(result.returncode for result in results), [0, 1])
        refusal = next(result for result in results if result.returncode != 0)
        self.assertIn("Docker daemon and cluster name are already reserved", refusal.stderr)
        (registration,) = self.registrations.glob("*/*.json")
        self.assertEqual(json.loads(registration.read_text())["daemonId"], "fixture-daemon")

    def test_conflicting_keys_and_path_aliases_are_refused_without_rewriting(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        published = self.register("just", target, environment, candidate)
        self.assertEqual(published.returncode, 0, published.stderr)
        registration = Path(published.stdout.strip())
        original = registration.read_bytes()
        same_key = json.loads(candidate.read_text())
        same_key["dockerHost"] = "unix:///fixture/docker-alias.sock"
        self.write_json(candidate, same_key)
        result = self.register("native", target, environment, candidate)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("target key already has a different registration", result.stderr)

        private_alias = self.root / "private-alias"
        private_alias.symlink_to(candidate.parent, target_is_directory=True)
        target, environment, candidate = self.prepare_target("observatory", "observatory-sandbox")
        original_candidate = json.loads(candidate.read_text())
        for field in ("state", "lock", "kubeconfig"):
            with self.subTest(field=field):
                collided_path = private_alias / Path(same_key[field]).name
                self.write_json(candidate, original_candidate | {"kubeconfig": str(collided_path)})
                result = self.register("native", target, environment, candidate)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("already reserves a canonical path", result.stderr)
        self.assertEqual(list(self.registrations.glob("*/*.json")), [registration])
        self.assertEqual(registration.read_bytes(), original)

    def test_reserves_and_checks_the_backend_lock_for_hidden_state(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        hidden_state = candidate.parent / ".cluster.tfstate"
        source = json.loads(candidate.read_text())
        self.write_json(candidate, source | {"state": str(hidden_state)})
        published = self.register("just", target, environment, candidate)
        self.assertEqual(published.returncode, 0, published.stderr)

        other_target, other_environment, other_candidate = self.prepare_target(
            "observatory", "observatory-sandbox"
        )
        other_source = json.loads(other_candidate.read_text())
        self.write_json(other_candidate, other_source | {"state": source["state"]})
        result = self.register("native", other_target, other_environment, other_candidate)
        with self.subTest("shared backend lock path"):
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("already reserves a canonical path", result.stderr)

        sidecar = candidate.parent / ".cluster.tfstate.lock.info"
        self.write_json(sidecar, {"fixture": "retained lock metadata"})
        for interface in ("just", "native"):
            with self.subTest(interface=interface):
                result = self.plan(interface, target, environment)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(
                    "requires vacant state, kubeconfig and backend sidecar paths", result.stderr
                )
        self.assertEqual(json.loads(sidecar.read_text()), {"fixture": "retained lock metadata"})

    def test_audit_collection_refuses_an_ordinary_registered_profile(self):
        target, environment, candidate = self.prepare_target("ordinary", "ordinary-sandbox")
        _, plan = self.approved_plan("native", target, environment, candidate)
        applied = self.apply("native", target, plan)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        result = self.operation("native", "collect-audit", target, str(environment))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("reviewed recovery qualification profile", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_baseline_planning_ignores_ambient_qualification_inputs(self):
        target, environment, candidate = self.prepare_target("ordinary", "ordinary-sandbox")
        self.env.update(
            HTTPS_PORT="unrelated environment override",
            CONSUMER="ambient-consumer",
            AUDIT_POLICY_PATH="/ambient/audit-policy.json",
        )
        _, plan = self.approved_plan("native", target, environment, candidate)
        variables = json.loads(plan.with_name("target.auto.tfvars.json").read_text())
        self.assertEqual(set(variables), {"cluster_name", "plan_binding_sha256"})
        self.assertFalse(plan.with_name("audit-policy.json").exists())

    def test_perf_checkout_reserves_the_port_and_only_accepts_a_fresh_declaration(self):
        target, environment, candidate = self.prepare_target("perfeng", "perfeng-fixture")
        declaration = environment / "targets/sandbox.json"
        checkout = json.loads(declaration.read_text()) | {
            "profile": "kind-perfeng-checkout",
            "httpsPort": 18455,
        }
        for change in (
            {"disposable": False},
            {"clusterName": "perfeng-local"},
            {"httpsPort": 443},
            {"httpsPort": 10250},
            {"httpsPort": 30000},
            {"httpsPort": "18455"},
            {"httpsPort": True},
            {"httpsPort": 18455.5},
            {"audit": {}},
        ):
            with self.subTest(change=change):
                self.write_json(declaration, checkout | change)
                self.commit(environment)
                result = self.register("native", target, environment, candidate)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Invalid declaration at ", result.stderr)
        self.write_json(declaration, checkout)
        self.commit(environment)
        result = self.register("native", target, environment, candidate)
        self.assertEqual(result.returncode, 0, result.stderr)
        record = json.loads(Path(result.stdout.strip()).read_text())
        self.assertEqual(
            record["qualification"], {"consumer": "perfeng-checkout", "httpsPort": 18455}
        )

        conflict, other, other_candidate = self.prepare_target("other", "other-fixture")
        other_declaration = other / "targets/sandbox.json"
        self.write_json(other_declaration, checkout | {"clusterName": "other-fixture"})
        self.commit(other)
        result = self.register("native", conflict, other, other_candidate)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("HTTPS port are already reserved", result.stderr)

    def test_perf_checkout_plan_binds_the_selected_port_and_rejects_nonloopback(self):
        target, environment, candidate = self.prepare_target("perfeng", "perfeng-fixture")
        declaration = environment / "targets/sandbox.json"
        self.write_json(
            declaration,
            json.loads(declaration.read_text())
            | {"profile": "kind-perfeng-checkout", "httpsPort": 18455},
        )
        self.commit(environment)
        (self.bin / "tofu.checkout-invalid").touch()
        registered = self.register("native", target, environment, candidate)
        self.assertEqual(registered.returncode, 0, registered.stderr)
        containers = self.bin / "docker.containers"
        containers.write_text("perfeng-fixture-worker2 unrelated-label\n")
        occupied = self.plan("native", target, environment)
        self.assertNotEqual(occupied.returncode, 0)
        self.assertIn("reserved kind name is already in use", occupied.stderr)
        containers.unlink()

        failed = self.plan("native", target, environment)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("saved plan differs from the selected profile", failed.stderr)

        (self.bin / "tofu.checkout-invalid").unlink()
        _, plan = self.approved_plan("native", target, environment, candidate)
        review = plan.with_name("REVIEW.md").read_text()
        self.assertIn("- HTTPS listener 127.0.0.1:18455", review)
        inputs = json.loads(plan.with_name("target.auto.tfvars.json").read_text())
        self.assertEqual(inputs["https_port"], 18455)
        self.assertNotIn("audit_policy_path", inputs)
        self.assertFalse(plan.with_name("audit-policy.json").exists())
        self.assertFalse((self.bin / "tofu.applies").exists())

    def test_perf_checkout_plan_binds_the_database_opt_in_and_reviewed_pins(self):
        target, environment, candidate = self.prepare_target("perfeng", "perfeng-db-fixture")
        declaration = environment / "targets/sandbox.json"
        checkout = json.loads(declaration.read_text()) | {
            "profile": "kind-perfeng-checkout",
            "httpsPort": 18455,
            "databaseCapability": True,
        }
        self.write_json(declaration, checkout)
        self.commit(environment)
        registration, plan = self.approved_plan("native", target, environment, candidate)
        self.assertIs(
            json.loads(registration.read_text())["qualification"]["databaseCapability"], True
        )
        review = plan.with_name("REVIEW.md").read_text()
        self.assertIn("CloudNativePG database capability enabled", review)
        selected = json.loads(plan.with_name("database-capability.json").read_text())
        self.assertEqual(selected["assets"]["cnpg"]["version"], "1.30.1")
        self.assertEqual(selected["storage"]["name"], "local-retained")
        self.assertEqual(selected["storage"]["reclaimPolicy"], "Retain")
        self.assertEqual(selected["storage"]["volumeBindingMode"], "WaitForFirstConsumer")
        self.assertTrue(
            selected["images"]["postgres"].startswith("ghcr.io/cloudnative-pg/postgresql:17.")
        )
        self.assertIn("docker.io/curlimages/curl:", selected["images"]["retentionProbe"])
        self.assertNotIn("kind-provisioner", selected["images"])
        self.assertEqual(selected["placement"]["cnpg"], "perfeng-db-fixture-worker2")
        self.assertNotIn("postgresql:18", json.dumps(selected))
        self.assertFalse((self.bin / "tofu.applies").exists())

        selected["storage"]["reclaimPolicy"] = "Delete"
        self.write_json(plan.with_name("database-capability.json"), selected)
        result = self.apply("native", target, plan)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("database capability preview differs", result.stderr)
        self.assertFalse((self.bin / "tofu.applies").exists())

        self.write_json(declaration, checkout | {"databaseCapability": False})
        self.commit(environment)
        result = self.plan("native", target, environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("differs from the reserved qualification", result.stderr)

    def test_perf_checkout_database_bootstrap_uses_the_completed_apply_pin(self):
        target, environment, candidate = self.prepare_target("perfeng", "perfeng-db-fixture")
        declaration = environment / "targets/sandbox.json"
        self.write_json(
            declaration,
            json.loads(declaration.read_text())
            | {
                "profile": "kind-perfeng-checkout",
                "httpsPort": 18455,
                "databaseCapability": True,
            },
        )
        self.commit(environment)
        _, plan = self.approved_plan("native", target, environment, candidate)
        applied = self.apply("native", target, plan)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        expected = self.operation("native", "bootstrap", target, str(environment))
        self.assertNotIn("approved completed apply", expected.stderr)
        self.assertEqual(len(list(plan.parent.parent.glob("bootstrap.*"))), 1)
        (self.provider / "provider-revision-change").touch()
        other_revision = self.commit(self.provider)
        pin = environment / json.loads(declaration.read_text())["providerPin"]
        original_pin = json.loads(pin.read_text())
        self.write_json(
            pin, original_pin | {"source": original_pin["source"] | {"revision": other_revision}}
        )
        self.commit(environment)

        replaced = self.operation("native", "bootstrap", target, str(environment))
        self.assertNotEqual(replaced.returncode, 0)
        self.assertIn("differs from the approved completed apply", replaced.stderr)
        self.assertEqual(len(list(plan.parent.parent.glob("bootstrap.*"))), 1)

    def test_perf_checkout_database_plan_refuses_invalid_nested_release_pins(self):
        path = self.provider / "clusters/local-kind/isolated-network-local/database/releases.json"
        release = json.loads(path.read_text())
        release["assets"]["cnpg"]["url"] = "https://example.invalid/manifest.yaml"
        self.write_json(path, release)
        self.provider_revision = self.commit(self.provider)
        target, environment, candidate = self.prepare_target("perfeng", "perfeng-db-fixture")
        declaration = environment / "targets/sandbox.json"
        self.write_json(
            declaration,
            json.loads(declaration.read_text())
            | {
                "profile": "kind-perfeng-checkout",
                "httpsPort": 18455,
                "databaseCapability": True,
            },
        )
        self.commit(environment)
        registered = self.register("native", target, environment, candidate)
        self.assertEqual(registered.returncode, 0, registered.stderr)
        plan = self.plan("native", target, environment)
        self.assertNotEqual(plan.returncode, 0)
        self.assertIn("database capability pins are invalid", plan.stderr)
        self.assertFalse((self.bin / "tofu.plans").exists())

    def test_perf_checkout_destroy_checks_exact_prior_topology_and_retires_registration(self):
        target, environment, candidate = self.prepare_target("perfeng", "perfeng-fixture")
        declaration = environment / "targets/sandbox.json"
        self.write_json(
            declaration,
            json.loads(declaration.read_text())
            | {"profile": "kind-perfeng-checkout", "httpsPort": 18455},
        )
        self.commit(environment)
        registration, create = self.approved_plan("native", target, environment, candidate)
        applied = self.apply("native", target, create)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        state = candidate.with_name("cluster.tfstate")
        prior = state.read_bytes()
        (self.bin / "docker.containers").write_text(
            "".join(
                f"perfeng-fixture-{node} perfeng-fixture\n"
                for node in ("control-plane", "worker", "worker2")
            )
        )
        planned = self.operation("native", "plan-destroy", target, str(environment))
        self.assertEqual(planned.returncode, 0, planned.stderr)
        plan = Path(planned.stdout.strip()).with_name("saved.tfplan")
        self.assertFalse(zipfile.is_zipfile(plan))
        self.assertEqual(state.read_bytes(), prior)

        drift = self.bin / "tofu.checkout-invalid"
        drift.touch()
        invalid = self.operation("native", "plan-destroy", target, str(environment))
        self.assertNotEqual(invalid.returncode, 0)
        self.assertIn("expected bound", invalid.stderr)
        refused = self.destroy("native", target, plan)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("expected bound", refused.stderr)
        self.assertFalse((self.bin / "tofu.destroy-applies").exists())
        self.assertEqual(state.read_bytes(), prior)
        self.assertTrue(registration.exists())

        drift.unlink()
        destroyed = self.destroy("native", target, plan)
        self.assertEqual(destroyed.returncode, 0, destroyed.stderr)
        retired = plan.with_name("retired-registration.json")
        self.assertEqual(Path(destroyed.stdout.strip()), retired)
        self.assertEqual(
            json.loads(retired.read_text())["kubeSystemUid"], "fixture-kube-system-uid"
        )
        self.assertFalse(registration.exists())
        self.assertFalse((self.bin / "docker.containers").exists())
        self.assertEqual(json.loads(state.read_text())["resources"], [])
        proof = json.loads(plan.with_name("destroy-verified.json").read_text())
        self.assertEqual(proof["planSha256"], hashlib.sha256(plan.read_bytes()).hexdigest())

    def test_perf_checkout_binds_uid_before_verifying_all_three_roles(self):
        target, environment, candidate = self.prepare_target("perfeng", "perfeng-fixture")
        declaration = environment / "targets/sandbox.json"
        self.write_json(
            declaration,
            json.loads(declaration.read_text())
            | {"profile": "kind-perfeng-checkout", "httpsPort": 18455},
        )
        self.commit(environment)
        registration, plan = self.approved_plan("native", target, environment, candidate)
        mark = self.bin / "kubectl.not-ready"
        mark.touch()
        applied = self.apply("native", target, plan)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        uid = json.loads(registration.read_text())["kubeSystemUid"]
        self.assertEqual(uid, "fixture-kube-system-uid")
        self.assertIn("Run the reviewed bootstrap before verify", applied.stdout)
        self.assertFalse(plan.with_name("verified.json").exists())
        self.assertFalse((plan.parent.parent / "active-apply.json").exists())

        mark.unlink()
        observed = [
            (
                "control-plane",
                {"workload": "control-plane", "node-role.kubernetes.io/control-plane": ""},
            ),
            ("worker", {"workload": "performance-generator", "perfeng.io/node-type": "generator"}),
            ("worker2", {"workload": "sut", "perfeng.io/node-type": "generator"}),
        ]
        nodes: list[dict] = [
            {
                "metadata": {
                    "name": f"perfeng-fixture-{node}",
                    "labels": labels
                    | {
                        "k8s-infrastructure.io/consumer": "perfeng-checkout",
                        "k8s-infrastructure.io/role": (
                            "control-plane" if node == "control-plane" else "worker"
                        ),
                    },
                },
                "status": {"conditions": [{"type": "Ready", "status": "True"}]},
            }
            for node, labels in observed
        ]
        path = self.bin / "kubectl.nodes"
        self.write_json(path, {"items": nodes})
        refused = self.operation("native", "verify", target, str(plan))
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("role placement", refused.stderr)
        nodes[2]["metadata"]["labels"]["perfeng.io/node-type"] = "sut"
        self.write_json(path, {"items": nodes})
        verified = self.operation("native", "verify", target, str(plan))
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertEqual(
            json.loads(plan.with_name("verified.json").read_text())["repeatPlanExit"], 0
        )

    def test_recovery_qualification_registers_only_reviewed_disposable_audit_inputs(self):
        target, environment, candidate = self.prepare_target("qualification", "recovery-sandbox")
        declaration = environment / "targets/sandbox.json"
        baseline = json.loads(declaration.read_text())
        audit = {
            "namespace": "qualification-audit",
            "jobCreatorNamespace": "qualification-audit",
            "metadataUsers": ["system:serviceaccount:qualification-audit:neutral-reader"],
        }
        qualification = baseline | {
            "profile": "kind-recovery-qualification",
            "consumer": "qual-recovery",
            "httpsPort": 18453,
            "audit": audit,
        }
        for change in (
            {"disposable": False},
            {"httpsPort": 0},
            {"audit": audit | {"jobCreatorNamespace": "*"}},
            {"audit": audit | {"metadataUsers": ["*"]}},
            {"audit": audit | {"metadataUsers": ["system:anonymous"]}},
            {"audit": audit | {"metadataUsers": []}},
            {"audit": audit | {"metadataUsers": ["reviewed-owner"]}},
            {"audit": audit | {"metadataUsers": [*audit["metadataUsers"], "  "]}},
            {
                "audit": audit
                | {
                    "metadataUsers": [
                        *audit["metadataUsers"],
                        "system:serviceaccount:qualification-audit:neutral-creator",
                    ],
                },
            },
            {"audit": audit | {"jobCreatorNamespace": "kube-public"}},
            {"consumer": "qual--recovery"},
            {"consumer": "perfeng-local"},
            {"approvedTemplates": ["arbitrary/name"]},
            {"approvedTemplates": ["provider-qualification-v1"]},
            {"approvedTemplates": ["owner-grant", "owner-grant"]},
        ):
            with self.subTest(change=change):
                self.write_json(declaration, qualification | change)
                self.commit(environment)
                result = self.register("native", target, environment, candidate)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(list(self.registrations.glob("*/*.json")), [])

        qualification["approvedTemplates"] = ["owner-grant", "owner-withdraw"]
        self.write_json(declaration, qualification)
        self.commit(environment)
        result = self.register("native", target, environment, candidate)
        self.assertEqual(result.returncode, 0, result.stderr)
        registration = json.loads(Path(result.stdout.strip()).read_text())
        self.assertEqual(registration["qualification"]["httpsPort"], 18453)
        self.assertEqual(
            registration["qualification"]["approvedTemplates"], ["owner-grant", "owner-withdraw"]
        )
        self.assertRegex(registration["qualification"]["auditPolicySha256"], r"^[a-f0-9]{64}$")

        for declaration_update in (baseline, qualification | {"httpsPort": 18454}):
            with self.subTest(declaration_update=declaration_update):
                self.write_json(declaration, declaration_update)
                self.commit(environment)
                result = self.plan("native", target, environment)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("differs from the reserved qualification", result.stderr)

    def test_recovery_qualification_plan_scopes_audit_and_rejects_policy_tampering(self):
        target, environment, candidate = self.prepare_target("qualification", "recovery-sandbox")
        declaration = environment / "targets/sandbox.json"
        self.write_json(
            declaration,
            json.loads(declaration.read_text())
            | {
                "profile": "kind-recovery-qualification",
                "consumer": "qual-recovery",
                "httpsPort": 18453,
                "audit": {
                    "namespace": "rehearsal",
                    "jobCreatorNamespace": "witness",
                    "metadataUsers": [
                        "observer-b",
                        "system:serviceaccount:rehearsal:neutral-reader",
                        "observer-a",
                    ],
                },
            },
        )
        self.commit(environment)
        registration, plan = self.approved_plan("native", target, environment, candidate)
        policy = plan.with_name("audit-policy.json")
        self.assertEqual(
            json.loads(policy.read_text()),
            {
                "apiVersion": "audit.k8s.io/v1",
                "kind": "Policy",
                "omitManagedFields": True,
                "rules": [
                    {
                        "level": "Metadata",
                        "users": [
                            "observer-a",
                            "observer-b",
                            "system:serviceaccount:rehearsal:neutral-reader",
                        ],
                    },
                    {
                        "level": "RequestResponse",
                        "verbs": ["create"],
                        "namespaces": ["rehearsal"],
                        "userGroups": ["system:serviceaccounts:witness"],
                        "resources": [{"group": "batch", "resources": ["jobs"]}],
                    },
                    {"level": "None"},
                ],
            },
        )
        self.assertEqual(policy.stat().st_mode & 0o777, 0o600)
        digest = hashlib.sha256(policy.read_bytes()).hexdigest()
        inputs = json.loads(plan.with_name("target.auto.tfvars.json").read_text())
        self.assertEqual(
            inputs["audit_policy_path"], str(plan.parent.parent / f"audit-policy.{digest}.json")
        )
        self.assertFalse(Path(inputs["audit_policy_path"]).exists())
        self.assertIn(f"- Audit policy SHA-256 {digest}", plan.with_name("REVIEW.md").read_text())
        self.assertEqual(
            json.loads(registration.read_text())["qualification"]["auditPolicySha256"], digest
        )
        policy.write_text("{}\n")
        result = self.apply("native", target, plan)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("saved audit policy differs", result.stderr)
        self.assertFalse((self.bin / "tofu.applies").exists())

    def test_recovery_plan_opt_in_audits_job_writes_before_original_user_metadata(self):
        target, environment, candidate = self.prepare_target("qualification", "recovery-sandbox")
        declaration = environment / "targets/sandbox.json"
        self.write_json(
            declaration,
            json.loads(declaration.read_text())
            | {
                "profile": "kind-recovery-qualification",
                "consumer": "qual-recovery",
                "httpsPort": 18453,
                "audit": {
                    "namespace": "rehearsal",
                    "jobCreatorNamespace": "witness",
                    "metadataUsers": ["system:serviceaccount:rehearsal:neutral-reader"],
                    "delegationClosure": True,
                },
            },
        )
        self.commit(environment)
        _, plan = self.approved_plan("native", target, environment, candidate)
        policy = json.loads(plan.with_name("audit-policy.json").read_text())
        self.assertEqual(
            policy["rules"][0],
            {
                "level": "RequestResponse",
                "verbs": ["create", "patch"],
                "namespaces": ["qual-recovery-data"],
                "resources": [{"group": "batch", "resources": ["jobs"]}],
            },
        )
        self.assertEqual(policy["rules"][1]["level"], "Metadata")

    def test_recovery_qualification_records_uid_before_waiting_for_ready_nodes(self):
        target, environment, candidate = self.prepare_target("qualification", "recovery-sandbox")
        declaration = environment / "targets/sandbox.json"
        self.write_json(
            declaration,
            json.loads(declaration.read_text())
            | {
                "profile": "kind-recovery-qualification",
                "consumer": "qual-recovery",
                "httpsPort": 18453,
                "audit": {
                    "namespace": "rehearsal",
                    "jobCreatorNamespace": "witness",
                    "metadataUsers": ["system:serviceaccount:rehearsal:neutral-reader"],
                },
            },
        )
        self.commit(environment)
        registration, plan = self.approved_plan("native", target, environment, candidate)
        applied = self.apply("native", target, plan)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        uid = json.loads(registration.read_text())["kubeSystemUid"]
        self.assertEqual(
            json.loads(plan.with_name("identity-observed.json").read_text())["kubeSystemUid"], uid
        )
        self.assertFalse(plan.with_name("verified.json").exists())
        self.assertFalse(plan.parent.parent.joinpath("active-apply.json").exists())
        audit_policy = Path(
            json.loads(plan.with_name("target.auto.tfvars.json").read_text())["audit_policy_path"]
        )
        self.assertEqual(
            audit_policy.read_bytes(), plan.with_name("audit-policy.json").read_bytes()
        )

        verified = self.operation("native", "verify", target, str(plan))
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertEqual(
            json.loads(plan.with_name("verified.json").read_text())["kubeSystemUid"], uid
        )
        self.assertEqual((self.bin / "tofu.applies").read_text().splitlines(), [str(plan)])

        collection = self.operation("just", "kind", "collect-audit", target, str(environment))
        self.assertNotEqual(collection.returncode, 0)
        self.assertIn(f"qualification.{uid}.{self.provider_revision}", collection.stderr)
        self.assertEqual(collection.stdout, "")
        self.assertFalse(list(plan.parent.parent.glob("audit-collection.*/.runtime.*")))

    def test_refuses_invalid_declaration_before_docker(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        declaration = environment / "targets/sandbox.json"
        value = json.loads(declaration.read_text())
        self.write_tool("docker", '#!/bin/bash\ntouch "${0%/*}/unexpected-docker-call"\nexit 99\n')
        reserved = value | {
            "profile": "kind-recovery-qualification",
            "consumer": "perfeng",
            "httpsPort": 18455,
            "audit": {
                "namespace": "fixture-audit",
                "jobCreatorNamespace": "fixture-audit",
                "metadataUsers": ["system:serviceaccount:fixture-audit:neutral-reader"],
            },
        }
        invalid_audit = value | {
            "profile": "kind-perfeng-checkout",
            "httpsPort": 18455,
            "metadataAudit": True,
        }
        for source, field in (
            (json.dumps(value | {"profile": "unknown"}).encode(), "profile"),
            (json.dumps(reserved).encode(), "consumer"),
            (json.dumps(invalid_audit).encode(), "clusterName"),
            (json.dumps(value).encode() + b"\x00", "$"),
        ):
            with self.subTest(field=field):
                declaration.write_bytes(source)
                self.commit(environment)
                result = self.register("native", target, environment, candidate)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"Invalid declaration at {field}:", result.stderr)
                self.assertFalse((self.bin / "unexpected-docker-call").exists())
                self.assertEqual(list(self.registrations.iterdir()), [])

    def test_missing_validator_environment_is_refused_before_docker(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        (self.provider / ".venv").unlink()
        self.write_tool("docker", '#!/bin/bash\ntouch "${0%/*}/unexpected-docker-call"\nexit 99\n')

        result = self.register("native", target, environment, candidate)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Run make bootstrap in the provider checkout", result.stderr)
        self.assertFalse((self.bin / "unexpected-docker-call").exists())
        self.assertEqual(list(self.registrations.iterdir()), [])

    def test_refuses_unsupported_inputs_and_unavailable_pins_before_reservation(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        declaration = environment / "targets/sandbox.json"
        pin = environment / "deployments/infrastructure.json"
        original_declaration = json.loads(declaration.read_text())
        original_pin = json.loads(pin.read_text())
        for interface, change, message in (
            ("just", {"nodeCount": 20}, "unsupported fields for this profile"),
            ("native", {"profile": "unknown"}, "Invalid declaration at profile:"),
            ("just", {"providerPin": "missing.json"}, "reviewed, regular Git input"),
        ):
            with self.subTest(change=change):
                self.write_json(declaration, original_declaration | change)
                self.commit(environment)
                result = self.register(interface, target, environment, candidate)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)

        self.write_json(declaration, original_declaration)
        original_pin["source"]["revision"] = "1" * 40
        self.write_json(pin, original_pin)
        self.commit(environment)
        result = self.register("native", target, environment, candidate)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("exact pinned provider commit is unavailable", result.stderr)
        self.assertEqual(list(self.registrations.iterdir()), [])

    def test_refuses_to_omit_configuration_from_the_pinned_root(self):
        configurations = (
            ("just", "extra.tf", "locals { extra = true }\n"),
            ("native", "override.tf.json", "{}\n"),
            ("just", "main.tofu", "locals { extra = true }\n"),
            ("native", "override.tofu.json", "{}\n"),
            ("just", "terraform.tfvars", 'cluster_name = "other"\n'),
            ("native", "extra.auto.tfvars.json", '{"cluster_name":"other"}\n'),
        )
        for index, (interface, filename, content) in enumerate(configurations):
            with self.subTest(interface=interface, filename=filename):
                extra = self.provider / BASELINE / filename
                extra.write_text(content, encoding="utf-8")
                self.provider_revision = self.commit(self.provider)
                extra.unlink()
                owner = f"stargazer-{index}"
                target, environment, candidate = self.prepare_target(owner, f"{owner}-sandbox")
                result = self.register(interface, target, environment, candidate)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(
                    "Unsupported configuration in the pinned baseline root", result.stderr
                )
                self.assertFalse((self.registrations / owner).exists())

    def test_plan_refuses_missing_registration_changed_sources_and_wrong_identity(self):
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        missing = self.plan("just", target, environment)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("No registration exists", missing.stderr)
        result = self.register("native", target, environment, candidate)
        self.assertEqual(result.returncode, 0, result.stderr)

        _, wrong_checkout, _ = self.prepare_target("observatory", "stargazer-sandbox")
        result = self.plan("just", target, wrong_checkout)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("originally selected", result.stderr)

        declaration = environment / "targets/sandbox.json"
        original = declaration.read_bytes()
        declaration.write_bytes(original + b"\n")
        result = self.plan("native", target, environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("clean, reviewed environment checkout", result.stderr)
        self.git(environment, "update-index", "--assume-unchanged", "targets/sandbox.json")
        result = self.plan("just", target, environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("clean, reviewed environment checkout", result.stderr)
        self.git(environment, "update-index", "--no-assume-unchanged", "targets/sandbox.json")
        declaration.write_bytes(original)

        daemon = self.bin / "docker.id"
        daemon.write_text("different-daemon\n")
        result = self.plan("just", target, environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Docker daemon ID differs", result.stderr)
        daemon.unlink()
        (self.bin / "docker.containers").write_text("stargazer-sandbox-control-plane\n")
        result = self.plan("native", target, environment)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("reserved kind name is already in use", result.stderr)
        self.assertFalse((self.registrations / ".plans").exists())

    def test_plan_checks_exact_docker_names_and_cluster_labels(self):
        target, environment, candidate = self.prepare_target("stargazer", "lab")
        published = self.register("just", target, environment, candidate)
        self.assertEqual(published.returncode, 0, published.stderr)
        inventory = self.bin / "docker.containers"
        inventory.write_text("lab-east-control-plane lab-east\nlab-east-worker lab-east\n")
        for interface in ("just", "native"):
            with self.subTest(
                interface=interface, inventory="different cluster with a shared prefix"
            ):
                result = self.plan(interface, target, environment)
                self.assertEqual(result.returncode, 0, result.stderr)
        for interface, collision in (
            ("just", "lab-control-plane"),
            ("native", "lab-worker"),
            ("just", "renamed-container lab"),
            ("native", "renamed-container lab"),
        ):
            with self.subTest(interface=interface, collision=collision):
                inventory.write_text(f"{collision}\n")
                result = self.plan(interface, target, environment)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("reserved kind name is already in use", result.stderr)

    def test_plan_uses_only_the_selected_local_provider_mirror(self):
        self.config.write_text("provider_installation { direct {} }\n")
        target, environment, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        published = self.register("native", target, environment, candidate)
        self.assertEqual(published.returncode, 0, published.stderr)
        for interface in ("just", "native"):
            with self.subTest(interface=interface):
                result = self.plan(interface, target, environment)
                self.assertEqual(result.returncode, 0, result.stderr)
                config = Path(result.stdout.strip()).parent / "opentofu.tfrc"
                self.assertTrue(config.is_file(), "The plan must carry its own CLI configuration")
                self.assertEqual(config.stat().st_mode & 0o777, 0o600)
                self.assertEqual(
                    json.loads(config.read_text()),
                    {
                        "provider_installation": [
                            {
                                "filesystem_mirror": [
                                    {
                                        "path": str(self.mirror),
                                        "include": ["registry.terraform.io/elioseverojunior/kind"],
                                    }
                                ]
                            }
                        ]
                    },
                )
