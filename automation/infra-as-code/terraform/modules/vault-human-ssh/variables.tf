variable "issuer_url" {
  type        = string
  description = "Dedicated Authentik issuer URL."
}

variable "client_id" {
  type        = string
  sensitive   = true
  description = "Dedicated Authentik confidential OIDC client ID."
}

variable "client_secret" {
  type        = string
  sensitive   = true
  description = "Dedicated Authentik OIDC client secret."
}

variable "redirect_uri" {
  type        = string
  description = "Exact Termix Vault plugin browser callback."
}

variable "access_group" {
  type        = string
  description = "Required Authentik group claim."
}

variable "pilot_subject" {
  type        = string
  sensitive   = true
  description = "Exact Authentik user UUID for the single pilot."

  validation {
    condition     = length(var.pilot_subject) == 36 && can(regex("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", var.pilot_subject)) && var.pilot_subject != "00000000-0000-0000-0000-000000000000"
    error_message = "Set the pilot's actual nonzero Authentik user UUID privately."
  }
}
