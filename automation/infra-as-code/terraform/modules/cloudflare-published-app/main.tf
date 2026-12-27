# ─────────────────────────────────────────────────────────────────────────────
# Cloudflare Published Application Module
# Legacy per-application publication metadata; singleton tunnel is owned by deployments.
# ─────────────────────────────────────────────────────────────────────────────
# The previous per-application tunnel writer remains at its historical
# address with prevent_destroy, but cannot be enabled. Only the deployments
# root owns the live singleton. No Access application or policy is authored.
# ─────────────────────────────────────────────────────────────────────────────

terraform {
  required_providers {
    cloudflare = {
      source = "cloudflare/cloudflare"
    }
  }
}

data "cloudflare_zero_trust_tunnel_cloudflared_config" "existing" {
  count = var.manage_tunnel_config ? 1 : 0

  account_id = var.account_id
  tunnel_id  = var.tunnel_id
}

# Retire both historical Access writers without destroying any live objects.
# These resource-level addresses cover all counted instances in each caller.
removed {
  from = cloudflare_zero_trust_access_application.app
  lifecycle {
    destroy = false
  }
}

removed {
  from = cloudflare_zero_trust_access_application.app_managed
  lifecycle {
    destroy = false
  }
}

locals {
  existing_ingress = var.manage_tunnel_config ? try(data.cloudflare_zero_trust_tunnel_cloudflared_config.existing[0].config.ingress, []) : []

  retained_ingress = [
    for rule in local.existing_ingress : rule
    if try(rule.hostname, "") != var.app_domain && try(rule.service, "") != var.fallback_service
  ]

  managed_ingress = merge(
    {
      hostname = var.app_domain
      service  = var.origin_service
    },
    var.http_host_header == "" ? {} : {
      origin_request = {
        http_host_header = var.http_host_header
      }
    }
  )
}

resource "cloudflare_zero_trust_tunnel_cloudflared_config" "published_apps" {
  count = var.manage_tunnel_config ? 1 : 0

  account_id = var.account_id
  tunnel_id  = var.tunnel_id

  config = {
    ingress = concat(
      local.retained_ingress,
      [local.managed_ingress],
      [{ service = var.fallback_service }]
    )
  }

  lifecycle {
    # Cloudflare tunnel config is a singleton API object — it cannot be
    # destroyed via Terraform once created. Guard against accidental destroy.
    prevent_destroy = true
  }
}
