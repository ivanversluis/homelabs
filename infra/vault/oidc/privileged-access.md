# Optional time-limited Vault operator and platform administrator access

This is an opt-in design and operator procedure, not deployment automation.
It does not issue root tokens or bind a standing privileged group.

## Model

- Keep the existing `homelab` default role and its two KV groups unchanged.
- Create a separate selectable `platform-operator` OIDC role on the existing
  mount. Require both the `Vault Admins` group and the exact application
  entitlement `Vault Platform Operator` in signed OIDC claims. The elevated
  policy is a **token policy**, not an identity group or entity attachment.
  Do not attach this policy to standing roles, aliases, or default policies.
- The initial elevated scope is [operator.hcl](operator.hcl): Raft status,
  read-only ACL/auth/mount and Kubernetes auth role inspection, and snapshot
  download. Snapshot restore, seal/unseal administration, membership changes,
  policy/role writes, token creation and identity changes are not granted.
  A policy that can rewrite ACLs or auth roles can create durable privilege;
  that is not a safely bounded extension merely because its token expires.
  Review additional operations and their escalation paths separately.
- A 15-minute explicit maximum token TTL bounds renewal. A revoked or expired
  Authentik grant prevents new elevated logins only after its claim disappears;
  previously issued Vault tokens may remain usable for the remainder of their
  lifetime. Revoke a known elevated token for immediate termination if needed.
  A token TTL does not make permanent configuration changes time-limited.
- A 60-second OIDC max_age requests fresh authentication, not MFA by itself.
  Require a verified MFA flow (prefer an enrolled phishing-resistant factor),
  deny unenrolled users and verify the actual challenge before use.
- Real root remains independent of the IdP, with quorum-based root regeneration
  and independently stored Shamir shares. Never store root in the SSO system
  or automate root creation with a long-lived token.

The standing KV groups may access powerful application credentials; audit that
separately. Do not equate ACL-limited access with isolation from credentials
that grant privilege in connected systems.

## Separate platform administrator (high trust)

The read-only operator workflow below is retained. A more privileged,
separately selectable `platform-admin` OIDC role requires both `Vault Admins`
and a distinct application entitlement named `Vault Platform Admin`. An
operator grant must never satisfy the admin role. Neither entitlement is
attached to the standing groups.

Review [platform-admin.hcl](platform-admin.hcl) before enabling:

| Capability | Platform operator | Platform admin |
|---|---|---|
| Raft peers, Autopilot, snapshot download | Yes | Yes |
| ACL policies | Inspect | Manage ordinary ACLs |
| Auth mounts / Kubernetes roles | Inspect | Manage, except direct OIDC/token mount changes |
| Secrets engine mounts | Inspect | Manage, protecting existing KV and SSH mount disable paths |
| Identity | Baseline only | Manage |
| KV secrets | Existing group policy | Existing group policy |
| SSH signing roles | No added access | Manage roles; read configured CA |
| Direct root generation, seal, snapshot restore, unrestricted token creation, audit changes, permanent KV destruction | Not granted | Not granted |

This admin is **root-trust**, not the built-in root policy. An administrator
who can modify ACLs, identities or auth roles can establish durable privilege,
and can disrupt workloads. Direct exclusions are guardrails against accidents,
not a security boundary against a malicious admin. A short token lifetime
does not undo configuration changes or prevent privilege established through
other identities or policies. Require independent approval, actual MFA,
audit trail, reviewed scope and independent recovery. Do not assign the admin
policy to identity entities/groups, default policies or the normal login
role. Inspect all effective policies; policy grants are additive.

## Authentik: prepare, with no active grants

The existing Terraform Vault deployment declares both application entitlements
using its existing OIDC composition. The module already includes the built-in
OpenID `entitlements` scope mapping; retain existing mappings, client ID,
client secret, issuer, redirects and normal application bindings. No user or
group grant is created by Terraform.

Before the first apply, inspect the existing Vault application. If either
entitlement already exists from a manual setup, adopt its actual ID into the
existing deployment state, rather than creating a duplicate. The resource
addresses in the deployments root are:

- `module.vault.module.oidc.module.authentik.authentik_application_entitlement.entitlements["Vault Platform Operator"]`
- `module.vault.module.oidc.module.authentik.authentik_application_entitlement.entitlements["Vault Platform Admin"]`

