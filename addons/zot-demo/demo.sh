#!/usr/bin/env bash
# The registry and backup store have separate lifecycles on the demo laptop.
set -euo pipefail
umask 077
here=$(cd -- "$(dirname -- "$0")" && pwd)
state="${XDG_STATE_HOME:-$HOME/.local/state}/perfeng/zot-226"
cluster=perfeng-zot-226
bucket=perfeng-demo-zot-backups
store=perfeng-zot-226-backups
node=kindest/node:v1.35.0@sha256:452d707d4862f52530247495d180205e029056831160e22870e37e3f6c1ac31f
weed=ghcr.io/chrislusf/seaweedfs@sha256:ce9e796f1fe6f06968f4c04bdaf8f678dad9c8acdfef3d244133d71bfa6bf882
action=${1:-plan}
case "$action" in
  plan) echo "Local kind/$cluster, TLS localhost:15443; SeaweedFS/$store, TLS localhost:18334, separate Docker volume. No cloud account."; exit 0 ;;
  prepare|deploy|publish|backup|verify|restore) ;;
  *) echo "Use plan, prepare, deploy, publish, backup, verify or restore." >&2; exit 2 ;;
esac
[[ ${2:-} == --execute ]] || { echo "Live action requires --execute" >&2; exit 2; }
case "${DOCKER_HOST:-$(docker context inspect --format '{{.Endpoints.docker.Host}}')}" in
  unix://*) ;;
  *) echo 'The demo requires a local Docker socket' >&2; exit 1 ;;
esac
mkdir -p "$state"/{private,bootstrap,evidence}
cd "$state"
exec 9>.operator-lock
flock -n 9 || { echo "Another demo operation is active" >&2; exit 1; }
if [[ -f private/active-cluster ]]; then
  read -r cluster < private/active-cluster
  [[ $cluster == perfeng-zot-226-recovery ]] || { echo "Invalid active cluster" >&2; exit 1; }
