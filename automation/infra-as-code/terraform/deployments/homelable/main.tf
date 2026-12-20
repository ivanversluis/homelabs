terraform {
  required_providers {
    vault = {
      source = "hashicorp/vault"
    }
  }
}

module "oidc" {
  source = "../../compositions/oidc-internal-app"

  app_name          = "Homelable"
  app_slug          = "homelable"
  launch_url        = "https://homelable.${var.domain}"
  redirect_uris     = ["https://homelable.${var.domain}/api/v1/auth/oidc/callback"]
  access_group      = "Homelable Admins"
  vault_path_prefix = "infra"
}

# Operator-created runtime keys are deliberately not managed by Terraform.
# This separate path cannot be overwritten by the OIDC secret resource.
resource "vault_policy" "eso_read_runtime" {
  name = "eso-read-infra-homelable-runtime"

  policy = <<-EOT
    path "secret/data/infra/homelable-runtime" {
      capabilities = ["read"]
    }

    path "secret/metadata/infra/homelable-runtime" {
      capabilities = ["read", "list"]
    }
  EOT
}
