# Human SSH access via Termix, Vault and Authentik

## Design and scope

This is an opt-in pilot; merging this change neither provisions a signer nor
modifies a target host. The regular Terraform application root, existing
Termix login, Vault Admin/Reader OIDC roles, Semaphore Kubernetes-auth role,
`ssh-client-signer` automation CA, Cloudflare and Kubernetes NetworkPolicies
are unchanged. Do not grant the service account human CA administration.

```mermaid
flowchart TD
    T[Termix host connection] --> V[Vault oidc-ssh auth mount]
    V --> A[Dedicated Authentik Vault Human SSH application]
    A --> G{Approved subject and group}
    G -->|Allow| O[TOTP verification]
    O --> Y[YubiKey WebAuthn verification with PIN or user verification]
    Y --> V2[Vault one-use signing token]
    V2 --> C[Dedicated SSH human CA: 15 minute certificate]
    C --> S[Debian pilot account]
```

The application group is `Homelab SSH Users`; the Vault role additionally
matches exactly one immutable Authentik user UUID, issuer and audience.
Signing uses an ephemeral Ed25519 key, not the YubiKey's SSH private key.
Vault generates and retains a separate RSA CA private key. The only signing
principal is `termix-human-pilot`; the pilot's existing Linux account is mapped
to that principal by a root-owned principals file. The certificate has
`permit-pty` only; no agent, X11 or port forwarding extension. This does not
limit commands/sudo available to the OS account.

TOTP and WebAuthn are two mandatory sequential authorization stages, with
no "skip if recently authenticated", enrollment or recovery-code fallback.
The WebAuthn stage requires a known approved YubiKey device type and user
verification. Type filtering is not cryptographic proof of a particular
physical token: enroll under operator supervision and verify the actual
registered key. Unknown/unclassified WebAuthn devices on the pilot account
cause this dedicated flow to deny (even if an approved device also exists).
Do not weaken the restriction or remove recovery credentials casually.

The OIDC grant is authorization-code only, without refresh-token grant; the
Vault service token has a 120-second explicit cap, one use and no default
policy. The ACL restricts the single sign endpoint and its three parameters.
Vault identity/entity policies are additive: do not merge the new identity
alias into an elevated Vault entity or attach any additional policies.
Termix's plugin caches the signed key/certificate for its validity window;
MFA is requested for new issuance, **not necessarily for every reconnect**.
Certificate expiry does not terminate an already established SSH session.
Removing group membership blocks future issuance, not an already issued
certificate. Ordinary SSH keys/passwords remain usable during the pilot.

## 1. Enroll both factors and gather private inputs

1. Keep a working management session and independent console/recovery access.
   Verify the Vault snapshot and Terraform state backup and current SSH access.
2. In Authentik User Settings > MFA Devices, enroll/verify TOTP using an
   authenticator app. Add a WebAuthn security key, use the USB/NFC YubiKey
   and its FIDO2 PIN if prompted, then physically touch it. Do not choose a
   synced passkey or platform authenticator. Enroll a second approved
   hardware key where available; backup TOTP/recovery independently.
3. In the Authentik admin interface inspect the actual WebAuthn device record
   and its device type. From the WebAuthn stage's device-type catalog obtain
   the exact YubiKey description(s), not the marketing name or credential ID.
   The Terraform data source resolves those exact descriptions to AAGUIDs.
   If a device is unclassified, try a supported browser and supervised
   re-enrollment; review existing unclassified credentials with the account
   owner and independent recovery before removing any.
4. Obtain the pilot account's UUID from the Authentik user detail/API
   (`uuid`, not integer PK, email or username). Do not put that value,
   registered key data, domain, credentials, JWTs or Terraform state in Git.
   Keep the app group empty until the flow and Vault role are reviewed.

## 2. Provision through a separate privileged Terraform root

The root is `automation/infra-as-code/terraform/privileged/vault-ssh`. It
composes the Authentik dual-MFA module, existing Authentik OIDC module and
Vault human SSH module. Its provider lock matches the standard application
root. It deliberately has no Cloudflare provider and no ESO or app KV
secret writer. The OIDC client secret is passed directly to Vault and is
sensitive in state. The CA private key never leaves Vault.

The existing optional, high-trust `platform-admin` Vault role is the
operator path, not the daily `homelab` role. Follow
[privileged access](../../infra/vault/oidc/privileged-access.md) first if not
activated, with independent review and time-limited entitlement; do not
persist a privileged token or use the normal Semaphore service-account
identity. The reviewed change to `platform-admin.hcl` adds exact new
configuration paths. An independently authorized Vault administrator must
apply this policy revision (after comparing the live policy with the tracked
version and ensuring no foreign edits are lost):

