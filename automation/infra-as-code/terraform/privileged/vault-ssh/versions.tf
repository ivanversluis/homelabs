terraform {
  required_version = ">= 1.15.2"

  # Use an independently backed-up, protected state path; never share the
  # ordinary application state. Supply -backend-config=path=... at init.
  backend "local" {}

  required_providers {
    authentik = {
      source  = "goauthentik/authentik"
      version = "~> 2026.2"
    }
    vault = {
      source  = "hashicorp/vault"
      version = "~> 4.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.0"
    }
  }
}
