#!/usr/bin/env bash
# Create disposable lab-only keys in a private temporary directory; never Git.
set -euo pipefail
[[ -n "${WSL_DISTRO_NAME:-}" ]] && grep -qi microsoft /proc/sys/kernel/osrelease || { echo "WSL lab only"; exit 1; }
k() { sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config "$@"; }
[[ $(k get nodes -o name | grep -c '^node/') == 1 ]] || { echo "Single-node lab only"; exit 1; }
k get namespace cilium-rehearsal >/dev/null
k -n kube-system get ds cilium >/dev/null
read -r -p "Type LAB CERTIFICATES to create disposable CA and leaf Secrets: " consent
[[ "$consent" == "LAB CERTIFICATES" ]] || exit 1
umask 077
dir=$(mktemp -d)
trap 'rm -rf -- "$dir"' EXIT
cd "$dir"
openssl req -x509 -newkey rsa:3072 -nodes -days 2 -sha256   -subj '/CN=Cilium disposable rehearsal CA'   -addext 'basicConstraints=critical,CA:TRUE,pathlen:0'   -addext 'keyUsage=critical,keyCertSign,cRLSign' -keyout ca.key -out ca.crt
for name in api.github.com github.com; do
  openssl req -new -newkey rsa:2048 -nodes -subj "/CN=$name" -keyout "$name.key" -out "$name.csr"
  printf 'subjectAltName=DNS:%s\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n' "$name" > "$name.ext"
  openssl x509 -req -in "$name.csr" -CA ca.crt -CAkey ca.key -CAcreateserial -days 2 -sha256 -extfile "$name.ext" -out "$name.crt"
  openssl verify -CAfile ca.crt -verify_hostname "$name" "$name.crt"
done
test -s /etc/ssl/certs/ca-certificates.crt
# create (not replace); on partial failure remove only these named lab objects after review.
k -n kube-system create secret tls cilium-lab-api-tls --cert=api.github.com.crt --key=api.github.com.key
k -n kube-system create secret tls cilium-lab-git-tls --cert=github.com.crt --key=github.com.key
k -n kube-system create secret generic cilium-lab-upstream-ca --from-file=ca.crt=/etc/ssl/certs/ca-certificates.crt
k -n cilium-rehearsal create configmap cilium-lab-client-ca --from-file=ca.crt=ca.crt
echo "Lab trust created; private temporary key files removed on exit. Never import this CA into WSL/Windows system trust."
