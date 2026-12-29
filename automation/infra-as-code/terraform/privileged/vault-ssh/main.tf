# Only invoke this root from an explicitly approved administrator session.
# Read only the tokens from the provider environment. Pin the TLS endpoints
# to the private domain; never persist an operator token in Terraform inputs.
provider "authentik" {
  url = "https://auth.${var.domain}"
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
