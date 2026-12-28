module "oidc" {
  source = "../../compositions/oidc-app"

  app_name  = "Vault"
  app_slug  = "vault"
  subdomain = "vault"
  domain    = var.domain

  redirect_uris = [
    "https://vault.${var.domain}/ui/vault/auth/oidc/oidc/callback",
    "http://localhost:8250/oidc/callback",
  ]

  groups = {
    "Vault Admins"  = "Vault KV administrators"
    "Vault Readers" = "Vault KV readers"
  }
  entitlements = {
    "Vault Platform Operator" = "Time-limited operational inspection"
    "Vault Platform Admin"    = "Time-limited high-trust platform administration"
  }
  # Entitlements only: no permanent user/group grants.
  bind_groups_to_application = true
  grant_types                = ["authorization_code", "refresh_token"]

  vault_path_prefix = "infra"

  cloudflare_account_id   = var.cloudflare_account_id
  cloudflare_tunnel_id    = var.cloudflare_tunnel_id
  cloudflare_team_name    = var.cloudflare_team_name
  cf_origin_service       = "http://vault.vault.svc.cluster.local:8200"
  cf_manage_tunnel_config = false
}
