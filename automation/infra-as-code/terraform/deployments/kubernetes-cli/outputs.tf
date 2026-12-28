output "authentik_slug" {
  value = module.oidc.application_slug
}

output "client_id" {
  description = "Public client ID; retrieve privately, not in CI logs."
  value       = module.oidc.client_id
  sensitive   = true
}
