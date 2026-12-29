variable "yubikey_models" {
  description = "Exact YubiKey device-type descriptions from the Authentik catalog (not generic passkeys)."
  type        = set(string)

  validation {
    condition     = length(var.yubikey_models) > 0 && alltrue([for model in var.yubikey_models : can(regex("(?i)^YubiKey\\b", model))])
    error_message = "Select at least one exact YubiKey device-type description from Authentik."
  }
}
