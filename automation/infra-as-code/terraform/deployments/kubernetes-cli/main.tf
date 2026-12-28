# Native public OIDC client. No confidential secret, Vault/ESO policy, or public
# route is needed: the client talks directly to Kubernetes and uses Authentik.
module "oidc" {
  source = "../../modules/authentik-oidc"

  app_name    = "Kubernetes CLI"
  app_slug    = "kubernetes-cli"
  launch_url  = ""
  client_type = "public"

  redirect_uris = ["http://localhost:8000"]
  grant_types   = ["authorization_code", "refresh_token", "urn:ietf:params:oauth:grant-type:device_code"]

  scope_mapping_names = [
    "goauthentik.io/providers/oauth2/scope-openid",
    "goauthentik.io/providers/oauth2/scope-profile",
    "goauthentik.io/providers/oauth2/scope-email",
    "goauthentik.io/providers/oauth2/scope-offline_access",
  ]

  # Default profile scope supplies preferred_username and groups in ID tokens.
  # Per-provider issuer and ID-token claims are the provider defaults.
  groups = {
    "Kubernetes CLI Admins"  = "Kubernetes administration via native OIDC client"
    "Kubernetes CLI Viewers" = "Read-only Kubernetes access via native OIDC client"
  }
  bind_groups_to_application = true
  access_token_validity      = "minutes=5"
  refresh_token_validity     = "hours=8"
}
