variable "domain" {
  description = "Base domain used for the Gatus OIDC redirect URI and launch URL"
  type        = string
  sensitive   = true
}

variable "cloudflare_account_id" {
  description = "Cloudflare account ID"
  type        = string
  sensitive   = true
}

variable "cloudflare_zone_id" {
  description = "Cloudflare DNS zone ID for the domain (used to create the gatus CNAME record)"
  type        = string
  sensitive   = true
}

variable "cloudflare_tunnel_id" {
  description = "Cloudflare Tunnel UUID (used as CNAME target for gatus.domain)"
  type        = string
  sensitive   = true
}

variable "cloudflare_team_name" {
  description = "Cloudflare Zero Trust team name"
  type        = string
  sensitive   = true
}

variable "gatus_discord_webhook_url" {
  description = "Optional Discord webhook URL for Gatus notifications"
  type        = string
  sensitive   = true
  default     = ""
}

variable "gatus_portainer_monitor_token" {
  description = "Portainer API key for Gatus monitoring checks (x-api-key header)"
  type        = string
  sensitive   = true
  default     = ""
}

variable "gatus_gitlab_monitor_token" {
  description = "GitLab personal access token for Gatus monitoring checks (PRIVATE-TOKEN header)"
  type        = string
  sensitive   = true
  default     = ""
}
