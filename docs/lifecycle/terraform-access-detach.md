# Phase 2 — Cloudflare Access ownership separation

Part of the [application framework proposal](terraform-application-framework-v2.md).
Access applications, policies, memberships and service tokens remain **manual
only**. This phase retires the Terraform writers without changing or deleting
any Cloudflare objects. The existing singleton tunnel, DNS, Authentik and Vault
configuration are not part of the migration.

## What changes in configuration

The historical Cloudflare application resources `app` and `app_managed`
and optional Gatus service-token/policy resources are replaced at their
existing module locations by Terraform `removed` blocks with
`lifecycle { destroy = false }`. These protect even a historical counted
instance from a Terraform destroy. Access outputs and creation/policy
inputs are retired; legacy per-app tunnel management stays disabled.
The singleton deployments root still owns the tunnel exactly as before.

The dedicated plan guard expects only the two previously enabled callers
from the repository (Homepage and Longhorn, original `app[0]` address).
These are configuration-derived expectations, not live state evidence.
A partial set, an unexpected historical Access address, any provider
mutation or other change is a blocker. If the state is already detached,
a clean no-op is allowed.

## Operator preflight (private)

1. After the PR is merged and offline CI is green, pause all normal Terraform
   plan/apply templates and any other writers to this state. Do not run
   the existing Terraform Code apply task for this migration.
2. Keep a protected backup of the current Terraform state, and verify
   the currently enabled Access applications, their policy attachments
   and existing origin JWT configuration in the Cloudflare dashboard.
   Preserve the app IDs/AUDs and policy precedence privately. Do not change
   policy membership or detach policies from the live applications.
3. Confirm access as an authorized identity and confirm denied/unprivileged
   access is still denied, using your intended authentication paths. Do
   not bypass Access. Do not post any live IDs, domain names, logs or state.
4. Use the existing Semaphore in-cluster runner, Terraform environment,
   pinned binary and mounted state PVC. The guard deliberately does not
   use targets or run a refresh; unrelated drift or a missing provider
   dependency must be handled separately and must not be approved here.

## Semaphore task

Create a manual **Bash Script** template, **Homelab - Terraform Access Detach**,
with the existing Homelab repository on `main`, existing Terraform
environment, and the same in-cluster runner/state PVC as normal Terraform.
Use script:

```text
automation/infra-as-code/terraform/bootstrap/terraform-access-detach.sh
```

No schedule. The runner needs `terraform`, `python3`, `git`, and
`sha256sum`. The script uses the existing local backend and default workspace.

### Run 1: plan only

Pass script argument `plan`. The script saves a plan on the existing state
PVC in a private directory (`phase2-access-detach` under the state directory),
with permissions restricted to the runner identity. It runs Terraform with
`-refresh=false` and checks the JSON plan in memory for exactly the expected
`forget` actions. It rejects create/change/delete/replacement, import,
move, unrelated forgetting, deferred reads, invocations and output changes.
Only fixed statuses/counts and the saved plan checksum are emitted.

Expected gate result: `PASS; state-only detachments=2`. A clean no-op
(`detachments=0`) needs no apply. A blocked or failed plan is not permission
to use another apply method. Inspect the reason privately; resolve unrelated
changes separately, then replan. Terraform execution output is intentionally
suppressed to avoid leaking sensitive values.

Review the exact plan privately, using a trusted shell with the same checkout,
providers and runner environment if deeper inspection is needed. The saved
binary plan and the JSON rendering contain sensitive data. Never copy them
to GitHub, task arguments or CI artifacts. The checksum by itself is not a
secret and identifies the plan for approval.

### Run 2: explicitly approved saved plan

Only after checking that the gate passed with two detachments and reviewing
the plan, run the same template with two script arguments:

```text
apply PLAN_SHA256
```

Replace `PLAN_SHA256` with the exact checksum printed by run 1. No automatic
approval or normal Terraform apply is used. The script rechecks the digest,
repository revision, default workspace and guarded plan before applying
the saved binary plan. It takes an additional private state backup first.
Terraform's backend state lock and saved-plan state lineage/serial checks
still apply. If the plan is stale or the revision changed, stop and replan.
Never use a forced apply or force unlock to bypass a blocker.

The private directory uses a task lock for plan/apply runs; it does not
coordinate other Terraform templates. Keep those paused throughout. If a
runner dies and leaves the lock, inspect the runner and backend state
privately before clearing the empty task lock directory. A failed apply
may have updated state partially: do not retry blindly.

## Verify and reduce permissions

Rerun the existing **Homelab - Terraform Application Audit** after the
guarded apply. The three managed Access counts (applications, policies,
service tokens) must be zero; live application/policy/token inventory and
the authorized/denied access behavior should remain as before. Verify
existing Access application IDs/AUDs and attachments in the dashboard.
Check DNS and tunnel rules did not change. Only then resume ordinary
Terraform tasks.

In the Cloudflare dashboard, narrow the **Terraform** token:
- Account-scoped Cloudflare Tunnel write/edit for the existing tunnel.
- Zone-scoped DNS write/edit for the selected zone.
- Remove Access application/policy/service-token write and revoke permissions.
  Keep Access read only on a separate audit token if needed (the existing
  audit supports `AUDIT_CLOUDFLARE_TOKEN`). Do not change any policy or revoke
  an application's service token while changing Terraform API-token scope.

Select the required scope in the current Cloudflare permission catalog:
https://developers.cloudflare.com/fundamentals/api/reference/permissions/.
Follow the existing private Semaphore/Vault environment refresh runbook
when replacing the Terraform API token. CI does not receive tokens.

The script deletes the applied saved plan and revision marker. Keep private
state backups according to your existing backup policy; dispose of stale
plans securely. Do not restore an old state blindly: the state-only change
intentionally transfers ownership, not the live objects. Re-adoption would
require explicit authorization and a reviewed import, not this runbook.

No change to live application configurations, policy attachments, tunnel
origin Access settings, DNS, Vault secret values or Authentik is intended or
allowed by the phase-2 apply gate.
