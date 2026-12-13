#!/usr/bin/env bash
# Test the rendered MCPO workload on a disposable Kind cluster, never the homelab.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
tmp="$(mktemp -d)"
cluster="mcpo-ci-$$"
export KUBECONFIG="$tmp/kubeconfig"
pf_pid=""
cluster_started=false

cleanup() {
  local status=$?
  trap - EXIT
  if [[ -n "$pf_pid" ]]; then
    kill "$pf_pid" 2>/dev/null || true
    wait "$pf_pid" 2>/dev/null || true
  fi
  if [[ "$cluster_started" == true ]]; then
    if (( status != 0 )); then
      kubectl -n ai get pods -o wide || true
      kubectl -n ai describe deployment kubernetes-mcpo || true
      kubectl -n ai logs deployment/kubernetes-mcpo -c mcpo --tail=100 || true
      kubectl -n ai logs deployment/kubernetes-mcpo -c mcpo --previous --tail=100 || true
      [[ ! -f "$tmp/port-forward.log" ]] || cat "$tmp/port-forward.log"
    fi
    kind delete cluster --name "$cluster" || true
  fi
  rm -rf "$tmp"
  exit "$status"
}
trap cleanup EXIT

for tool in kind kubectl yq jq curl docker; do
  command -v "$tool" >/dev/null
done
kind version
kubectl version --client
kubectl kustomize "$root/services/gateway/kong/mcp-gateway/kubernetes-upstream" > "$tmp/rendered.yaml"
# Kong-specific CRs require the Kong controller; test the exact backend resources
# and generated ConfigMap independently of the ingress/authentication layer.
yq eval 'select(.kind == "ConfigMap" or .kind == "ServiceAccount" or .kind == "ClusterRole" or .kind == "ClusterRoleBinding" or .kind == "Role" or .kind == "RoleBinding" or .kind == "Deployment" or .kind == "Service")' "$tmp/rendered.yaml" > "$tmp/backend.yaml"
test -s "$tmp/backend.yaml"

# Only the disposable cluster receives credentials or resources.
cluster_started=true
kind create cluster --name "$cluster" --kubeconfig "$KUBECONFIG" --wait 120s
kubectl create namespace ai
kubectl create namespace mcpo-ci-evidence
key=mcpo-ci-only
kubectl -n ai create secret generic mcpo-api-key --from-literal=api-key="$key"
kubectl apply -f "$tmp/backend.yaml"
kubectl -n ai rollout status deployment/kubernetes-mcpo --timeout=420s

kubectl -n ai port-forward --address 127.0.0.1 svc/kubernetes-mcpo 18000:8000 > "$tmp/port-forward.log" 2>&1 &
pf_pid=$!
url=http://127.0.0.1:18000
curl --fail --silent --show-error --retry 20 --retry-connrefused --retry-delay 1 --max-time 10 \
  -H "Authorization: Bearer $key" "$url/openapi.json" > "$tmp/openapi.json"

# A listening HTTP socket alone is insufficient: require an initialized tool
# schema and ensure the read-only TOML configuration hides mutation tools.
jq -e '
  (.paths["/namespaces_list"].post != null)
  and ([.paths | keys[] | select(. == "/pods_delete" or . == "/pods_run" or . == "/pods_exec" or . == "/resources_create_or_update" or . == "/resources_scale" or . == "/resources_delete" or . == "/helm_install" or . == "/helm_uninstall")] | length == 0)
' "$tmp/openapi.json" >/dev/null

# Verify actual MCP execution against the cluster using the existing workload SA.
curl --fail-with-body --silent --show-error --max-time 45 \
  -X POST -H "Authorization: Bearer $key" -H "Content-Type: application/json" \
  --data '{}' "$url/namespaces_list" > "$tmp/result.json"
jq -e '[.. | strings | select(contains("mcpo-ci-evidence"))] | length > 0' "$tmp/result.json" >/dev/null

# A valid tool must also reject unauthenticated callers.
status="$(curl --silent --show-error --max-time 15 -o /dev/null -w '%{http_code}' \
  -X POST -H "Content-Type: application/json" --data '{}' "$url/namespaces_list")"
case "$status" in
  401|403) ;;
  *) echo "Unexpected unauthenticated tool response: $status" >&2; exit 1 ;;
esac
echo "MCPO startup, read-only schema, authenticated tool execution and authentication checks passed."
