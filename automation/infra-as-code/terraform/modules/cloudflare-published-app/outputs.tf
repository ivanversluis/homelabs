output "hostname" {
  description = "Published hostname managed in the tunnel config"
  value       = var.app_domain
  sensitive   = true
}

output "origin_service" {
  description = "Origin service URL used by the tunnel"
  value       = var.origin_service
}

output "tunnel_id" {
  description = "Existing singleton tunnel UUID (metadata only)"
  value       = var.tunnel_id
  sensitive   = true
}

output "manage_tunnel_config" {
  description = "Whether this module instance manages the tunnel config"
  value       = var.manage_tunnel_config
}
