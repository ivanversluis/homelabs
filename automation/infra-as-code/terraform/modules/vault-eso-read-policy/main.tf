terraform {
  required_providers {
    vault = {
      source = "hashicorp/vault"
    }
  }
}

# Policy only: never read or write the values of operator-managed secrets.
resource "vault_policy" "eso_read" {
  name = var.name
  policy = join("\n", [
    for path in sort(tolist(var.secret_paths)) :
    <<-EOT
    path "secret/data/${path}" {
      capabilities = ["read"]
    }
    EOT
  ])

  lifecycle {
    prevent_destroy = true
  }
}
