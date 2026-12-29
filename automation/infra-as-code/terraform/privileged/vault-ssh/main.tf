# Only invoke this root from an explicitly approved administrator session.
# Use the provider's AUTHENTIK_URL, AUTHENTIK_TOKEN, VAULT_ADDR and VAULT_TOKEN
# environment variables; never persist an operator token in Terraform inputs.
provider "authentik" {}

provider "vault" {
  skip_child_token = true
}

module "human_ssh" {
  source         = "../../compositions/human-ssh"
  domain         = var.domain
  yubikey_models = var.yubikey_models
  pilot_subject  = var.pilot_subject
}
