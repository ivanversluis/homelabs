terraform {
  required_providers {
    vault = {
      source = "hashicorp/vault"
    }
  }
}

locals {
  principal = "termix-human-pilot"
  role      = "homelab-human"
}

# A separate CA removes any shared trust with the existing automation CA.
# The private key is generated inside Vault; never retrieve or store it in Git.
resource "vault_mount" "human" {
  path                      = "ssh-human-signer"
  type                      = "ssh"
  description               = "Human SSH certificates only"
  default_lease_ttl_seconds = 900
  max_lease_ttl_seconds     = 900

  lifecycle {
    prevent_destroy = true
  }
}

resource "vault_ssh_secret_backend_ca" "human" {
  backend              = vault_mount.human.path
  generate_signing_key = true
  key_type             = "ssh-rsa"
  key_bits             = 3072

  lifecycle {
    prevent_destroy = true
  }
}

resource "vault_ssh_secret_backend_role" "pilot" {
  backend                  = vault_mount.human.path
  name                     = local.role
  key_type                 = "ca"
  allow_user_certificates  = true
  allow_host_certificates  = false
  allow_user_key_ids       = false
  allow_empty_principals   = false
  allowed_users            = local.principal
  default_user             = local.principal
  ttl                      = "15m"
  max_ttl                  = "15m"
  algorithm_signer         = "rsa-sha2-256"
  allowed_critical_options = ""
  allowed_extensions       = "permit-pty"
  default_extensions = {
    "permit-pty" = ""
  }

  allowed_user_key_config {
    type    = "ed25519"
    lengths = [0]
  }

  depends_on = [vault_ssh_secret_backend_ca.human]

  lifecycle {
    prevent_destroy = true
  }
}

# The plugin posts precisely these three fields. No access to KV, other
# signing roles, config/CA, token renewal, alternate principals or extensions.
resource "vault_policy" "pilot" {
  name   = "human-ssh-pilot-sign"
  policy = <<-HCL
    path "${vault_mount.human.path}/sign/${vault_ssh_secret_backend_role.pilot.name}" {
      capabilities = ["update"]
      allowed_parameters = {
        "public_key"       = []
        "cert_type"        = ["user"]
        "valid_principals" = ["${local.principal}"]
      }
      required_parameters = ["public_key", "cert_type", "valid_principals"]
    }
  HCL

  lifecycle {
    prevent_destroy = true
  }
}

resource "vault_jwt_auth_backend" "human" {
  path                = "oidc-ssh"
  type                = "oidc"
  description         = "Dedicated Authentik authorization for human SSH signing"
  oidc_discovery_url  = var.issuer_url
  bound_issuer        = var.issuer_url
  oidc_client_id      = var.client_id
  oidc_client_secret  = var.client_secret
  oidc_response_mode  = "query"
  oidc_response_types = ["code"]

  lifecycle {
    prevent_destroy = true
  }
}

resource "vault_jwt_auth_backend_role" "pilot" {
  backend                 = vault_jwt_auth_backend.human.path
  role_name               = local.role
  role_type               = "oidc"
  user_claim              = "sub"
  bound_subject           = var.pilot_subject
  bound_audiences         = [var.client_id]
  bound_claims_type       = "string"
  bound_claims            = { groups = var.access_group }
  allowed_redirect_uris   = [var.redirect_uri]
  oidc_scopes             = ["profile", "email"]
  verbose_oidc_logging    = false
  token_policies          = [vault_policy.pilot.name]
  token_type              = "service"
  token_no_default_policy = true
  token_ttl               = 120
  token_max_ttl           = 120
  token_explicit_max_ttl  = 120
  token_num_uses          = 1

  lifecycle {
    prevent_destroy = true
  }
}
