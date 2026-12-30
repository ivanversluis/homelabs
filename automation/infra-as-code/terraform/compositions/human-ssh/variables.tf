variable "domain" {
  description = "Private homelab domain from the protected Terraform environment."
  type        = string
  sensitive   = true
}

variable "yubikey_models" {
  description = "Exact approved YubiKey device-type descriptions."
  type        = set(string)
}

variable "pilot_subject" {
  description = "Exact Authentik pilot user UUID."
  type        = string
  sensitive   = true
}
