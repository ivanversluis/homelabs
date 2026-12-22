# Optional elevated operational access; attach only to the explicit OIDC role.
# GET-only snapshot access cannot restore a snapshot (POST).
path "sys/storage/raft/snapshot" {
  capabilities = ["read", "sudo"]
}
path "sys/storage/raft/configuration" {
  capabilities = ["read", "sudo"]
}
path "sys/storage/raft/autopilot/state" {
  capabilities = ["read", "sudo"]
}
path "sys/leader" {
  capabilities = ["read"]
}
path "sys/auth" {
  capabilities = ["read"]
}
path "sys/mounts" {
  capabilities = ["read"]
}
path "sys/policies/acl" {
  capabilities = ["list"]
}
path "sys/policies/acl/*" {
  capabilities = ["read"]
}
path "auth/kubernetes/role" {
  capabilities = ["list"]
}
path "auth/kubernetes/role/*" {
  capabilities = ["read"]
}