fi
use_context() {
  export KUBECONFIG="$state/private/kubeconfig"
  uidfile=private/cluster.uid
  if [[ $cluster == perfeng-zot-226-recovery ]]; then
    export KUBECONFIG="$state/private/recovery-kubeconfig"
    uidfile=private/recovery.uid
  fi
}
use_context
bin="$state/bootstrap/bin"
mkdir -p "$bin"
export PATH="$bin:$PATH"
repo=localhost:15443/alpha/releases
endpoint=https://localhost:18334/$bucket
chart_digest=170cd6ae89f49c7c5365a4072f8ac887c11fa0f1c0a3378222b75091afa44560
die() { echo "$*" >&2; exit 1; }
fetch() {
  local url=$1 file=$2 digest=$3
  if [[ ! -f $file ]]; then
    curl -fsSL --retry 2 --max-time 180 "$url" -o "$file.part"
    printf '%s  %s\n' "$digest" "$file.part" | sha256sum -c --status || die "Download checksum mismatch: $file"
    mv "$file.part" "$file"
  fi
  printf '%s  %s\n' "$digest" "$file" | sha256sum -c --status || die "Checksum mismatch: $file"
}
tools() {
  [[ $(uname -sm) == 'Linux x86_64' ]] || die 'The pinned demo tools require Linux amd64'
  fetch https://kind.sigs.k8s.io/dl/v0.31.0/kind-linux-amd64 "$bin/kind" eb244cbafcc157dff60cf68693c14c9a75c4e6e6fedaf9cd71c58117cb93e3fa
  fetch https://dl.k8s.io/release/v1.35.0/bin/linux/amd64/kubectl "$bin/kubectl" a2e984a18a0c063279d692533031c1eff93a262afcc0afdc517375432d060989
  fetch https://get.helm.sh/helm-v4.1.4-linux-amd64.tar.gz bootstrap/helm.tgz 70b2c30a19da4db264dfd68c8a3664e05093a361cefd89572ffb36f8abfa3d09
  fetch https://github.com/oras-project/oras/releases/download/v1.3.0/oras_1.3.0_linux_amd64.tar.gz bootstrap/oras_1.3.0_linux_amd64.tar.gz 6cdc692f929100feb08aa8de584d02f7bcc30ec7d88bc2adc2054d782db57c64
  tar -xzf bootstrap/helm.tgz -C "$bin" --strip-components=1 linux-amd64/helm
  tar -xzf bootstrap/oras_1.3.0_linux_amd64.tar.gz -C "$bin" oras
  chmod 700 "$bin"/{kind,kubectl,helm,oras}
  fetch https://github.com/project-zot/helm-charts/releases/download/zot-0.1.137/zot-0.1.137.tgz bootstrap/zot.tgz "$chart_digest"
}
k() { kubectl --context "kind-$cluster" --request-timeout=30s "$@"; }
check_cluster() {
  [[ $(kubectl config current-context) == "kind-$cluster" ]] || die 'Dedicated kubeconfig mismatch'
  [[ $(k get nodes -o name) == "node/$cluster-control-plane" ]] || die 'Registry node mismatch'
  local identity
  identity=$(k get ns kube-system -o jsonpath='{.metadata.uid}')
  [[ $identity == "$(cat "$uidfile")" ]] || die 'Registry UID mismatch'
}
leaf() {
  local name=$1
  if [[ ! -f private/$name.key && ! -f private/$name.crt ]]; then
    openssl req -newkey rsa:2048 -nodes -subj '/CN=localhost' -keyout "private/$name.key" -out "private/$name.csr" 2>/dev/null
    printf 'subjectAltName=DNS:localhost,IP:127.0.0.1\nextendedKeyUsage=serverAuth\n' > private/leaf.ext
    openssl x509 -req -in "private/$name.csr" -CA bootstrap/ca.crt -CAkey private/ca.key -CAcreateserial -days 90 -extfile private/leaf.ext -out "private/$name.crt"
  fi
  openssl verify -CAfile bootstrap/ca.crt "private/$name.crt" >/dev/null
}
identities() {
  if [[ ! -f private/ca.key && ! -f bootstrap/ca.crt ]]; then
    openssl req -x509 -newkey rsa:3072 -nodes -days 365 -addext 'keyUsage=critical,keyCertSign,cRLSign' -subj '/CN=zot demo CA' -keyout private/ca.key -out bootstrap/ca.crt 2>/dev/null
  fi
  leaf tls
  leaf bucket
  [[ -f private/htpasswd ]] || python3 "$here/material.py" registry private
  [[ -f private/s3.json ]] || python3 "$here/material.py" bucket private
}
s3() {
  local role=$1; shift
  curl -sS --connect-timeout 5 --max-time 120 --aws-sigv4 aws:amz:us-east-1:s3 --cacert bootstrap/ca.crt --config "private/s3-$role.curl" "$@"
}
owned() {
  [[ $(docker "$1" inspect -f '{{index .Labels "zot.demo.owner"}}' "$store" 2>/dev/null) == "$state" ]]
}
bucket_up() {
  if ! docker volume inspect "$store" >/dev/null 2>&1; then docker volume create --label "zot.demo.owner=$state" "$store" >/dev/null; fi
  owned volume || die 'Backup volume ownership mismatch'
  if ! docker network inspect "$store" >/dev/null 2>&1; then docker network create --label "zot.demo.owner=$state" "$store" >/dev/null; fi
  owned network || die 'Backup network ownership mismatch'
  if docker container inspect "$store" >/dev/null 2>&1; then
    [[ $(docker inspect -f '{{index .Config.Labels "zot.demo.owner"}}' "$store") == "$state" ]] || die 'Backup container ownership mismatch'
    docker start "$store" >/dev/null
  else
    docker run -d --name "$store" --label "zot.demo.owner=$state" --network "$store" \
      -p 127.0.0.1:18334:8334 -v "$store:/data" \
      -v "$state/private/s3.json:/run/s3.json:ro" -v "$state/private/bucket.key:/run/bucket.key:ro" -v "$state/private/bucket.crt:/run/bucket.crt:ro" \
      "$weed" server -dir=/data -ip=127.0.0.1 -ip.bind=127.0.0.1 -s3 -s3.ip.bind=0.0.0.0 \
      -s3.config=/run/s3.json -s3.port.https=8334 -s3.key.file=/run/bucket.key -s3.cert.file=/run/bucket.crt \
      -master.volumeSizeLimitMB=128 -volume.max=4 >/dev/null
  fi
  local code
  for _ in {1..45}; do
    code=$(s3 setup -I -o /dev/null -w '%{http_code}' "$endpoint" 2>/dev/null) || { sleep 1; continue; }
    case "$code" in 200) return;; 404) s3 setup -f -X PUT "$endpoint"; return;; 403) die 'Bucket setup identity denied';; esac
    sleep 1
  done
  die 'Bucket readiness timeout'
}
cluster_up() {
  if ! kind get clusters | grep -Fxq "$cluster"; then
    [[ ! -e $uidfile ]] || die 'Registered cluster is missing. Review recovery before creating another.'
    kind create cluster --name "$cluster" --image "$node" --config "$here/kind.yaml" --kubeconfig "$KUBECONFIG" --wait 120s
    k get ns kube-system -o jsonpath='{.metadata.uid}' > "$uidfile"
  fi
  check_cluster
  k get ns zot >/dev/null 2>&1 || k create ns zot
  if ! k -n zot get secret registry-access >/dev/null 2>&1; then
    k -n zot create secret generic registry-access --from-file=private/tls.crt --from-file=private/tls.key --from-file=private/htpasswd
  fi
  helm upgrade --install zot bootstrap/zot.tgz -f "$here/values.yaml" --namespace zot --kube-context "kind-$cluster" --wait --timeout 150s "$@"
}
registry() {
  local role=$1; shift
  oras "$@" --plain-http=false --ca-file "$state/bootstrap/ca.crt" --registry-config "$state/private/alpha-$role.json"
}
resolve() { registry reader resolve "$repo:$1"; }
publish() (
  check_cluster
  cd evidence
  printf 'Synthetic shared workload for qualification run 226\n' | gzip -n > shared.gz
  if ! resolve shared >/dev/null 2>&1; then
    registry publisher push "$repo:shared" --artifact-type application/vnd.perfeng.synthetic.workload.v1 shared.gz:application/vnd.oci.image.layer.v1.tar+gzip
  fi
  local layer
  layer="sha256:$(sha256sum shared.gz | cut -d' ' -f1)"
  registry reader manifest fetch "$repo:shared" | jq -e --arg d "$layer" '.layers[0].digest == $d' >/dev/null
  : > releases.next
  for rel in a1 a2; do
    printf '{"synthetic":true,"release":"%s"}\n' "$rel" > "$rel.json"
    if ! registry reader resolve "$repo:$rel" >/dev/null 2>&1; then
      registry publisher push "$repo:input-$rel" "$rel.json:application/json"
      registry publisher manifest index create "$repo:$rel" shared "input-$rel"
    fi
    digest=$(resolve "$rel")
    if ! ref=$(resolve "attestation-$rel" 2>/dev/null); then
      printf '{"_type":"https://in-toto.io/Statement/v1","subject":[{"name":"%s","digest":{"sha256":"%s"}}],"predicateType":"urn:perfeng:synthetic","predicate":{"fixture":true}}\n' "$rel" "${digest#sha256:}" > "$rel-attestation.json"
      registry publisher attach --distribution-spec v1.1-referrers-api --artifact-type application/vnd.in-toto+json --export-manifest "$rel-ref.json" "$repo@$digest" "$rel-attestation.json:application/vnd.in-toto+json"
      ref="sha256:$(sha256sum "$rel-ref.json" | cut -d' ' -f1)"
      registry publisher tag "$repo@$ref" "attestation-$rel"
    fi
    registry reader discover --distribution-spec v1.1-referrers-api --format json "$repo@$digest" | jq -e --arg d "$ref" '..|objects|select(.digest? == $d)' >/dev/null
    printf '%s %s %s\n' "$rel" "$digest" "$ref" >> releases.next
  done
  if [[ -f releases.txt ]]; then cmp releases.txt releases.next; fi
  mv releases.next releases.txt
  local beta=localhost:15443/beta/releases:control
  local beta_auth=(--plain-http=false --ca-file "$state/bootstrap/ca.crt" --registry-config "$state/private/beta-publisher.json")
  if ! oras resolve "${beta_auth[@]}" "$beta" >/dev/null 2>&1; then
    oras push "${beta_auth[@]}" "$beta" a1.json:application/json
  fi
  python3 "$here/material.py" access "$state"
)
disk_path() {
  local pv path
  pv=$(k -n zot get pvc zot-pvc-zot-0 -o jsonpath='{.spec.volumeName}')
  path=$(k get pv "$pv" -o jsonpath='{.spec.hostPath.path}')
  [[ $pv == pvc-* && $path == "/var/local-path-provisioner/${pv}_zot_zot-pvc-zot-0" ]] || die 'Unexpected registry volume'
  echo "$path"
}
resume_registry() { k -n zot scale sts zot --replicas=1 && k -n zot rollout status sts/zot --timeout=120s; }
snapshot() (
  check_cluster
  local disk
  disk=$(disk_path)
  trap 'resume_registry || exit 1' EXIT
  k -n zot scale sts zot --replicas=0
  k -n zot wait --for=delete pod/zot-0 --timeout=90s
  docker exec "$cluster-control-plane" tar -C "$disk" -czf - . > "$1/registry.tar.gz"
)
readback() {
  local digest=$1 dest=$2
  [[ $digest =~ ^[0-9a-f]{64}$ ]] || die 'Invalid recovery point'
  s3 reader -f "$endpoint/points/$digest.tgz" -o "$dest"
  printf '%s  %s\n' "$digest" "$dest" | sha256sum -c --status || die 'Backup digest mismatch'
  python3 "$here/material.py" verify "$dest" evidence/releases.txt
}
backup() (
  local work digest status
  work=$(mktemp -d "$state/evidence/point.XXXXXXXX")
  mkdir "$work/files"
  cp bootstrap/{ca.crt,zot.tgz} "$here"/{values.yaml,kind.yaml} evidence/releases.txt "$work/files"
  snapshot "$work/files"
  tar -C "$work/files" -czf "$work/point.tgz" .
  digest=$(sha256sum "$work/point.tgz" | cut -d' ' -f1)
  status=$(s3 writer -H 'If-None-Match: *' -T "$work/point.tgz" -o /dev/null -w '%{http_code}' "$endpoint/points/$digest.tgz")
  [[ $status == 200 || $status == 412 ]] || die "Backup PUT failed ($status)"
  readback "$digest" "$work/readback.tgz"
  status=$(s3 reader -T /dev/null -o /dev/null -w '%{http_code}' "$endpoint/reader-denial-probe")
  [[ $status == 403 ]] || die "Backup reader write denial failed ($status)"
  printf '%s\n' "$digest" > evidence/latest.next
  mv evidence/latest.next evidence/latest
  rm -r -- "$work"
  echo "Verified local S3 recovery point $digest"
)
verify() (
  local work
  work=$(mktemp "$state/evidence/readback.XXXXXXXX")
  trap 'rm -f -- "$work"' EXIT
  readback "$(cat evidence/latest)" "$work"
)
restore() (
  # Explicit rehearsal only. Keep the original cluster stopped and recoverable.
  check_cluster
  [[ $cluster == perfeng-zot-226 ]] || die 'A recovery cluster is already active'
  if kind get clusters | grep -Fxq perfeng-zot-226-recovery; then die 'Existing recovery cluster needs operator review'; fi
  local started work disk original_pv
  verify
  original_pv=$(k -n zot get pvc zot-pvc-zot-0 -o jsonpath='{.spec.volumeName}')
  resolve a2 >/dev/null
  docker stop -t 10 "$cluster-control-plane" >/dev/null
  if resolve a2 >/dev/null 2>&1; then die 'Original registry still reachable'; fi
  started=$(date +%s)
  work=$(mktemp -d "$state/evidence/restore.XXXXXXXX")
  echo "$started" > "$work/first-failed-pull.utc-epoch"
  readback "$(cat evidence/latest)" "$work/point.tgz"
  for input in ca.crt zot.tgz; do
    tar -xOzf "$work/point.tgz" "./$input" | cmp - "bootstrap/$input" || die "Recovery input differs: $input"
  done
  for input in kind.yaml values.yaml; do
    tar -xOzf "$work/point.tgz" "./$input" | cmp - "$here/$input" || die "Recovery configuration differs: $input"
  done
  tar -xOzf "$work/point.tgz" ./registry.tar.gz > "$work/data.tgz"
  cluster=perfeng-zot-226-recovery
  use_context
  cluster_up --set service.type=ClusterIP --set service.nodePort=null
  disk=$(disk_path)
  [[ $(k -n zot get pvc zot-pvc-zot-0 -o jsonpath='{.spec.volumeName}') != "$original_pv" ]] || die 'Restore reused the original PV'
  k -n zot scale sts zot --replicas=0
  k -n zot wait --for=delete pod/zot-0 --timeout=90s
  docker exec -i "$cluster-control-plane" tar -C "$disk" -xzf - < "$work/data.tgz"
  cluster_up --set service.type=NodePort --set service.nodePort=30500
  while read -r tag digest ref; do
    [[ $(resolve "$tag") == "$digest" ]] || die 'Restored tag mismatch'
    oras cp --from-plain-http=false --from-ca-file bootstrap/ca.crt --from-registry-config private/alpha-reader.json --to-oci-layout "$repo@$digest" "$work/$tag:verified"
    oras cp --from-plain-http=false --from-ca-file bootstrap/ca.crt --from-registry-config private/alpha-reader.json --to-oci-layout "$repo@$ref" "$work/$tag-ref:verified"
    registry reader discover --format json "$repo@$digest" | jq -e --arg d "$ref" '..|objects|select(.digest? == $d)' >/dev/null
  done < evidence/releases.txt
  python3 "$here/material.py" access "$state"
  local elapsed=$(( $(date +%s) - started ))
  echo "$elapsed" > "$work/elapsed-seconds"
  printf '%s\n' "$cluster" > private/active-cluster.next
  mv private/active-cluster.next private/active-cluster
  echo "Recovered registry and verified digests, referrers and access in $elapsed seconds"
  (( elapsed <= 7200 )) || die 'Two-hour recovery target missed'
)
case "$action" in
  prepare) tools; identities; bucket_up; cluster_up; publish; backup ;;
  deploy) tools; identities; bucket_up; cluster_up ;;
  publish) publish ;;
  backup) backup ;;
  verify) verify ;;
  restore) restore ;;
esac
