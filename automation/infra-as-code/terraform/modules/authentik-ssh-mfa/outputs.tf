output "flow_slug" {
  description = "Dedicated human SSH certificate authorization flow."
  value       = authentik_flow.ssh.slug
}
