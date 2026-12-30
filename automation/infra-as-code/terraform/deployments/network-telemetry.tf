module "network_telemetry" {
  source = "./network-telemetry"
}

# Declarative adoption of the policy already attached to the ESO Vault role.
import {
  to = module.network_telemetry.module.clickhouse_eso.vault_policy.eso_read
  id = "eso-read-services-clickhouse"
}
