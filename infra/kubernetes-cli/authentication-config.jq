# Render only: no cluster access or host mutation.
# Preserve the existing Headlamp username/group mapping and add a separate CLI
# issuer/audience with an explicit identity prefix.
if ($headlamp_issuer | test("^https://[^/?#]+/application/o/headlamp/$") | not)
   or ($cli_issuer != ($headlamp_issuer | sub("headlamp/$"; "kubernetes-cli/")))
   or ($headlamp_client_id | length == 0)
   or ($cli_client_id | length == 0)
   or ($headlamp_client_id == $cli_client_id)
then error("Expected distinct client IDs and per-provider HTTPS issuer URLs on the same Authentik instance")
else {
  apiVersion: "apiserver.config.k8s.io/v1",
  kind: "AuthenticationConfiguration",
  jwt: [
    {
      issuer: {url: $headlamp_issuer, audiences: [$headlamp_client_id]},
      claimMappings: {
        username: {claim: "preferred_username", prefix: ($headlamp_issuer + "#")},
        groups: {claim: "groups", prefix: ""}
      },
      userValidationRules: [
        {expression: "!user.username.startsWith('system:')", message: "Reserved username prefix"},
        {expression: "user.groups.all(g, !g.startsWith('system:') && !g.startsWith('oidc:kubernetes-cli:'))", message: "Reserved group prefix"}
      ]
    },
    {
      issuer: {url: $cli_issuer, audiences: [$cli_client_id]},
      claimMappings: {
        username: {claim: "preferred_username", prefix: "oidc:kubernetes-cli:"},
        uid: {claim: "sub"},
        groups: {claim: "groups", prefix: "oidc:kubernetes-cli:"}
      },
      userValidationRules: [
        {expression: "!user.username.startsWith('system:')", message: "Reserved username prefix"},
        {expression: "user.groups.all(g, !g.startsWith('system:'))", message: "Reserved group prefix"},
        {expression: "user.groups.exists(g, g == 'oidc:kubernetes-cli:Kubernetes CLI Admins' || g == 'oidc:kubernetes-cli:Kubernetes CLI Viewers')", message: "Kubernetes CLI group required"}
      ]
    }
  ]
}
end