```bash
vault policy write homelab-oidc-platform-admin infra/vault/oidc/platform-admin.hcl
```

The existing platform-admin policy protects the homelab-oidc-* policies from
self-modification, so use a separately authorized policy administrator for
this one-time reviewed bootstrap. Do not overwrite a different live policy;
stop and reconcile first. Obtain
a fresh, approved short-lived platform-admin OIDC session. Verify capability
on `sys/auth/oidc-ssh`, `sys/mounts/ssh-human-signer`,
`auth/oidc-ssh/config`, `auth/oidc-ssh/role/homelab-human`,
`ssh-human-signer/config/ca`, `ssh-human-signer/roles/homelab-human` and
`sys/policies/acl/human-ssh-pilot-sign`. Also verify no privilege escalation
of the routine Semaphore identity. The administrative policy is high trust:
auth/ACL/CA administration can grant durable access.

Run from a trusted administrator shell using TLS-verified existing internal
Vault and Authentik URLs. A dedicated manually approved Semaphore template
may use the same commands and a separate protected state path on its PVC,
but must not store operator credentials in task variables, shared ESO
secrets, the regular Terraform state, runner logs or scheduled jobs. If
secure one-time credential injection is unavailable, use the trusted
workstation instead. Ensure the provider/API endpoint is reachable from
that shell. Do not run these commands inside Termix.

```bash
umask 077
read -r -p 'Homelab domain: ' TF_VAR_domain
read -r -p 'Pilot Authentik user UUID: ' TF_VAR_pilot_subject
read -r -p 'Approved YubiKey catalog descriptions (JSON array): ' TF_VAR_yubikey_models
export TF_VAR_domain TF_VAR_pilot_subject TF_VAR_yubikey_models
export AUTHENTIK_URL="https://auth.$TF_VAR_domain"
export VAULT_ADDR="https://vault.$TF_VAR_domain"
read -r -s -p 'Approved Authentik administration API token: ' AUTHENTIK_TOKEN
printf '\n'
export AUTHENTIK_TOKEN
# Terraform requires an explicit ephemeral token input; the API patch also
# uses AUTHENTIK_TOKEN. Keep both in the protected shell, never in a tfvars file.
export TF_VAR_authentik_token="$AUTHENTIK_TOKEN"
# Do not use set -x; use a short-lived, separately approved OIDC session.
VAULT_TOKEN="$(vault login -method=oidc -token-only role=platform-admin)" &&
  export VAULT_TOKEN
```

Stop if login failed or either token is empty. The JSON array looks like
`["YubiKey 5C"]` only if that is the exact catalog description for the
registered device. On a private workstation use a persistent directory
outside the checkout; on the protected Semaphore PVC select a distinct
persistent state location. Never reuse the ordinary app state.

```bash
STATE_DIR="$HOME/.local/state/homelab-vault-ssh"
# For a secure manually approved Semaphore shell, instead use a dedicated
# subdirectory of its existing protected Terraform state PVC.
install -d -m 0700 "$STATE_DIR"
export TF_DATA_DIR="$STATE_DIR/.terraform"
cd automation/infra-as-code/terraform/privileged/vault-ssh
terraform init -input=false -lockfile=readonly \
  -backend-config="path=$STATE_DIR/terraform.tfstate"
terraform validate
terraform plan -input=false -out="$STATE_DIR/pilot.plan"
```

Before first apply, ensure the new Authentik application/flow/group and
Vault auth/secret mounts/policy/roles do not already exist. Stop on existing
objects: review and import deliberately rather than overwriting them.
Review the plan locally. Only the new human SSH resources should be created:
no replacements, removals, existing providers, Cloudflare or other Vault
paths. Plan files (even redacted CLI output) are private. If the time-limited
operator token expires, obtain a fresh one before applying the same reviewed
plan; supply the ephemeral Authentik token again in the protected shell.

```bash
terraform apply -input=false "$STATE_DIR/pilot.plan"
rm -f "$STATE_DIR/pilot.plan"
vault auth list
vault secrets list
vault read ssh-human-signer/roles/homelab-human
vault read auth/oidc-ssh/role/homelab-human
vault policy read human-ssh-pilot-sign
```

