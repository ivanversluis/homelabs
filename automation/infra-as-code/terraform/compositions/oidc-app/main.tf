# ─────────────────────────────────────────────────────────────────────────────
# OIDC App Composition Module
# Bundles: Authentik OIDC + Vault secret + Cloudflare published route
# ─────────────────────────────────────────────────────────────────────────────
# This composition wires the three providers together:
#   1. Creates Authentik groups + provider + application + entitlements
#   2. Stores resulting client_id/secret in Vault at the standard path
#   3. Exposes publication metadata; the deployments root owns the tunnel.
# Cloudflare Access is managed manually, never by this composition.
# ─────────────────────────────────────────────────────────────────────────────

terraform {
  required_providers {
    authentik = {
      source = "goauthentik/authentik"
    }
    vault = {
      source = "hashicorp/vault"
    }
    cloudflare = {
      source = "cloudflare/cloudflare"
    }
  }
}

# ── Authentik OIDC ───────────────────────────────────────────────────────────

module "authentik" {
  source = "../../modules/authentik-oidc"

  app_name = var.app_name
  app_slug = var.app_slug
  redirect_uris = [
    for uri in var.redirect_uris : uri
  ]
  launch_url   = "https://${var.subdomain}.${var.domain}"
  groups       = var.groups
  entitlements = var.entitlements
  bind_groups_to_application = var.bind_groups_to_application

  scope_mapping_names     = var.scope_mapping_names
  authorization_flow_slug = var.authorization_flow_slug
  invalidation_flow_slug  = var.invalidation_flow_slug
  signing_key_name        = var.signing_key_name
  grant_types             = var.grant_types
  sub_mode                = var.sub_mode
  access_token_validity   = var.access_token_validity
}

# ── Vault Secret ─────────────────────────────────────────────────────────────

module "vault" {
  source = "../../modules/vault-app-secret"

  vault_path = "${var.vault_path_prefix}/${var.app_slug}"

  secret_data = merge(
    {
      OAUTH_CLIENT_ID     = module.authentik.client_id
      OAUTH_CLIENT_SECRET = module.authentik.client_secret
    },
    var.extra_vault_data
  )
}

# ── Cloudflare Published Route ─────────────────────────────────────

module "cloudflare" {
  source = "../../modules/cloudflare-published-app"

  account_id = var.cloudflare_account_id
  tunnel_id  = var.cloudflare_tunnel_id
  app_domain = "${var.subdomain}.${var.domain}"

  origin_service       = var.cf_origin_service
  manage_tunnel_config = var.cf_manage_tunnel_config
  http_host_header     = var.cf_http_host_header
}
