# Routine KV management only. Metadata deletion and permanent destruction are excluded.
path "secret/data/*" {
  capabilities = ["create", "read", "update", "delete"]
}
path "secret/metadata" {
  capabilities = ["list"]
}
path "secret/metadata/*" {
  capabilities = ["read", "list"]
}
path "secret/delete/*" {
  capabilities = ["update"]
}
path "secret/undelete/*" {
  capabilities = ["update"]
}
