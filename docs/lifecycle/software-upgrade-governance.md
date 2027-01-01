# Software upgrade governance

Renovate discovers versions; Git review authorizes changes; Flux reconciles reviewed desired state. Semaphore executes coordinated platform and database maintenance. Never deploy from a bot PR without reviewing release notes and checking the correct live workload.

- Routine patches: reviewed PR, no automerge.
- Major upgrades: visible on Dependency Dashboard; approve PR creation only after reviewing release notes and migration prerequisites.
- PostgreSQL major: dashboard discovery, but the CI guard rejects image-only changes outside the approved major. A separate migration PR must document tested restoration, database and consumer compatibility, staged cutover and rollback, and deliberately change the guard. Make the Software upgrade policy check required in branch protection/rulesets.
- Critical stateful minor updates and IaC dependencies: dashboard approval, check application-specific migrations.
- Calendar versions are not semantic compatibility guarantees; review release notes even for minor/patch updates.
- Legacy Compose files are not proof that the active Kubernetes workload was updated; compare Flux desired and live revisions separately.
- Weekly Renovate job runs Friday; run workflow_dispatch with dry_run=true and debug log level to inspect extraction/lookup results without creating PRs. Review the dashboard weekly, including pending and failed lookups. Do not publish raw debug logs.

Rollback of a stateful application may require restoring data, not merely reverting an image. Use verified backups and an independent management route before changes.

The guard covers direct official PostgreSQL image references in repository YAML; Helm chart defaults, alternative database images and dynamically constructed references require additional review. It does not replace branch protection or approval.
