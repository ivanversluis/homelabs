# Only invoke this root from an explicitly approved administrator session.
# Pin TLS endpoints to the private domain. Authentik requires an explicit
# token argument; the ephemeral input is not persisted in plan/state.
# Vault consumes the short-lived VAULT_TOKEN directly.
provider "authentik" {
  url   = "https://auth.${var.domain}"
  token = var.authentik_token
}

provider "vault" {
  address          = "https://vault.${var.domain}"
  skip_child_token = true
}

module "human_ssh" {
  source         = "../../compositions/human-ssh"
  domain         = var.domain
  yubikey_models = var.yubikey_models
  pilot_subject  = var.pilot_subject
}
