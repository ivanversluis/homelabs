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
| 1 ([PR #527](https://github.com/ivanversluis/homelabs/pull/527)) | `ghcr.io/lukegus/termix:2.9.1` | Back up the data, verify volume capacity, then deploy and sign in as every existing user |
| 2 (final-version change) | `ghcr.io/termix-ssh/termix:26.12.2` | Only after stage 1 acceptance and another verified backup |

### Before merging stage 1

Use a separate management session (not a shell inside Termix), since the
single-replica Recreate deployment will be unavailable during migration.
Check worker disk capacity in Longhorn before reserving extra space, and
ensure the current PVC is healthy and can be expanded. The
`longhorn-worker` StorageClass supports expansion and uses two replicas.
Stage 1 targets 2 GiB (from 100 MiB) as a starting allocation for a small
installation; upstream recommends 5 GB for a general server. Check free disk
space before migrating and monitor actual usage. Never shrink or recreate
the PVC. If its live request is already larger than 2 GiB, update the stage 1 change
to match or exceed that size before proceeding.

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
in stage 1. Do not patch if the live request is already 2 GiB.

```bash
kubectl -n termix patch pvc termix-pvc --type=merge \
  -p '{"spec":{"resources":{"requests":{"storage":"2Gi"}}}}'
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

Only make the final-version PR ready after confirming all stage 1 gates,
including every user's sign-in and the second quiesced backup. If the bridge
has not been deployed and accepted, stop. A backup from before stage 1 is
not a substitute for the post-migration backup.

The version-pinned standard image includes SSH and SSO plugins. It keeps
`PORT=3000`, the existing Service, PVC, legacy Authentik callback and
ExternalSecret settings. The upstream image launches as root to prepare
`/app/data` and then isolates plugin users; the container drops the default
capabilities and adds only the six documented by upstream
([Docker setup](https://docs.termix.site/install/server/docker/)).
The root filesystem remains writable for the vendor entrypoint; this is
an intentional compatibility exception, not privileged execution.
No NET_ADMIN or additional network-policy egress is granted.

After merging the final-version PR and verifying that Flux has fetched
the merged revision:

```bash
flux reconcile kustomization termix -n flux-system --with-source
kubectl -n termix rollout status deployment/termix --timeout=16m
kubectl -n termix get deployment termix -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}'
kubectl -n termix get pods -l app=termix
kubectl -n termix top pods
kubectl -n termix exec deploy/termix -- df -h /app/data
kubectl -n termix port-forward svc/termix 13000:3000
```

With the port-forward running, check both upstream backend health endpoints
in another management shell:

```bash
curl -fsS http://127.0.0.1:13000/health/live
curl -fsS http://127.0.0.1:13000/health/ready
```

Confirm OIDC returns to the same existing accounts and verify saved hosts,
credentials and SSH connections. The health checks are not a substitute
for these functional checks. Check the Plugins page for incompatible
plugins, upgrade separately installed plugins only after core is upgraded,
and review any new capabilities. The standard image works offline;
downloading additional plugins may require a separate reviewed egress policy.
Monitor plugin memory and storage consumption.

### Rollback

A Git revert or changing the image tag alone is **not** a data rollback after
a schema migration. Suspend Flux, stop Termix, restore the complete verified
backup made before the failed stage (including its keys and database), and
restore that stage's prior image in Git before resuming Flux. Retain the
expanded PVC size in Git; Kubernetes cannot shrink it. Verify the restored
volume and login before reopening the service.
