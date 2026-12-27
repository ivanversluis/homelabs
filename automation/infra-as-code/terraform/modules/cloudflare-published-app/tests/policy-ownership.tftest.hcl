mock_provider "cloudflare" {}

variables {
  account_id     = "test-account"
  tunnel_id      = "test-tunnel"
  app_domain     = "test.example.com"
  origin_service = "http://test:80"
}

run "manual_access_publication_metadata_only" {
  command = plan

  assert {
    condition     = length(cloudflare_zero_trust_tunnel_cloudflared_config.published_apps) == 0
    error_message = "The legacy per-application tunnel writer must stay disabled."
  }
  assert {
    condition     = output.manage_tunnel_config == false && output.origin_service == "http://test:80"
    error_message = "The module must expose publication metadata without owning the singleton."
  }
}
