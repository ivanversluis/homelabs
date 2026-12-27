# Terraform application framework — read-only Semaphore audit

Related: [application framework proposal](terraform-application-framework-v2.md),
issues #513 and #515. This task is an inventory baseline, not a migration or
a security-policy enforcement tool.

## Create the task template

After the PR is merged, create a **Bash Script** task template in the existing
Semaphore Homelab project:

| Field | Value |
| --- | --- |
| Name | Homelab - Terraform Application Audit |
| App / template type | Bash Script |
| Repository | Existing Homelab repository, main branch |
| Script | `automation/infra-as-code/terraform/bootstrap/terraform-application-audit.sh` |
| Variable group / environment | Existing Terraform inputs, or an audit-specific group |
| Execution | Existing in-cluster Semaphore runner with the Terraform state PVC |
| Arguments | None |
| Schedule | None (manual run) |

Use the same execution location as the existing Terraform task, not a remote
runner without the state volume. Python 3 (standard library only) must be
available. No package install, Terraform initialization, refresh, plan, apply,
import, state command, or new Kubernetes deployment is required.

Run while no Terraform task is active and avoid dashboard changes during the
audit. The script reads the local state at
`/var/lib/terraform-state/homelab/terraform.tfstate` directly into memory,
checks the local lock marker, and compares hashes at start/end. It does not
acquire a lock, write a state backup, or guarantee an atomic cross-provider
snapshot. Keep the existing private state backup separately before migrating.

## Runtime credentials

The task uses the existing runtime inputs (never commit their values):

- `TF_VAR_domain`, `TF_VAR_cloudflare_account_id`,
  `TF_VAR_cloudflare_zone_id`, `TF_VAR_cloudflare_tunnel_id`;
- `TF_VAR_authentik_url` and `TF_VAR_vault_address`;
- preferably an audit-only Cloudflare token in `AUDIT_CLOUDFLARE_TOKEN`
  and an audit-only Authentik token in `AUDIT_AUTHENTIK_TOKEN`, supplied
  via the protected Semaphore environment. If absent, the task uses the
  existing `TF_VAR_cloudflare_api_token` and `TF_VAR_authentik_token`.
  These existing credentials may have write privileges; the script issues
  GET requests only, but the fallback credentials themselves are not read-only.

Cloudflare needs read access to DNS, tunnel configuration, Access applications,
reusable policies and service-token inventory. Authentik needs permission
to view OAuth2 providers, applications, groups and application entitlements.
A token lacking a permission produces a redacted incomplete result.

### Optional Vault live checks

The task can be run immediately without a Vault token; state/configuration
checks still execute, but the result is explicitly incomplete (exit 2).

For live checks, provision a separate short-lived token privately and inject
it as a protected environment secret named `AUDIT_VAULT_TOKEN`. Do not use
the root token, the Terraform write token, or an argument containing a token.
The token needs only read permission on the application KV v2 **metadata**
paths and the relevant ESO ACL policy endpoints. For example, grant individual
paths of the forms below, for the applications in scope:

```hcl
path "secret/metadata/infra/EXAMPLE_APP" {
  capabilities = ["read"]
}
path "sys/policies/acl/eso-read-infra-EXAMPLE_APP" {
  capabilities = ["read"]
}
```

Include the existing Pi-hole metadata path if it is in scope. No KV
`secret/data/*` permissions are needed. Do not change the existing
Terraform Semaphore policy or ESO roles for this task. Provisioning the
audit token is a separate operator action, not performed by this script.

Use verified HTTPS for Authentik and Vault. If Vault has not yet migrated
to TLS, the default is to skip its live checks with an incomplete result.
Only if accepting the existing internal plaintext transport explicitly,
set `AUDIT_ALLOW_INTERNAL_HTTP=1` in the audit-only environment. The exception
is restricted to the existing in-cluster Vault service address. Prefer
verified TLS; never disable certificate verification.

## Read the results privately

The task reports:

- known module state counts by resource type and aggregate state counts;
- repository-declared published hostnames (labels only), matching DNS
  ownership, conflicts, missing records and import candidates;