Inspect these locally; do not publish output. Verify the Authentik provider
has authorization code only, its authorization flow contains precisely both
ordered validate stages with deny and fresh challenges, strict exact callback,
and the app group policy is enforced. Verify that no privileged Vault policy
is attached to the new auth role/alias/entity. The role and CA have destroy
guards; no automated destruction/rotation. Protect and back up the
separate state and Vault snapshot.

## 3. Validate transport and configure Termix

The existing Termix policy allows egress to Kong (TCP/8443 after DNAT) and
Vault already has the matching Kong ingress policy. Same for Vault to
Authentik via Kong. Do not allow direct Internet access or add a wildcard
signer host. Confirm private DNS maps both service FQDNs to approved internal
ingress and TLS verification succeeds on the actual client:

```bash
kubectl -n termix exec deployment/termix -- node -e '
  const url = "https://" + process.argv[1] + "/v1/sys/health";
  fetch(url, {signal: AbortSignal.timeout(8000)})
    .then(r => { console.log("Vault HTTP", r.status); if (r.status !== 200) process.exitCode = 1; })
    .catch(e => { console.error(e.message); process.exitCode = 1; });
' -- "vault.$TF_VAR_domain"
./scripts/zero-trust-validate.sh --namespace termix
```

(The second command runs from the repository root.) A reachable health
endpoint is not evidence that the full OIDC callback works. If it resolves to
a public address, fix split DNS/internal routing; do not relax egress or use
`NODE_TLS_REJECT_UNAUTHORIZED=0`. Preserve the existing default-deny.

In Termix Settings > SSH Certificate Signer, set **Allowed private signer
hosts** to the single Vault FQDN `vault.<domain>` (not a URL). The plugin
version 1.2.0 backend constructs the callback as
`https://termix.<domain>/plugin-api/vault/oidc/callback`. The plugin is
rendered inside an iframe; a frame-relative path displayed in UI may differ.
Use the canonical backend URL in both Authentik and Vault; confirm the
actual `redirect_uri` in the authorization request. If the installed plugin
uses a different path, stop and investigate the version rather than allowing
a wildcard or adding insecure redirects.

Create a separate, unshared signer profile from the pilot host's
Authentication Method > Vault > Manage signer profiles > New profile:

| Setting | Value |
| --- | --- |
| Signer | HashiCorp Vault |
| Server Address | `https://vault.<domain>` |
| Namespace | blank (Vault OSS) |
| OIDC Auth Mount | `oidc-ssh` |
| OIDC Role | `homelab-human` |
| SSH Secrets Mount | `ssh-human-signer` |
| SSH Signer Role | `homelab-human` |
| Valid Principals | `termix-human-pilot` |
| Ephemeral Key Type | `ssh-ed25519` |

Do not share the profile or replace the existing known-good host entry.
Create a separate pilot host entry with the existing Debian account's
actual OS username and select this profile. The Termix per-user plugin
profile and MFA enrollment are manual, since no supported declarative API
for these user-specific settings is assumed.

## 4. Install the CA on one Debian VM

From the same trusted operator shell, retrieve only the public CA key
and check its fingerprint; securely convey it to the pilot playbook. Use
the exact same CA public key from Vault, not the automation CA. Keep an
independent working SSH/console session open.

```bash
PILOT_CA="$(vault read -field=public_key ssh-human-signer/config/ca)"
printf '%s\n' "$PILOT_CA" | ssh-keygen -lf -
read -r -p 'Pilot Debian host (existing trusted SSH endpoint): ' PILOT_HOST
read -r -p 'Existing non-root Debian account: ' PILOT_USER
PILOT_VARS="$(mktemp)"
jq -n --arg key "$PILOT_CA" --arg user "$PILOT_USER" '{
  termix_human_ssh_pilot_confirm: true,
  termix_human_ssh_ca_public_key: $key,
  termix_human_ssh_pilot_user: $user
}' > "$PILOT_VARS"
# From the repository root. Validate the host key independently.
ansible-playbook -i "$PILOT_HOST," -u "$PILOT_USER" \
  automation/ansible/playbooks/103-termix-human-ssh-pilot.yml \
  --limit "$PILOT_HOST" --extra-vars "@$PILOT_VARS" --ask-become-pass
rm -f "$PILOT_VARS"
unset PILOT_CA PILOT_HOST PILOT_USER PILOT_VARS
```

