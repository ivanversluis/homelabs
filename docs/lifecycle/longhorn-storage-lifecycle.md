# Longhorn storage lifecycle

## Protection model

The existing daily/weekly/monthly remote volume backup jobs (7/4/6) and PVCs, storage classes, replica counts and backup target are unchanged. Local snapshots and remote backups are distinct. Never remove raw replica files, backupstore blocks or system backup CRs to reclaim worker SSD usage. A completed backup is not a tested restore.

A monthly **configuration-only** system backup (2 retained, volume-backup-policy disabled) complements normal volume backups; it does not replace independent etcd/Vault recovery checkpoints or verified volume backups. Validate system backup restore separately. Existing manually created recovery points are not cleanup targets.

## Monitor before enabling maintenance

The existing per-manager scrape provides last successful backup timestamp, backup state and actual per-replica bytes. Grafana alerts at 36h (including zero/missing timestamp for observed bound PVCs), backup Error and per-replica allocation >125% of provisioned capacity. Detached volumes may intentionally miss backups: review those alerts, do not disable globally. An absent metric is not a successful backup. Metrics do not prove the backup target contents or actual restore success. A Job Complete is not proof every volume backup succeeded.

```bash
kubectl -n longhorn-system get backups.longhorn.io --sort-by=.status.backupCreatedAt -o custom-columns='BACKUP:.metadata.name,VOLUME:.status.volumeName,DATE:.status.backupCreatedAt,STATE:.status.state'
kubectl -n longhorn-system get backuptargets.longhorn.io -o custom-columns='NAME:.metadata.name,AVAILABLE:.status.available,SYNC:.status.lastSyncedAt'
kubectl -n longhorn-system get cronjobs,jobs
kubectl -n longhorn-system get systembackups.longhorn.io
```

Inspect individual recurring-job logs promptly; failed Backup CRs and completed pod logs can expire. Do not change backup execution timeout blindly: establish the cause from a fresh manual backup and manager logs. If a target is unavailable or backup age is stale, investigate NFS connectivity, free capacity, permissions and Longhorn logs; do not delete recovery points. Verify the newest backup in the UI and test restoration to an isolated volume before enabling deletion.

## Guarded automatic retention (Semaphore)

Use the existing control-tower runner, playbook `playbooks/102-longhorn-prometheus-retention.yml`, limit `control_plane` (one host only). The script defaults to audit-only. It resolves the bound Prometheus PVC to its volume dynamically, requires a fresh completed backup (36h), target availability, healthy attached volume, desired running RW replicas, schedulable disks with nominal volume size + 15 GiB headroom, and no active/failed purge. It retains the two newest local snapshots and removes at most one older **daily/weekly/monthly backup-associated** snapshot per run, only if a matching completed backup exists. Manual, CSI and system snapshots are never automatic candidates. It uses the Longhorn `backup-volume` metadata label to identify in-progress backups even before `status.volumeName` is populated, blocks unknown active ownership, and accepts only completed backups confirmed for the default target. It intentionally fails closed if metadata is incomplete. Run on demand initially. After confirming restore and dry-run output, set the Semaphore task environment variable `STORAGE_LIFECYCLE_APPLY=true` and schedule once daily at 10:00 UTC equivalent in the configured Semaphore timezone. Apply repeats preflight immediately before deletion, but it does not lock Longhorn against concurrent backup creation. Do not allow overlapping executions; do not run during backup/rebuild. Disable the schedule on failure. No remote backup deletion, PVC changes or replica removal occurs.

## Opt-in native cleanup and trim

Native jobs are defined in the existing recurring-jobs Flux boundary but have no default group. Do **not** enable while backup freshness is unresolved. After successful restore validation and audit preflight, check the volume's `unmapMarkSnapChainRemoved` and global Remove Snapshots During Filesystem Trim setting; require disabled behavior. Add the maintenance group without dropping the default backup group:

```bash
VOL=$(kubectl -n observability get pvc prometheus-data -o jsonpath='{.spec.volumeName}')
kubectl -n longhorn-system get volumes.longhorn.io "$VOL" -o jsonpath='{.metadata.labels}{"\\n"}{.spec.unmapMarkSnapChainRemoved}{"\\n"}'
kubectl -n longhorn-system get settings.longhorn.io remove-snapshots-during-filesystem-trim -o jsonpath='{.value}{"\\n"}'
kubectl -n longhorn-system label volumes.longhorn.io "$VOL" recurring-job-group.longhorn.io/default=enabled recurring-job-group.longhorn.io/prometheus-maintenance=enabled --overwrite
```

If PVC is configured as recurring job source, make the equivalent label changes there instead, preserving all existing labels. Native cleanup purges eligible already-removed/system snapshots daily; trim runs Tuesdays 14:00 UTC. Native jobs do not implement per-run custom preflight; keep disabled until validated, and remove maintenance group immediately on backup or disk health alert. To disable, remove only `recurring-job-group.longhorn.io/prometheus-maintenance` from the actual source; preserve default backups. Never use global snapshot-delete or automatic trim snapshot removal.

## Deployment and acceptance

1. Merge dashboard PR and sync Grafana. Reconcile observability and longhorn-recurring-jobs; restart Grafana (alert ConfigMap is subPath-mounted). Existing alert UIDs are unchanged.
2. Verify alert expressions in Explore and dashboard panels, especially zero/missing last-backup timestamp and per-replica actual bytes. Physical total is estimated from running replica count. Live filesystem usage comes from kubelet and may be absent for unmounted volumes.
3. Verify new system backup reaches Ready when scheduled. Use separate restore tests and retain old manually named recovery checkpoints until retired deliberately.
4. Verify current daily/weekly/monthly backup jobs and the actual backup timestamps. Run the retention playbook in audit mode; obtain approval before enabling deletion or maintenance groups.
5. After any deletion, verify volume stays healthy, purge completes, snapshot count and actual bytes fall as appropriate, and remote backups remain recoverable.
