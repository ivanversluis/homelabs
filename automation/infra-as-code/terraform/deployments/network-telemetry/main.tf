# The existing, operator-created ClickHouse policy is adopted, not recreated.
module "clickhouse_eso" {
  source = "../../modules/vault-eso-read-policy"
  name   = "eso-read-services-clickhouse"
  secret_paths = [
    "services/telemetry/clickhouse/accounts",
    "services/telemetry/clickhouse/ca",
    "services/telemetry/clickhouse/grafana",
  ]
}

# Separate NTC policy: ESO reads the existing registry credential and the
# operator-managed upstream settings. Never import secret values into state.
module "ntc_eso" {
  source = "../../modules/vault-eso-read-policy"
  name   = "eso-read-services-telemetry-ntc"
  secret_paths = [
    "registry/github",
    "services/telemetry/ntc/pihole",
  ]
}
