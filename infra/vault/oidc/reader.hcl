# Approved KV read-only access. No lease, engine, identity or ACL administration.
path "secret/data/*" {
  capabilities = ["read"]
}
path "secret/metadata" {
  capabilities = ["list"]
}
path "secret/metadata/*" {
  capabilities = ["read", "list"]
}
