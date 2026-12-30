#!/usr/bin/env bash
# Benign, unauthenticated checks; no automatic mutations. Confirm Hubble verdicts too.
set -euo pipefail
[[ -n "${WSL_DISTRO_NAME:-}" ]] && grep -qi microsoft /proc/sys/kernel/osrelease || { echo "WSL lab only"; exit 1; }
k() { sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config -n cilium-rehearsal "$@"; }
[[ $(sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config get nodes -o name | grep -c '^node/') == 1 ]] || { echo "Single-node lab only"; exit 1; }
ca=/etc/cilium-lab/ca.crt
req() {
  local pod=$1 method=$2 url=$3
  k exec "$pod" -c curl -- curl --noproxy '*' --cacert "$ca" -sS -o /dev/null -w '%{http_code}'     --connect-timeout 5 --max-time 12 --request "$method" "$url"
}
expect() {
  local expected=$1 name=$2 pod=$3 method=$4 url=$5 actual
  actual=$(req "$pod" "$method" "$url") || { echo "FAIL $name: transport/TLS failure instead of required HTTP $expected"; exit 1; }
  [[ "$actual" == "$expected" ]] || { echo "FAIL $name: expected $expected got $actual"; exit 1; }
  echo "HTTP $actual $name (confirm policy verdict in Hubble)"
}
blocked() {
  local name=$1 pod=$2 method=$3 url=$4 actual rc=0
  actual=$(req "$pod" "$method" "$url") || rc=$?
  # Only transport timeout or connect failure qualifies; TLS, DNS and API errors do not.
  [[ "$actual" == 000 && ( "$rc" == 7 || "$rc" == 28 ) ]] || {
    echo "FAIL $name: rc=$rc HTTP=$actual (must demonstrate L3/L4 deny)"; exit 1;
  }
  echo "Transport blocked $name (confirm dropped verdict in Hubble)"
}
api=https://api.github.com
expect 200 approved-repository github-reader GET "$api/repos/octocat/Hello-World"
expect 403 unauthorized-repository github-reader GET "$api/repos/octocat/Spoon-Knife"
expect 403 unauthorized-method github-reader POST "$api/repos/octocat/Hello-World"
expect 403 graphql-denied github-reader POST "$api/graphql"
blocked wrong-workload no-github GET "$api/repos/octocat/Hello-World"
blocked alternate-transport github-reader GET https://github.com:22/octocat/Hello-World
k exec github-reader -c git -- git -c http.sslCAInfo="$ca" -c http.sslVerify=true ls-remote https://github.com/octocat/Hello-World.git HEAD
echo "Approved git ls-remote succeeded"
if k exec github-reader -c git -- git -c http.sslCAInfo="$ca" -c http.sslVerify=true ls-remote https://github.com/octocat/Spoon-Knife.git HEAD; then
  echo "FAIL unauthorized Git repository was reachable"; exit 1
fi
echo "Unauthorized git failed; verify L7 HTTP 403 (not unrelated error)."
echo "Client checks complete. Human verdict and remaining matrix checks are required."
