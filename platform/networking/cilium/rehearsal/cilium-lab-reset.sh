#!/usr/bin/env bash
# Destructive, strictly local single-node WSL MicroK8s. Never uses generic kubectl.
set -euo pipefail
[[ -n "${WSL_DISTRO_NAME:-}" ]] && grep -qi microsoft /proc/sys/kernel/osrelease || {
  echo "STOP: must be run inside the intended disposable WSL2 distribution." >&2; exit 1;
}
[[ "$(ps -p 1 -o comm=)" == systemd ]] || { echo "STOP: systemd required"; exit 1; }
command -v microk8s >/dev/null
sudo timeout 120 microk8s status --wait-ready
nodes=$(sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config get nodes -o name)
[[ $(printf '%s\n' "$nodes" | grep -c '^node/') == 1 ]] || { echo "STOP: not a single-node lab"; exit 1; }
printf 'WSL distribution: %s\nLocal MicroK8s node: %s\n' "$WSL_DISTRO_NAME" "$nodes"
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config get ns
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config get pods,pvc -A
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config get pv
echo "DESTRUCTIVE: deletes this MicroK8s cluster's resources, authentication, addons and storage."
echo "Do not proceed without an external WSL export/backup and confirmation the cluster contains no wanted data."
read -r -p "Type RESET $WSL_DISTRO_NAME to continue: " confirmation
[[ "$confirmation" == "RESET $WSL_DISTRO_NAME" ]] || { echo "Aborted"; exit 1; }
sudo microk8s reset --destroy-storage
sudo timeout 180 microk8s status --wait-ready
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config get nodes
sudo microk8s kubectl --kubeconfig=/var/snap/microk8s/current/credentials/client.config get pods -A
echo "Reset done. Verify Calico baseline and no old workloads/volumes before continuing."
