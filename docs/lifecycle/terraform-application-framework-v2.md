# Terraform application framework v2 — design proposal

Status: proposed, not implemented. Design issue [#515](https://github.com/ivanversluis/homelabs/issues/515); delivery epic [#513](https://github.com/ivanversluis/homelabs/issues/513).

## 1. Decision and scope

Adopt application-centric building modules with one application declaration for identity, Vault/ESO and publication intent. Keep the existing Terraform root, provider versions and Semaphore state boundary. Keep Kubernetes manifests under their existing Flux/Argo CD owners. Cloudflare Access applications, policies, memberships and service tokens are **manual only**, outside the new Terraform framework. Publication must not implicitly grant access.

This proposal changes no live resources or Terraform state. It is not approval for production apply. The private domain, account/zone/tunnel identifiers, credentials and live inventories must remain runtime-only.

## 2. Baseline (tracked repository only)

- [Current ingress inventory](../networking/ingress-overview.md): 23 declared public host prefixes and corresponding Gatus/Homepage declarations.
- `deployments/main.tf` registers 16 application modules, while `deployments/tunnel.tf` separately defines the 23 route origins; DNS is declared for ten prefixes in `dns_missing_apps` plus Gatus separately. These are configuration counts, not assertions about live state.
- `compositions/oidc-app` assumes OIDC and wires Authentik, Vault and the legacy Cloudflare published-app resource module. The latter can own the shared tunnel and Access resources; these capabilities must not survive in the new application composition.
- Duplicate origin declarations can disagree (for example Homepage, Homebox and n8n declare pod ports in their composition but Service ports in the active tunnel map). Preserve the active publication contract; validate Service port versus post-DNAT NetworkPolicy port independently.
- Homepage and Longhorn declare Access application creation; Gatus has optional Access service-token/policy resources. Audit actual state before any ownership change.
- `vault-app-secret` ignores changes to existing secret JSON to avoid overwriting application-owned keys. Do not trade this protection for automatic rotation of entire shared secret documents.

All paths under `automation/infra-as-code/terraform/` unless stated otherwise. The existing ingress overview remains authoritative until a later approved cutover.

## 3. Target layers and ownership

| Layer | Responsibility |
|---|---|
| Resource | Generic Authentik OIDC, Vault managed secret, ESO read-policy, Cloudflare DNS and singleton tunnel-config modules; no application-specific values. |
| Intermediate | Generic application composition with typed inputs, optional identity/secret resources and a publication intent output; no tunnel-config or Access writer. |
| Building | One directory per application/use case, specifying identity and credential ownership, hostname alias, Service origin, monitoring metadata and explicit publication intent. |
| Root | Deterministically aggregate intents into one singleton tunnel configuration; register application modules using stable labels and serialize Terraform plan/apply in Semaphore. |
| Operator | Manually verify/configure Cloudflare Access before publication; independently manage all Access policies, applications and service tokens. |

Proposed layout:

```text
automation/infra-as-code/terraform/
  modules/
    authentik-oidc/
    vault-app-secret/
    vault-eso-policy/
    cloudflare-dns/
    cloudflare-tunnel-config/
  compositions/application/
  deployments/
    grafana/
      application.yaml
      main.tf
      variables.tf
      outputs.tf
    pihole/
      application.yaml
      main.tf
      variables.tf
      outputs.tf
    ...
    applications.generated.tf
    tunnel.tf
    moved.tf
    providers.tf
    versions.tf
  scripts/
    generate-applications.py
    validate-applications.py
```

Names are proposal-level; preserve existing resource/module addresses until explicit moves are planned. Use one stable application key distinct from subdomain (for example aliases such as `storage` or `stargate`); a hostname rename is not an implicit state-key change. The generator discovers app directories with a versioned manifest, generates module calls and route aggregation, and retains existing module labels wherever possible. Generated files are checked in, reproducible, validated for staleness in CI and consumed by Semaphore from the reviewed revision. No manual root inventory additions. A missing or renamed directory fails a baseline/decommission check instead of silently turning into resource deletion. Use explicit staged migration metadata during coexistence with legacy modules. Avoid passing secrets into the generator.

The application manifest is the only hand-maintained declaration of application intent; building-module boilerplate consumes the manifest and exports a typed publication intent. Terraform uses stable non-secret keys for resource iteration; the runtime domain and credentials are passed separately. The singleton writer consumes all publication intents, including route-only applications. Neither Flux nor individual app modules write its shared resource.

## 4. Proposed schema (illustrative, not implemented)

```yaml
schema_version: 1
application:
  key: pihole
  name: Pi-hole
  subdomain: pihole
  group: 30-services
identity:
  mode: local
vault:
  ownership: existing
  path: services/dns/pihole
  required_keys:
    - FTLCONF_webserver_api_password
publication:
  enabled: true
  origin: http://pihole.pihole.svc.cluster.local:80
  dns:
    ownership: managed
monitoring:
  enabled: true
  path: /admin/login
```

This example is derived from the tracked Pi-hole route, ExternalSecret and Gatus declarations. No Authentik provider or password rotation is implied. A native OIDC example (Grafana) would specify `identity.mode: oidc`, callback `/login/generic_oauth`, the existing groups, scopes, grant types, entitlement mappings, stable provider/application identity, and existing Vault path `infra/grafana`. Existing DNS ownership is discovered privately and migrated explicitly; illustrative managed ownership must not create duplicate records.

Identity modes: `oidc`, `oauth2_proxy`, `local`, `api_key`, `external`, `none`. For an internal-only app publication is disabled; default is not published. Gateway and other route-only use cases may have no OIDC or Vault resources of their own. Individual app-specific binding/callback/issuer/grant settings must remain unchanged during adoption; do not infer them from the authentication mode alone.

Independent of identity, Vault modes:
- `managed`: Terraform owns a dedicated secret document and explicitly manages its lifecycle; do not share with independently written keys.
- `existing`: preserve the current document and validate that required keys exist through an approved private check; manage read policy only if explicitly owned.
- `bootstrap`: initial creation only after absence and ownership preflight; rotations follow an explicit separate procedure.
- `disabled`: no secret or policy resources.

Do not store actual secret values in manifests or generator output. Separate OIDC credentials from externally maintained secret documents only in a staged ESO migration with tested rollback. Preserve existing Vault KV paths, capabilities, auth-role attachments and Kubernetes secret/key names until migration is approved. Never print secret values or live state to CI.

## 5. DNS and tunnel contract

DNS ownership is explicit and stable (`managed` / `external`) for every public hostname. Managed DNS uses proxied CNAME to the configured tunnel. A preflight classifies each record as already state-owned, missing, importable matching or conflicting. Matching external records are imported only with explicit authorization; duplicates or ambiguous/conflicting records stop the plan. External records remain untouched and missing external records fail publication readiness. Do not derive Terraform resource instances from a transient live missing-record query. State moves preserve existing managed records, including the separate Gatus CNAME address.

The ordered tunnel ingress document remains one Cloudflare resource with destruction protection. Read its current rules privately and compare against declared intent by hostname/path and normalized origin:
- Preserve existing order, unmatched rules, path specificity, all existing origin request settings (including Access/JWT fields), and terminal fallback.
- Add an approved missing route only if it cannot be shadowed by earlier rules. Never remove rules based solely on a service string, or replace a wildcard/path rule implicitly.
- Detect duplicates, stale entries, origin mismatches, and conflicts; report for separate operator remediation without automatic removal. During initial migration an unchanged retained rule must remain unchanged, including unrelated or externally managed entries.
- Fail closed on API/read errors, partial inventory, ambiguous ownership, missing Access approval or unintended exposure. Do not normalize missing data into an empty rule list and rewrite the tunnel.
- Plan/apply must be serialized; recheck live ordered rule fingerprint and DNS ownership immediately before apply to prevent stale last-writer-wins changes. Stop on concurrent manual changes; never overwrite them.
- Make route and DNS removal a distinct approved decommission operation; preserve dependencies and use a tested rollback plan. Git deletion alone is not authorization.

## 6. Cloudflare Access boundary

Access writes are excluded from the new composition and resource modules. Before a new route or DNS change exposes an administrative interface, require operator review of actual Access protection and application-level authentication using an independently authorized, private preflight. Where a read-only API is unavailable, documented manual approval is required; lack of evidence blocks publication. Do not bypass Access to make monitoring pass. Preserve existing origin Access settings as opaque live data, not Git-authored policy.

Audit the state for existing Access application, policy and service-token resources. Detach confirmed resources using reviewed non-destructive state removal (prefer Terraform removed blocks with destroy=false where supported; otherwise controlled state rm). Never just flip counts or delete module blocks while resources remain in state. Verify live Access still works after detachment, remove Access write permissions from the Terraform API token (retain only necessary DNS/tunnel and optionally separate read-only audit access), and remove obsolete resource code only after state no longer owns those objects. Update IAM agent instructions, tests and runbook to reflect the new boundary. Reimport would require explicit new authorization. No automatic Access creation, update, removal, or policy membership change.

## 7. Staged implementation and migration

| Stage | Deliverable / gate |
|---|---|
| 0 — design | Approve this design, schema, ownership rules and implementation issues; no changes to live resources. |
| 1 — private audit | Back up Semaphore state privately, map exact existing resource addresses and ownership, compare declared vs ordered live ingress, DNS and Access; inspect Vault and ESO by key names only, never publish raw logs/plans/IDs. Produce an operator-held migration map and report counts/status only when permitted by publication controls. |
| 2 — detach Access | Plan state-only detachment with zero underlying destroys or policy changes; verify authorization paths and shrink token privileges. No public route changes. |
| 3 — build modules | Implement credential-free tests, typed schema, generator and compatibility layer; existing root remains single writer. Plan validation and migration examples with synthetic values. |
| 4 — pilots | Pi-hole (local, existing Vault, DNS and HTTP origin) and Grafana (native OIDC, existing provider/roles, Vault and publication); use exact state moves/imports after private audit. No recreations/rotations or unintended route/Access changes. |
| 5 — migrate | Migrate remaining apps in small approved batches, including OAuth2 proxy, route-only gateways, Authentik itself and environment-specific host aliases. Preserve resource addresses or use reviewed moved blocks. Check actual DNS ownership before import. |
| 6 — cutover | Remove legacy inventory only once every application is represented exactly once, CI passes, all routes/authentication work, and a repeated plan is clean. Update docs, agent guidance and Semaphore onboarding. |

Rollback: stop applies on unexpected plan, retain the previous reviewed revision and privately backed-up state, coordinate reverse state moves/imports rather than blind state restoration over diverged infrastructure, and verify DNS, routes, Access, OIDC callbacks and ESO. Restoring a Git revision alone is not a rollback of the live tunnel object.

## 8. CI and acceptance gates

- Generator deterministic, stable keys, rejects duplicate hostnames/keys, unsupported schema, unapproved removals, stale generated files and sensitive inputs; no application list edits.
- Terraform credential-free validate/test, mock scenarios for optional identity and Vault, managed/external DNS, missing or conflicting records, duplicate/path/wildcard shadowing, ordering/fallback, API errors, origin preservation and idempotence.
- Enforce one shared tunnel resource, no Access resource writers, no unexpected destroys/replacements in private plan, and no secret-document overwrites.
- Update the existing public-route and Argo CD hostname contract guards to use the typed application source; Gatus/Homepage and documentation must agree, preserving intentional internal-only checks. Use synthetic domain rendering and avoid real domains in test artifacts. Validate network policy ingress/egress against actual workload targetPort, not just public Service port.
- Verify pilot and migration DNS, origin connectivity, OIDC callbacks, Access behaviour (manual), Vault/ESO sync and Gatus probes privately. Repeated plan clean before retiring legacy code.

References: [Ingress inventory](../networking/ingress-overview.md), [Semaphore migration runbook](terraform-semaphore-migration.md), [Repository layout](../repository-layout.md), [Terraform state removal](https://developer.hashicorp.com/terraform/language/state/remove). This proposal describes desired design, not verified live state.
