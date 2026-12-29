# Termix Homelab runbook

## Upstream

- [Termix documentation](https://docs.termix.site/)
- [Source repository](https://github.com/Termix-SSH/Termix)
- [Upgrade instructions](https://docs.termix.site/install/updating/)
- [Backup and restore](https://docs.termix.site/install/backup/)
- [Server requirements](https://docs.termix.site/install/)
- [Required bridge release: 2.9.1](https://github.com/Termix-SSH/Termix/releases/tag/release-2.9.1-tag)
- [Target release: 26.12.2](https://github.com/Termix-SSH/Termix/releases/tag/v26.12.2)

## Deployment

The Kubernetes deployment is managed by the dedicated Flux Kustomization
`termix`. It keeps the existing ClusterIP service on TCP/3000, Kong ingress,
Cloudflare tunnel routing, Authentik OIDC settings (including the legacy
callback), Vault-backed ExternalSecret and Longhorn PVC mounted at `/app/data`.
The legacy Docker Compose file is not part of this Flux deployment; do not
assume its image tag reflects the Kubernetes database version.

## Staged upgrade from 2.0.0 to 26.12.2

Do **not** skip 2.9.1. Termix 26.10 and later refuse databases originating from
2.8 or older that have not been opened by 2.9. The bridge migrates features
into plugins; some user-specific encrypted data is migrated only when that
user signs in. This requires two separately reconciled GitOps revisions.

| Stage | Image | Gate |
| --- | --- | --- |
| 1 (this change) | `ghcr.io/lukegus/termix:2.9.1` | Back up the data, verify volume capacity, then deploy and sign in as every existing user |
| 2 (separate change) | `ghcr.io/termix-ssh/termix:26.12.2` | Only after stage 1 acceptance and another verified backup |

### Before merging stage 1

Use a separate management session (not a shell inside Termix), since the
single-replica Recreate deployment will be unavailable during migration.
Check worker disk capacity in Longhorn before reserving extra space, and
ensure the current PVC is healthy and can be expanded. The
`longhorn-worker` StorageClass supports expansion and uses two replicas.
The PVC starts at 500 MiB (`500Mi` in Kubernetes quantities), rather than
expanding to 2 GiB. This is a compact allocation; upstream recommends 5 GB for
a general server. Verify sufficient room for data, backup copies and plugins,
and monitor usage. Never shrink or recreate the PVC. If its live request is
already larger than 500 MiB, update the desired size to match or exceed it
before proceeding.

```bash
kubectl -n termix get deployment termix -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}'
kubectl -n termix get pvc termix-pvc
kubectl -n termix exec deploy/termix -- df -h /app/data
kubectl get storageclass longhorn-worker
kubectl top nodes
```

Confirm the image is still the pre-2.9 release. To avoid a migration starting
during an asynchronous PVC resize, temporarily suspend the Termix Flux
Kustomization, quiesce Termix, and make a verified Longhorn volume backup to
the configured backup target using the Longhorn UI. Back up the entire
`/app/data`, not only the database; it contains the encryption keys as well.
Retain the backup securely outside the pod and do not publish its contents.

```bash
flux suspend kustomization termix -n flux-system
kubectl -n termix scale deployment termix --replicas=0
kubectl -n termix get pods -l app=termix
```

Wait until no Termix pods remain; perform and verify the backup before
continuing. If needed, expand the existing PVC in place to the exact size
in this change. Do not patch if the live request is already 500 MiB.

```bash
kubectl -n termix patch pvc termix-pvc --type=merge \
  -p '{"spec":{"resources":{"requests":{"storage":"500Mi"}}}}'
kubectl -n termix scale deployment termix --replicas=1
kubectl -n termix rollout status deployment/termix --timeout=5m
kubectl -n termix get pvc termix-pvc
kubectl -n termix exec deploy/termix -- df -h /app/data
```

Verify the requested **and actual filesystem** capacity before proceeding.
If resize or backup fails, stop and resolve it; keep the old image and do
not resume reconciliation against the old smaller PVC specification.
If there is insufficient free space for the existing data, migration backup
and plugins, increase the capacity in Git before continuing.

### Deploy the bridge

After the stage 1 PR is merged and the Flux source contains that revision,
resume and reconcile:

```bash
flux reconcile source git flux-system -n flux-system
flux get sources git flux-system -n flux-system
# Verify the reported main revision includes the merged stage 1 PR before resuming.
flux resume kustomization termix -n flux-system
flux reconcile kustomization termix -n flux-system
kubectl -n termix rollout status deployment/termix --timeout=16m
kubectl -n termix get pods -l app=termix
kubectl -n termix top pods
kubectl -n termix exec deploy/termix -- df -h /app/data
```

The startup probe allows up to ten minutes for database initialization; it
uses the upstream `/health` endpoint instead of the frontend landing page.
The memory limit is 2 GiB and CPU limit 1 core, providing headroom for plugin
migration and startup.

Acceptance gates:

- Flux and the Deployment are ready, with the expected 2.9.1 image.
- All existing users sign in to 2.9.1 at least once; verify Authentik sign-in
  returns the existing account, not a duplicate.
- Verify saved hosts, encrypted credentials and a real SSH connection, plus
  each user's TOTP or other stored plugin data if used.
- Check pod restarts, storage headroom and memory usage. If remote desktop
  is used, note that 2.9.1 upstream Compose uses a guacd companion; remote
  desktop is outside the existing SSH-only deployment scope.
- Before stage 2, take a second verified quiesced backup as above, and restore
  the replica count when finished. Do not merge a latest-version image change
  until these gates pass.

### Stage 2

Use the separately reviewed, explicitly pinned upstream 26.12.2 standard
image (includes SSH and SSO plugins). Preserve `PORT=3000`, service, PVC,
existing Authentik callback and ExternalSecret settings. Review the
new startup and plugin sandbox permissions, use the new `/health/live` and
`/health/ready` endpoints, then validate Authentik, saved hosts and SSH again.
Upgrade any separately installed plugins after upgrading core; do not open
new network-policy egress without reviewing the requirement.

### Rollback

A Git revert or changing the image tag alone is **not** a data rollback after
a schema migration. Suspend Flux, stop Termix, restore the complete verified
backup made before the failed stage (including its keys and database), and
restore that stage's prior image in Git before resuming Flux. Retain the
expanded PVC size in Git; Kubernetes cannot shrink it. Verify the restored
volume and login before reopening the service.
