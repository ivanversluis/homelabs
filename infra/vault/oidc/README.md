# Vault human OIDC and RBAC (#474)

This is the operator-owned Vault-side configuration. Flux owns the Kong route
and NetworkPolicy; the existing Terraform deployment owns Authentik.
No changes to storage, seal, machine auth, client secrets, tunnel publication,
or Vault server TLS are made by this change. Do not initialize/restart Vault.

## 1. Prerequisites

- Verify production quorum and an independently restorable Raft backup.
- Keep an independently authenticated operator/root session and Shamir recovery
  available. Do not use the legacy post-deploy script.
- Inspect existing OIDC roles, identity entities, external groups/aliases and
  policy attachments; do not allow an unrelated existing group or alias to
  elevate an OIDC user. Existing tokens remain valid according to their TTL
  and policies; this procedure does not revoke them.
- Use the existing Terraform state and credentials, not a fresh local state.
  Review the live Authentik application, groups, bindings, provider client ID,
  redirects and profile scope mapping without printing secrets.

## 2. Flux and route

Merge the reviewed PR through normal CI. The `vault-ingress` Flux Kustomization
substitutes the domain from `flux-domain-vars` after Kong is ready. The root
Kustomization deliberately has no domain substitution; keep the Ingress out of
its direct resource list. Vault's HelmRelease and NetworkPolicy stay with their
existing owner. Flux adds an HTTPS Kong route for
`vault.<domain>` to the existing `vault-active` Service, preserving paths and
the existing wildcard SNI configuration. Kong already permits egress TCP 8200;
Vault now permits matching Kong pods on that port. The existing public tunnel
is not changed; confirm the internal LAN DNS resolver returns the Kong LAN VIP.
Verify TLS/hostname normally (never use insecure flags) and the existing
`/v1/sys/health` endpoint before changing OIDC.

## 3. Authentik (existing Terraform runner/state)

From the repository on the established Terraform runner:

~~~bash
cd automation/infra-as-code/terraform/deployments
umask 077
terraform init
terraform validate
terraform state list | grep '^module.vault\.'
terraform plan -target=module.vault -out=/tmp/vault-oidc.tfplan
~~~

If a group already exists, import it into its intended resource address first;
never create duplicates. The resource addresses are
`module.vault.module.oidc.module.authentik.authentik_group.groups["Vault Admins"]`
and `module.vault.module.oidc.module.authentik.authentik_group.groups["Vault Readers"]`.
The corresponding group binding resources are
`module.vault.module.oidc.module.authentik.authentik_policy_binding.application_group["Vault Admins"]`
and the analogous Readers address; adopt existing equivalent bindings if needed.
Review all existing application bindings; only the two approved groups should
grant app access. Application binding mode is any (OR). The Vault role also
checks exact group claim membership independently.

Review the saved plan privately: only approved Vault application/provider
updates and group/binding creation/adoption; no replacement, credential
rotation, KV secret rewrite, Cloudflare route or unrelated app changes.
Stop if state or planned changes differ; reconcile ownership first.
After review, apply only that saved plan, then delete the protected plan file:

~~~bash
terraform apply /tmp/vault-oidc.tfplan
rm -f /tmp/vault-oidc.tfplan
~~~

In Authentik add the intended named users to Vault Admins / Vault Readers;
keep a third unassigned identity for denial testing. Verify the app provider
retains exact UI and localhost CLI redirects, authorization-code grant type,
and profile scope mapping emitting the string-array `groups` claim. Verify
the existing KV credential matches the current provider without exposing it.
No shared automation identity or service account should be added.

## 4. Vault-side configuration

From the reviewed checkout at a trusted workstation with explicit context:

~~~bash
read -r -p 'Verified Kubernetes context: ' CTX
export CTX
export ACTIVE=vault-0 # use the actual active member
kubectl --context "$CTX" -n vault exec -it "$ACTIVE" -c vault -- vault login -no-print
bash infra/vault/oidc/configure.sh
~~~

The script preserves the mount accessor, creates distinct policies and external
groups, refuses conflicts with existing aliases/policies, creates a single
group-bound role `homelab`, and streams the existing OAuth credential from
KV to Vault over stdin. It verifies auth_url without emitting it. It writes
only human OIDC config and identity groups, keeping machine auth unchanged.
No automatic deletion of legacy roles. Review the saved private before-state.
If a step fails, stop and inspect before retrying; partial successful changes
are retained. The root token is not revoked. Do not paste the private metadata
or auth_url into GitHub.

## 5. Acceptance

On an approved LAN client, sign in through the canonical Vault URL using
OIDC (role homelab or blank). Use separate browser sessions for the three test
identities; verify individual audit attribution without logging tokens/JWTs.

Admin: can read, create/update and soft-delete/undelete KV data at secret/,
list/read KV metadata. Reader: can read all secret/ KV values and metadata,
cannot write. Neither may permanently destroy KV versions, delete metadata,
manage auth methods/policies/identities, create unrestricted tokens or
administer other mounts. These are additive Vault policies; inspect any
pre-existing identity policy attachments and test effective capabilities.
The built-in default policy supplies normal self-token operations.
Unassigned user must not obtain a Vault token. Check both-group membership
and removed-group fresh login; existing issued tokens may still require
separate reviewed revocation.

After tests, review every legacy OIDC role; retire obsolete roles explicitly
only after confirming no dependent users and retaining its private config.
Validate ESO, Semaphore, monitoring and Flux remain healthy. Test a fresh
ExternalSecret refresh. Do not remove the direct tunnel or the temporary
internet-egress rule within this rollout; verify consumers and propose a
separate narrow change after canonical internal authentication is proven.
Never revoke root until independent recovery and non-root workflows are
accepted. End-to-end Vault server TLS is tracked separately in #465.

## Optional privileged access and reconnects

See [time-limited operator access](privileged-access.md) for a separate, opt-in
entitlement-based role. It does not replace break-glass root recovery.

Persist only shell context/functions in a private local startup file, never
credentials. Use the actual, verified kubeconfig and context on the workstation:

~~~bash
mkdir -p "$HOME/.config/homelab"
chmod 700 "$HOME/.config/homelab"
read -r -p 'Verified kubeconfig path: ' LOCAL_KUBECONFIG
read -r -p 'Verified context: ' LOCAL_CTX
(
  umask 077
  printf 'export KUBECONFIG=%q\nexport CTX=%q\n' "$LOCAL_KUBECONFIG" "$LOCAL_CTX"
  cat <<'EOF'
kc() { kubectl --context "$CTX" "$@"; }
vp() { kc -n vault "$@"; }
kr() { kc -n vault-raft-rehearsal "$@"; }
EOF
) > "$HOME/.config/homelab/kube.sh"
line='source "$HOME/.config/homelab/kube.sh"'
grep -Fxq "$line" "$HOME/.bashrc" || printf '\n%s\n' "$line" >> "$HOME/.bashrc"
source "$HOME/.config/homelab/kube.sh"
vp get pods
~~~

Credential expiry is independent of shell reconnection. Renew the approved
short-lived credential using the established procedure; do not extend its
lifetime to work around an unrelated terminal timeout.

## Rollback

Keep the independent root session and audited backup. On any failure stop
changes, preserve all logs privately, and review the saved role and auth
config. Restore only the affected role/config fields with a verified current
or previous provider credential obtained securely from its approved store,
not a cluster-wide snapshot restore. Do not disable the mount or reassign
aliases blindly. Review the Authentik plan to revert only new bindings/groups
if necessary. The existing service, storage and workload auth are independent.
