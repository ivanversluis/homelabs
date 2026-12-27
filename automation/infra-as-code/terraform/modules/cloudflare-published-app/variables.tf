variable "account_id" {
  description = "Cloudflare account ID"
  type        = string
  sensitive   = true
}

variable "tunnel_id" {
  description = "Existing Cloudflare Tunnel UUID that owns the published application routes"
  type        = string
  sensitive   = true
}

variable "app_domain" {
  description = "Public hostname published by the tunnel (e.g., grafana.example.com)"
  type        = string
}

variable "origin_service" {
  description = "Origin service URL used by the tunnel (e.g., http://grafana.observability.svc.cluster.local:3000)"
  type        = string
}

variable "http_host_header" {
  description = "Optional Host header override sent to the origin service"
  type        = string
  default     = ""
}

variable "fallback_service" {
  description = "Catch-all ingress service that remains last in the tunnel config"
  type        = string
  default     = "http_status:404"
}

variable "manage_tunnel_config" {
  description = "Legacy per-app tunnel writer is disabled; the deployments root owns the singleton."
  type        = bool
  default     = false
  validation {
    condition     = !var.manage_tunnel_config
    error_message = "The shared tunnel configuration must be managed only by the deployments root."
  }
}