Add `--ask-pass` if the existing recovery/login route uses a password
rather than the local SSH agent. Use an existing admin SSH route with sudo
if it differs from the pilot OS user. Never disable host-key checking.
The playbook requires one Debian host, verifies that the account is not
root/ansible, refuses conflicting CA trust and pre-existing unrelated files,
checks effective sshd configuration for the pilot/root/ansible, reloads
rather than restarts, and removes only newly added files on failure.
It does not create an account, change sudo, passwords, existing keys,
firewalls or global SSH rules. If the existing configuration has other
Match Address or Match Host conditions, check effective settings for the
actual Termix source IP before use. Verify a fresh independent login using
the original method after reload.

## 5. Acceptance matrix before wider rollout

In Authentik, grant membership in `Homelab SSH Users` only to the enrolled
pilot after the above review. Start with that group empty and verify denial. Record the resolved AAGUID in the configured WebAuthn validation stage, and confirm it matches the actual enrolled hardware key. If duplicate catalog descriptions resolve to a different AAGUID, stop rather than broadening the allowlist.

| Test | Expected |
| --- | --- |
| Pilot without application group (including existing SSO session) | denied |
| Other subject with group (temporary test membership; remove immediately) | Vault denies |
| Pilot with no TOTP, wrong TOTP or declined challenge | denied |
| Pilot with missing, unknown or non-approved WebAuthn device; cancel/touch refused | denied |
| Pilot with both correct factors, even with an existing Authentik SSO session | new signing requires both |
| Valid factors, but another principal or omitted fields | sign denied |
| Token reused, or attempted other Vault API path | denied |
| Valid user certificate signed by human CA for pilot principal | pilot succeeds; root/ansible/other hosts deny |
| Original password/key session and existing Semaphore task | still work |
| Reconnect after the certificate expires | requires new authorization and both factors |
| Remove application group while already logged in to Authentik | fresh issuance denied |
| Overall Termix / Vault / Authentik / VM reachability and public egress denial | unchanged |

Use test identities and a fresh login for negative cases; don't remove your
only registered factors. A one-use token is consumed by token lookup or
capability inspection as well, so inspect its role and Vault audit events
from a separate privileged session, not via the signer's token. Verify
the signed certificate principal, actual expiration and CA fingerprint
using approved local audit or test evidence, and correlate the two
Authentik stage events, issuance and SSH authentication. Do not export
the plugin's cached private key, OIDC responses, or Vault token. Require
all tests to pass before expanding the CA to other hosts. The pilot allows
existing SSH methods; a move to certificate-only access requires a separate
review and independent break-glass path.

## 6. Revoke / rollback

Remove the pilot's group membership immediately to deny new issuance.
The existing certificate remains valid until expiry on a trusting host;
for faster revocation remove the *human* CA trust from the pilot using the
independent admin session, then validate and reload. Established sessions
must be terminated separately when appropriate. For the one-host pilot
only, inspect the exact files and remove them if they are the managed
files from this playbook, not someone else's configuration:

```bash
sudo rm /etc/ssh/sshd_config.d/60-termix-human-pilot.conf \
  /etc/ssh/termix-human-pilot-principals /etc/ssh/termix-human-pilot-ca.pub
sudo /usr/sbin/sshd -t && sudo systemctl reload ssh
```

Verify independent login. Do not disable existing Vault `oidc` or
`ssh-client-signer` mounts, delete Terraform state, or destroy the new CA
blindly. Revoke the elevated operator token (if authorized), remove the
temporary platform-admin entitlement, and unset sensitive shell inputs
after work. Keep CA/state backups private. Future rollout, certificate-only
SSH, per-user principals and certificate revocation lists require a separate
change once the pilot has passed.

## References

- [Termix Vault plugin v1.2.0](https://github.com/Termix-SSH/Plugin-Vault/blob/v1.2.0/docs/index.md)
- [Termix plugin callback and signing behavior](https://github.com/Termix-SSH/Plugin-Vault/blob/v1.2.0/src/backend/auth-session.ts)
- [Termix signer request fields](https://github.com/Termix-SSH/Plugin-Vault/blob/v1.2.0/src/backend/vault-client.ts)
- [Authentik authenticator validation stages](https://docs.goauthentik.io/add-secure-apps/flows-stages/stages/authenticator_validate/)
- [Authentik WebAuthn stage](https://docs.goauthentik.io/add-secure-apps/flows-stages/stages/authenticator_webauthn/)
- [Vault SSH signed certificates](https://developer.hashicorp.com/vault/docs/secrets/ssh/signed-ssh-certificates)
- [Vault JWT/OIDC roles](https://developer.hashicorp.com/vault/api-docs/auth/jwt)
- [Vault policy parameter restrictions](https://developer.hashicorp.com/vault/docs/concepts/policies)
