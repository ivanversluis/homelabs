# Software lifecycle audit

The curated catalogue is an initial high-risk baseline, not a full SBOM. The audit reads repository YAML image references, monitors official PostgreSQL support policy and selected GitHub release feeds, reports unsupported and approaching-EOL software, and reports unknown/failed upstream lookups rather than declaring them healthy. GitHub latest release is an upstream signal, not proof an image tag exists or is migration-compatible. Security vulnerabilities, full Helm transitive dependencies, plugins, digest-only tags and non-semver versions need additional review. Coverage counts are file-level direct references, not proof every dependency is monitored.

A daily GitHub workflow publishes a summary based solely on public Git desired state and uses the existing Discord webhook secret for exceptions. PR CI runs offline unit tests. No cluster credentials or runtime evidence enter GitHub. Keep the existing Renovate workflow for actionable update PRs and review the Dependency Dashboard weekly.

## Local read-only runtime comparison

Run from a checked-out revision using existing authorized Kubernetes management access. The temporary file is private and removed; do not attach it or the live report to public issues.

```bash
umask 077
LIVE=$(mktemp)
trap 'rm -f "$LIVE"' EXIT
kubectl get deployments,statefulsets,daemonsets,replicasets,pods -A -o json > "$LIVE"
python3 scripts/lifecycle/software-lifecycle-audit.py --live-json "$LIVE"
```

The audit compares declared image references, observed generation, ready replica count and owned ready pod container image/status. It does not assert digest equivalence for tag-only references, and a staged Alloy DaemonSet with no selected nodes is reported not-running. Helm releases are treated separately by the chart pin collector. Compare after each maintenance window and during weekly Semaphore operations.

## Grafana integration boundary

Generate a Prometheus exposition-format report with:
```bash
python3 scripts/lifecycle/software-lifecycle-audit.py --live-json "$LIVE" --format prometheus
```

Example panel queries once a reviewed, private scrape transport exists:
- Unsupported: `sum(homelab_software_lifecycle_status{category="support_status",status="eol"})`
- Updates: `sum(homelab_software_lifecycle_status{category="release_status",status="update-available"})`
- Runtime drift: `sum(homelab_software_lifecycle_status{category="runtime_status",status=~"desired-drift|runtime-drift-or-unready|missing"})`
- Report age: `time() - homelab_software_lifecycle_audit_timestamp_seconds`

The metric output is not published to Prometheus automatically. Use a separate reviewed private delivery mechanism (for example existing node exporter textfile collection via Semaphore, after verifying chart configuration and permissions). Do not publish a new public endpoint, expose a webhook, or add dashboard JSON to this repository. Dashboard definitions belong in the dedicated Grafana Git Sync repository; the dashboard and active scraping remain follow-up acceptance items. No live mutation occurs in this change.

Expand the catalogue incrementally to all active Flux-owned workloads, Helm releases, Synology deployments and explicit legacy references. Record source, lifecycle, migration requirements and dated exceptions. Integrate dedicated vulnerability/advisory checks only when their package coverage, credentials, rate limits and data handling are reviewed.
