# Internal OIDC application: Authentik and Vault only; never publishes Cloudflare.
terraform {
  required_providers {
    authentik = {
      source = "goauthentik/authentik"
    }
  }
}

module "authentik" {
  source = "../../modules/authentik-oidc"

  app_name      = var.app_name
  app_slug      = var.app_slug
  redirect_uris = var.redirect_uris
  launch_url    = var.launch_url
  groups        = { (var.access_group) = "Authorized users of the internal application" }
  entitlements  = {}
  grant_types   = ["authorization_code", "refresh_token"]
  scope_mapping_names = [
    "goauthentik.io/providers/oauth2/scope-openid",
    "goauthentik.io/providers/oauth2/scope-profile",
    "goauthentik.io/providers/oauth2/scope-email",
  ]
}

# Application-level authorization: OIDC authentication alone does not grant access.
resource "authentik_policy_binding" "access_group" {
  target = module.authentik.application_uuid
  group  = module.authentik.group_ids[var.access_group]
  order  = 0
}

module "vault" {
  source = "../../modules/vault-app-secret"

  vault_path = "${var.vault_path_prefix}/${var.app_slug}"
  secret_data = {
    OAUTH_CLIENT_ID     = module.authentik.client_id
    OAUTH_CLIENT_SECRET = module.authentik.client_secret
  }
  depends_on = [authentik_policy_binding.access_group]
}
