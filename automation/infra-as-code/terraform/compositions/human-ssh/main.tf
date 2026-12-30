terraform {
  required_providers {
    authentik = {
      source = "goauthentik/authentik"
    }
    vault = {
      source = "hashicorp/vault"
    }
  }
}

locals {
  group        = "Homelab SSH Users"
  redirect_uri = "https://termix.${var.domain}/plugin-api/vault/oidc/callback"
}

module "mfa" {
  source         = "../../modules/authentik-ssh-mfa"
  yubikey_models = var.yubikey_models
}

# Deliberately use the Authentik-only module, not the Cloudflare/ESO composition.
# Vault consumes the confidential client directly; Termix never receives it.
module "oidc" {
  source                    = "../../modules/authentik-oidc"
  app_name                  = "Vault Human SSH"
  app_slug                  = "vault-ssh"
  redirect_uris             = [local.redirect_uri]
  launch_url                = "https://termix.${var.domain}"
  authorization_flow_slug   = module.mfa.flow_slug
  bind_groups_to_application = true
  groups                    = { (local.group) = "Approved human SSH pilot access" }
  entitlements              = {}
  sub_mode                  = "user_uuid"
  grant_types               = ["authorization_code"]
  access_token_validity     = "minutes=2"
  scope_mapping_names = [
    "goauthentik.io/providers/oauth2/scope-openid",
    "goauthentik.io/providers/oauth2/scope-profile",
    "goauthentik.io/providers/oauth2/scope-email",
  ]

  depends_on = [module.mfa]
}

module "signer" {
  source        = "../../modules/vault-human-ssh"
  issuer_url    = "https://auth.${var.domain}/application/o/vault-ssh/"
  redirect_uri  = local.redirect_uri
  client_id     = module.oidc.client_id
  client_secret = module.oidc.client_secret
  access_group  = local.group
  pilot_subject = var.pilot_subject

  depends_on = [module.oidc]
}
