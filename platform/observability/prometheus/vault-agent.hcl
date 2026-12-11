exit_after_auth = false

vault {
  address = "http://vault.vault.svc.cluster.local:8200"
}

auto_auth {
  method "kubernetes" {
    mount_path = "auth/kubernetes"
    config = {
      role       = "prometheus-metrics"
      token_path = "/run/vault-jwt/token"
    }
  }

  sink "file" {
    config = {
      path = "/run/vault-token/token"
      mode = "0600"
    }
  }
}