Use the existing protected Semaphore state and provider import procedure.
Review the normal plan: only the missing entitlement objects should be
created. Stop if provider/client/secret, application group bindings,
Cloudflare, or any unrelated resources would change. Do not adopt or create
standing entitlement bindings in Terraform. Verify that an ungranted user
does not receive either entitlement in signed claims.

On versions supporting expiring bindings, an independent administrator can
bind a **named user** to the entitlement and specify an expiry. Grant only to
an existing Vault Admin for a documented reason (suggested 30 minutes).
Do not bind a permanent group or use an expiring application-level binding
as a substitute for entitlement authorization. Verify the entitlement binding
UI actually supports expiry and the claim is absent immediately after expiry.
Do not assume application access-binding expiry also applies to entitlement
claims: in the 2026.11.0 source, `User.all_app_entitlements()` filters matching
bindings by enabled state but does not explicitly filter their expiry in that
relational query. The binding manager excludes expired direct lookups; that
alone is not evidence that the relationship query does so. Background cleanup
may differ from immediate expiry. Test fresh claims with the grant still
present at expiry, and again after explicitly removing it. If expiry is not
proved, remove the grant and leave the privileged role disabled. Always
explicitly remove the temporary grant at the end of use and verify denial.
Do not rely solely on token TTL: a still-valid claim can mint new tokens.
If licensed Authentik Access Requests is available, use an entitlement access
request with independent reviewers, justification, MFA and a bounded grant.
Requesters must not be reviewers of their own requests. Community manual
binding is not an approval workflow or a substitute for independent review.

## Vault: prove claim gates without elevated permissions first

From a trusted workstation in the reviewed checkout, with a verified explicit
context and actual active member, run the separate script. Verify an
independent backup and recovery path before this change. No server restart,
provider credential rotation or default role change is needed.

~~~bash
read -r -p 'Verified Kubernetes context: ' CTX
export CTX
export ACTIVE=vault-0 # use actual active member
kubectl --context "$CTX" -n vault exec -it "$ACTIVE" -c vault -- vault login -no-print
cat infra/vault/oidc/operator.hcl
bash infra/vault/oidc/configure-operator.sh --probe
~~~

The default `--probe` mode creates `platform-operator-probe` with the same
claim gates as the proposed operator role, a five-minute explicit token cap,
and no operator token policy (normal default and identity policies still apply).
It makes no policy writes. If a probe or operator role already exists, stop
and review it rather than silently replacing it. The script does not inspect
live Authentik license, grant, MFA configuration, or actual claims. Those
remain operator acceptance gates, not programmatically verified evidence.

## Platform admin activation

Use the same verified workstation/context and root-authenticated CLI session
as above. Review the separate policy, then create the admin claim-only probe:

~~~bash
cat infra/vault/oidc/platform-admin.hcl
bash infra/vault/oidc/configure-operator.sh --admin-probe
# Confirmation: APPLY-ADMIN-PROBE
~~~

Select OIDC role `platform-admin-probe` in the UI (or use
`vault login -method=oidc -no-print role=platform-admin-probe` on a trusted
workstation with the existing canonical Vault URL). The probe adds no token
policy; verify effective identity policies are baseline only. Repeat the
acceptance matrix below with the admin entitlement and probe, including
denial when only the operator entitlement is present. If a valid claim is
still issued after grant expiry or MFA is not verified, stop: do not enable.

After all tests pass, remove the temporary grant and revoke known probe
tokens. No active admin grants should remain. An independent approver then
authorizes the following command separately:

~~~bash
bash infra/vault/oidc/configure-operator.sh --enable-admin
# Confirmation: ENABLE-PLATFORM-ADMIN
~~~

This creates `homelab-oidc-platform-admin` and the `platform-admin` role
with a 15-minute hard token cap, without changing `homelab` or the operator
role. Grant the named administrator the separate expiring entitlement,
complete fresh MFA and select `platform-admin` in a fresh UI/CLI login.
With the resulting OIDC session (not root), locally verify the expected
capabilities. Use the actual mounted paths and avoid printing secret values.

~~~bash
vault operator raft list-peers
vault operator raft autopilot state
vault token capabilities sys/storage/raft/snapshot
vault token capabilities sys/policies/acl/example-policy
vault token capabilities auth/kubernetes/role/example-role
vault token capabilities sys/auth/oidc
vault token capabilities auth/oidc/role/platform-admin
vault token capabilities sys/storage/raft/snapshot-force
vault token capabilities auth/token/create
vault token capabilities sys/generate-root/attempt
vault token capabilities sys/seal
~~~

