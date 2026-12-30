# High-trust, explicitly selected human platform administrator.
# Attach as a token policy ONLY to the separate, entitlement-bound role.
# Policy/identity/auth administration can create durable access. This is not
# a sandbox for an untrusted admin, and token expiry does not undo changes.
# No universal wildcard; direct recovery, seal, snapshot restore, token
# issuance, audit changes and permanent KV destruction are not granted here.

# Raft and operational visibility; snapshot GET only.
path "sys/storage/raft/configuration" {
  capabilities = ["read", "sudo"]
}
path "sys/storage/raft/autopilot/state" {
  capabilities = ["read", "sudo"]
}
path "sys/storage/raft/autopilot/configuration" {
  capabilities = ["read", "sudo"]
}
path "sys/storage/raft/snapshot" {
  capabilities = ["read", "sudo"]
}
path "sys/leader" {
  capabilities = ["read"]
}
path "sys/health" {
  capabilities = ["read"]
}
path "sys/host-info" {
  capabilities = ["read", "sudo"]
}
path "sys/audit" {
  capabilities = ["read", "sudo"]
}
path "sys/audit/*" {
  capabilities = ["read", "sudo"]
}
path "sys/leases/lookup" {
  capabilities = ["list", "update", "sudo"]
}
path "sys/leases/lookup/*" {
  capabilities = ["list", "sudo"]
}

# ACL administration via the current API. Protect the known human-access
# policies against accidental direct edits; other policy edits are high trust.
path "sys/policies/acl" {
  capabilities = ["list"]
}
path "sys/policies/acl/*" {
  capabilities = ["create", "read", "update", "delete", "list", "sudo"]
}
path "sys/policies/acl/root" {
  capabilities = ["read"]
}
path "sys/policies/acl/default" {
  capabilities = ["read"]
}
path "sys/policies/acl/homelab-oidc-*" {
  capabilities = ["read"]
}
# Legacy API is deliberately read-only.
path "sys/policy" {
  capabilities = ["read", "list"]
}
path "sys/policy/*" {
  capabilities = ["read"]
}

# Auth-mount administration, with the OIDC and token mount protected from
# direct modification. The current Kubernetes machine roles can be managed.
path "sys/auth" {
  capabilities = ["read", "sudo"]
}
path "sys/auth/*" {
  capabilities = ["create", "read", "update", "delete", "list", "sudo"]
}
path "sys/auth/oidc" {
  capabilities = ["read", "sudo"]
}
path "sys/auth/oidc/*" {
  capabilities = ["read", "sudo"]
}
path "sys/auth/token" {
  capabilities = ["read", "sudo"]
}
path "sys/auth/token/*" {
  capabilities = ["read", "sudo"]
}
path "auth/oidc/role" {
  capabilities = ["list"]
}
path "auth/oidc/role/*" {
  capabilities = ["read"]
}
path "auth/oidc/config" {
  capabilities = ["read"]
}
path "auth/kubernetes/*" {
  capabilities = ["create", "read", "update", "delete", "list", "sudo"]
}
path "auth/token/roles" {
  capabilities = ["list"]
}
path "auth/token/roles/*" {
  capabilities = ["read"]
}
path "identity/*" {
  capabilities = ["create", "read", "update", "delete", "list", "sudo"]
}

# Secrets engine configuration and discovery. Protect known production
# mount disable operations and OIDC/token auth tune aliases.
path "sys/mounts" {
  capabilities = ["read", "sudo"]
}
path "sys/mounts/*" {
  capabilities = ["create", "read", "update", "delete", "list", "sudo"]
}
path "sys/mounts/secret" {
  capabilities = ["read", "sudo"]
}
path "sys/mounts/secret/" {
  capabilities = ["read", "sudo"]
}
path "sys/mounts/ssh-client-signer" {
  capabilities = ["read", "sudo"]
}
path "sys/mounts/ssh-client-signer/" {
  capabilities = ["read", "sudo"]
}
path "sys/mounts/auth/oidc/tune" {
  capabilities = ["read", "sudo"]
}
path "sys/mounts/auth/token/tune" {
  capabilities = ["read", "sudo"]
}
path "secret/config" {
  capabilities = ["read"]
}
path "ssh-client-signer/roles" {
  capabilities = ["list"]
}
path "ssh-client-signer/roles/*" {
  capabilities = ["create", "read", "update", "delete", "list"]
}
path "ssh-client-signer/config/ca" {
  capabilities = ["read"]
}

# Dedicated human SSH pilot only. The existing oidc and automation CA remain
# protected by the earlier exact paths. This is still a high-trust, temporary
# human admin policy: do not attach these capabilities to the Semaphore role.
path "auth/oidc-ssh/config" {
  capabilities = ["create", "read", "update", "delete"]
}
path "auth/oidc-ssh/role" {
  capabilities = ["list"]
}
path "auth/oidc-ssh/role/homelab-human" {
  capabilities = ["create", "read", "update", "delete"]
}
path "ssh-human-signer/config/ca" {
  capabilities = ["create", "read", "update", "delete"]
}
path "ssh-human-signer/roles" {
  capabilities = ["list"]
}
path "ssh-human-signer/roles/homelab-human" {
  capabilities = ["create", "read", "update", "delete"]
}