- tunnel route match, duplicate and origin mismatch status, terminal
  fallback validity, wildcard/path rule count, and count of other rules;
- live Access application, reusable-policy and service-token counts versus
  Terraform-owned objects, without listing names, rules or credentials;
- Authentik OIDC/application/group/entitlement counts versus state;
- declared Vault paths in state and, with the optional token, metadata
  existence/current version status and convention-based ESO policy existence
  (Pi-hole's existing ESO policy requires manual review).

Interpret `state-owned` as a matching live DNS record with its ID in the
expected state resource; `external-matching` as a matching externally owned
record; `import-candidate` as a matching record intended to be managed but
not in state; `conflicting`, `state-conflict`, `missing-state-owned` and
`duplicate` require review. The script does not import or remove anything.

### Per-application ownership

Each declared published alias now has an `Ownership` row, in addition to
its existing route/DNS comparison. The report maps the alias to the OIDC
module and application slug declared in the deployment HCL, rather than
assuming the public alias and application slug are identical. The current
Gatus standalone deployment is included.

Authentik uses resource-specific identifiers: the Terraform application ID
is the application slug, the entitlement ID is its policy-binding-model
UUID (`pbm_uuid`), and providers/groups use their primary keys. Linked OIDC
providers are located by the live application's provider reference;
entitlements are located by the application primary key. A matching slug
with a different recorded application UUID is reported as
`application-uuid=changed`.

For each relevant resource type the fixed fields mean:

| Field | Meaning |
| --- | --- |
| `state` | Resources attributed to the application in the current state |
| `live` | Live resources in the relevant relationship/hostname scope |
| `matched` | IDs present in both scopes |
| `outside-state-scope` | Live IDs not in the application's attributed state |
| `external` | Live IDs not owned anywhere in this Terraform state, when global state is available |
| `other-module` | Live IDs owned in state but outside the application's attributed state |
| `missing` | Attributed state IDs absent from the complete live inventory |
| `other-scope` | Attributed state IDs present live but outside this application's live scope |

A failed API inventory or unavailable state is `not-checked`, not zero.
The group scope is limited to the application's existing Terraform group
IDs (groups are global); it cannot discover manually assigned groups or
prove membership/policy bindings. Access counts use only exact public
hostname matches, including path-specific and multi-destination apps, and
module/hostname-attributed state IDs. Neither the presence nor absence of
a matching Access application proves protection: wildcard, policy,
override and other coverage must still be reviewed manually.

Vault reports the declared secret path's state ownership and its optional
live metadata status, plus the convention-based ESO policy's state
ownership and optional live existence status. Pi-hole's ESO policy remains
a manual review. `not-declared` indicates no corresponding declaration in
the audited HCL/known ExternalSecret inventory, not proof that the app has
no SSO or secrets. No live identities, hostnames, policy contents or
secret values are printed.

Exit 0 = all attempted and expected sections completed; findings may still
require remediation. Exit 2 = incomplete coverage/error (including omitted
Vault token); completed sections remain useful unless state changed. Rerun
if the state check reports changed/locked. A red result is not an apply failure.

The task does not verify Access policy decisions or bindings, exact ingress
order equivalence, arbitrary originRequest settings, OIDC claim/role mappings,
Vault secret keys, policy content, or ESO authentication configuration. It
does not print exact state addresses or live IDs; determine exact move/import
addresses privately before a migration PR. Review wildcard and other-host
rules privately in the dashboard. This baseline does not authorize publication
or prove that any published application is protected.

## Confidentiality and safety

All API calls are GET-only, with redirect and proxy forwarding disabled and
TLS verification enabled. State and API response objects are processed in
memory; the Vault endpoint for KV data is never called. Fixed status labels,
counts and names already declared in the repository are the only report
fields. No domain, origin URL, IDs, response bodies, state dump, secrets or
raw exception messages are printed. Keep Semaphore task logs private; do not
paste the raw audit output, private state or API responses in GitHub issues.
Share only a manually reviewed, redacted summary for migration planning.

Cloudflare Access remains manually managed. No configuration is applied,
no new public exposure is created and no policy is changed.