Expected: Raft peers and healthy state are visible; snapshot is read/sudo
only; ordinary ACL and machine roles can be managed; the OIDC mount and
its role are read-only; snapshot-force, token creation, root generation
and seal are denied by this policy. Also check no update capability on
`sys/storage/raft/snapshot`; do not test destructive APIs. In the UI check
Raft storage, policies, auth, secrets engines and identity screens. If the
effective capabilities differ (including through other policies), stop,
remove the grant and revoke the test session; do not broaden blindly.
Use synthetic objects in an isolated rehearsal for write tests.
Validate normal Admin/Reader logins and ESO/Semaphore before and after the
test. No restart is required.

At the end remove the temporary binding, verify a fresh login is denied
and revoke the known elevated token. Remove only the new admin role if
rolling back; verify no other roles use its policy before deleting it.
Do not disable the OIDC mount. Keep an independent break-glass root path.

## Acceptance (operator; repeat claim/MFA/expiry tests for admin)

1. With no grant, an Admin must be denied when explicitly selecting
   `platform-operator-probe`; normal `homelab` login works. A Reader or unassigned
   account must be denied even if an entitlement is mistakenly assigned.
2. Grant the named Admin for the bounded interval through the approved
   Authentik process. New OIDC login using `platform-operator-probe` must
   challenge fresh authentication/MFA as configured. Confirm token lookup does
   not show the operator policy and has at most 300 seconds hard maximum.
   Normal role remains unchanged. Test a fresh login after the binding expires
   (before deleting the binding) and again after deleting it. Both must deny;
   if the expiry check fails, stop and do not enable the operator role.
   Inspect outputs without logging token IDs, JWTs or full claim values.
3. Remove all temporary grants before enabling. Only when the live probe
   has passed denial, grant, MFA, expiry, explicit removal and Reader tests,
   run `bash infra/vault/oidc/configure-operator.sh --enable` and confirm
   `ENABLE-OPERATOR`. This first validates the probe configuration, then writes
   the operator policy and additional role. It does not verify the live tests.
   Repeat login and expiry tests for the real `platform-operator` role;
   confirm the named token policy and at most 900 seconds hard maximum.
   Validate effective capabilities for snapshot GET, Raft configuration,
   and read-only machine-auth role inspection. For the admin role use its
   separate capability matrix above instead. For operator, check lack of create/update
   on snapshot restore, ACL writes, identity writes, role changes, seal and
   unrestricted token creation using capabilities-self, not destructive calls.
   Normal `homelab` login must never acquire the operator policy, even
   during the active entitlement grant. Review additive identity policies.
4. Let the grant expire: fresh privileged login denied; normal login works.
   Also verify renewal cannot extend the elevated token past its explicit
   cap. An existing issued token can survive IdP expiry up to its cap; for
   strict immediate cancellation revoke the exact elevated token separately.
5. Check attributable Authentik grant and Vault authentication/operation audit
   events. Test denial for missing MFA, missing entitlement and an expired
   entitlement with an existing browser session.
6. Explicitly delete the temporary entitlement binding, confirm fresh login
   is denied, and revoke the known test tokens. When all tests have passed,
   remove only the temporary `platform-operator-probe` role if no longer needed.
   Keep snapshots private and independently backed up. Do not use shared root or exported
   admin tokens for daily operation.

Rollback: remove only the known entitlement grant, revoke the specific
test/elevated tokens, and remove the named additional role if necessary.
Do not disable the existing OIDC mount or change its accessor. Keep root
recovery independent.

References:
- [Authentik expiring policy bindings (2026.8)](https://docs.goauthentik.io/releases/2026.8/)
- [Authentik 2026.11.0 entitlement query](https://github.com/goauthentik/authentik/blob/version/2026.11.0/authentik/core/models.py)
- [Authentik 2026.11.0 expiry manager](https://github.com/goauthentik/authentik/blob/version/2026.11.0/authentik/lib/models.py)
- [Authentik application entitlements](https://docs.goauthentik.io/add-secure-apps/applications/manage_apps/)
- [Authentik Access Requests (Enterprise preview)](https://docs.goauthentik.io/add-secure-apps/access-requests/)
- [Vault OIDC role parameters](https://developer.hashicorp.com/vault/api-docs/auth/jwt)
- [Vault root recovery](https://developer.hashicorp.com/vault/docs/troubleshoot/generate-root-token)
