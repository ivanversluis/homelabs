# Exact Helm pins and PostgreSQL 16 maintenance

## Merge blocker: collect exact healthy installed chart versions

Never pick the latest published chart merely to replace a floating range. Run the read-only collector from this branch in an authenticated management shell:

```bash
kubectl get helmreleases.helm.toolkit.fluxcd.io -A -o json | python3 scripts/lifecycle/collect-helm-chart-pins.py
```

Only paths and verified numeric chart versions are printed; do not share raw HelmRelease JSON. The script fails closed when any target is missing, unready, stale, not deployed or has a different attempted revision. Review the result privately and change only each matching chart's version constraint to that exact installed version in this PR. Review the rendered diff then verify the same versions again immediately before merge (the floating ranges can advance while waiting). Confirm all existing chart versions, including any additional ranges, in Flux. No chart upgrade is intended by this pinning step.

## PostgreSQL 16 patch

Official [version policy](https://www.postgresql.org/support/versioning/) lists 16.16 and support through 2028-11-09. The [official image definitions](https://github.com/docker-library/official-images/blob/master/library/postgres) list 16.16-alpine3.24 and 16.16-alpine3.25. Existing 16.15-alpine3.23 references switch to 16.16-alpine3.24; Alpine changes too, so validate extensions, collation warnings and consumer compatibility. The floating Firewall Manager base 16-alpine becomes 16.16-alpine3.25 (verify the deployed digest first). The legacy Authentik Compose file is not an instruction to deploy it.

Before merge: verify the exact tags are pullable on deployed architecture, identify every Flux owner of a changed StatefulSet/Deployment (including Firewall Manager overlays), verify a fresh restorable database dump and Longhorn backup for each active instance, and verify independent management access. Suspend affected reconciliation boundaries before merge, including any parent that may overwrite suspension, or split the database updates into separate reviewed revisions if isolation cannot be guaranteed. Do not suspend unrelated infrastructure blindly. Reconcile one owner at a time; start with a noncritical database and verify pg_isready, actual server version, SQL queries, application login/workflow and logs. Stop on failure; revert Git, restore verified backup when needed, and resume only after evidence is healthy. Do not recreate PVCs or use a new major against existing PGDATA.

Do not merge while any chart pin is still a range, or the database maintenance isolation/backup plan is unverified.
