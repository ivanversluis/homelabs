terraform {
  required_providers {
    authentik = {
      source = "goauthentik/authentik"
    }
  }
}

data "authentik_webauthn_device_type" "approved" {
  for_each    = var.yubikey_models
  description = each.value
}

locals {
  allowed_aaguids = sort([for model in data.authentik_webauthn_device_type.approved : model.aaguid])
}

resource "authentik_flow" "ssh" {
  name               = "Human SSH certificate authorization"
  title              = "Authorize SSH certificate: TOTP and security key"
  slug               = "vault-ssh-dual-mfa"
  designation        = "authorization"
  authentication     = "require_authenticated"
  policy_engine_mode = "all"
}

# Separate stages are mandatory: one stage with two device classes is OR, not AND.
resource "authentik_stage_authenticator_validate" "totp" {
  name                  = "vault-ssh-validate-totp"
  device_classes        = ["totp"]
  not_configured_action = "deny"
  last_auth_threshold   = "seconds=0"
}

resource "authentik_stage_authenticator_validate" "yubikey" {
  name                          = "vault-ssh-validate-yubikey"
  device_classes                = ["webauthn"]
  not_configured_action         = "deny"
  last_auth_threshold           = "seconds=0"
  webauthn_allowed_device_types = local.allowed_aaguids
  webauthn_user_verification    = "required"
  webauthn_hints                = ["security-key"]

  lifecycle {
    precondition {
      condition     = length(local.allowed_aaguids) > 0 && !contains(local.allowed_aaguids, "00000000-0000-0000-0000-000000000000")
      error_message = "At least one known YubiKey device type is required."
    }
  }
}

# Authentik's validation stage filters known device types but can accept a
# credential with no associated type. Deny that ambiguity at flow level:
# a failed stage-level policy would skip the stage, not deny the flow.
resource "authentik_policy_expression" "known_device" {
  name              = "vault-ssh-require-known-yubikey"
  execution_logging = false
  expression        = <<-PYTHON
    from authentik.stages.authenticator_webauthn.models import WebAuthnDevice

    if not request.user.is_authenticated:
        return False

    devices = WebAuthnDevice.objects.filter(user=request.user, confirmed=True)
    if devices.filter(device_type__isnull=True).exists():
        return False
    return devices.filter(device_type_id__in=${jsonencode(local.allowed_aaguids)}).exists()
  PYTHON
}

resource "authentik_policy_binding" "known_device" {
  target         = authentik_flow.ssh.uuid
  policy         = authentik_policy_expression.known_device.id
  order          = 0
  failure_result = false
}

resource "authentik_flow_stage_binding" "totp" {
  target = authentik_flow.ssh.uuid
  stage  = authentik_stage_authenticator_validate.totp.id
  order  = 10
}

resource "authentik_flow_stage_binding" "yubikey" {
  target = authentik_flow.ssh.uuid
  stage  = authentik_stage_authenticator_validate.yubikey.id
  order  = 20
}
