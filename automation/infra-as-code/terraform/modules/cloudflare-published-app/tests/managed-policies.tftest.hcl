mock_provider "cloudflare" {}

variables {
  account_id     = "test-account"
  tunnel_id      = "test-tunnel"
  app_domain     = "test.example.com"
  origin_service = "http://test:80"
}

run "singleton_writer_rejected" {
  command = plan
  variables {
    manage_tunnel_config = true
  }
  expect_failures = [var.manage_tunnel_config]
}
