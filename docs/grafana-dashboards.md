# Grafana dashboard ownership

Dashboard definitions are managed exclusively in a dedicated Grafana Git Sync repository. This infrastructure repository owns the Grafana Deployment and PVC, data sources, Prometheus and Loki configuration, the signed dashboard plugin, OIDC, network policy, alert rules, contact points and notification policies.

## Ownership boundary

- Do not add dashboard JSON, dashboard ConfigMap generators, dashboard projection mounts or a classic dashboard file provider here.
- Keep the existing Grafana data source UIDs and alert dashboard UID/panel-ID contracts stable.
- Review dashboard changes and run their regression tests in the dashboard repository. Dashboard changes synchronize without a workload rollout.
- Git Sync does not manage Grafana alert rules, data sources or library panels. Keep those resources under their existing ownership.
- Git Sync connections and credentials are configured separately, not stored in this repository. A fresh Grafana database requires the connection and permissions to be restored or configured.

## Git Sync folder performance

Inline README rendering is disabled in `platform/observability/grafana/configmap.yaml`
using `[feature_toggles]` / `provisioning.readmes = false`. Markdown files remain
in Git; dashboard synchronization and editing are unchanged.

The Grafana configuration is mounted via `subPath`, so a ConfigMap change
requires a Grafana restart after Flux reconciliation:

```bash
flux reconcile kustomization observability -n flux-system --with-source
kubectl rollout restart deployment/grafana -n observability
kubectl rollout status deployment/grafana -n observability
```

Refresh the browser and verify that the synced folder no longer displays its
README and that dashboard pulls and saves still work. To revert, remove the
override (or set it to `true`), reconcile and restart.

## Discord alert notifications

The provisioned contact point uses the shared `homelab-discord` template group
in `platform/observability/grafana/alerting-contact-points-configmap.yaml`.
Firing and resolved instances are shown separately with severity indicators,
compact target labels, and masked Dashboard, Panel and Alert rule links. URLs
retain their original time range; links are omitted when not available.
Rule annotations `notification_detail`, `notification_value` and
`notification_threshold` provide concise, condition-specific context without
changing the evaluation logic. Reported values are shown when available;
resolved messages do not repeat firing-only actions or assert that a stale
series is healthy. Rules without these annotations use the existing description
or summary for firing notifications.

The template counts UTF-8 bytes conservatively and includes only complete
instance rows to stay below Discord's 2,000-character message limit. The
section counts include all instances; if details cannot fit, a notice directs
the reader to Grafana for the remaining instances. The native Grafana embed
and the existing routing, webhook secret and resolve setting are retained.

After Flux reconciles the ConfigMaps, restart Grafana using the commands above
(the alerting files are also mounted with `subPath`). In Grafana, preview the
notification template with firing, resolved, and mixed alert data, then send
a contact-point test notification to verify Discord's mobile presentation.
Do not paste webhook URLs or private endpoints into public issues or PRs.

## Migration and validation

Before removing a classic provider, prepare and validate the full dashboard catalogue in its new repository. Back up the Grafana database/PVC, dashboard exports, alert rules, folder permissions and library panels. Coordinate the cutover during a maintenance window: reconcile the infrastructure removal, verify legacy dashboard UIDs are released, then enable the prepared Git Sync dashboard definitions and perform a full pull. Never delete folders holding alert rules or library panels. If a legacy dashboard remains and conflicts with a Git Sync UID, review the export and ownership before deleting that individual resource.

After synchronization, verify all expected dashboards and alert links, reapply custom folder permissions, and select Homelab Overview as the organization Home Dashboard in Administration > General > Default preferences. The file-based default home path is no longer configured. Test editing through Git Sync. If a rollback is necessary, coordinate removal of the migrated Git Sync resources before restoring the old file provider; restore the backed-up database if ownership or alert links cannot be recovered.

Local infrastructure checks:

```bash
python3 scripts/test-grafana-infrastructure.py
python3 scripts/test-grafana-discord-template.py  # Requires Go and PyYAML
python3 scripts/test-node-resource-alerting.py
python3 scripts/test-pvc-capacity-alerting.py
python3 scripts/test-longhorn-alerting.py
python3 scripts/test-weather-telemetry.py
kubectl kustomize platform/observability
```

Reference: [Grafana Git Sync migration guidance](https://grafana.com/docs/grafana/latest/as-code/git-sync/add-resources/dashboards-migrate/).
