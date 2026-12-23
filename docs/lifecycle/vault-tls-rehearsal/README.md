# Vault verified TLS rehearsal (#465)

This directory is intentionally outside production Flux paths. No production resource, PVC, issuer or client is changed. The first experiment is a disposable in-memory Vault 2.0.4 instance; it is not evidence of HA compatibility.

## Design

Reuse cert-manager and Cloudflare DNS-01 with a dedicated namespaced ACME Issuer. The existing letsencrypt-prod ClusterIssuer obtains its token via Vault-backed ESO; using it for Vault recovery creates a dependency cycle. The separate issuer uses a manually provisioned, zone-scoped DNS Edit / Zone Read token backed up independently of Vault, along with ACME account and certificate recovery material. Never commit tokens, domain values or private keys. Public certificate transparency discloses certificate names. No public A record or ingress is required.

Production proposal: keep HTTP 8200 temporarily, introduce HTTPS 8202, retain Raft 8201. Each listener requires a distinct cluster bind address; reserve 8203 for the additional listener and test actual HA behavior before choosing advertised cluster/API addresses. Vault has a single advertised API address; redirects can break mixed-mode clients. Do not assume both listeners are safe for HA until tested. Final target HTTPS 8200 only. Preserve existing OnDelete strategy and manual unseal.

## Manual isolated smoke test

Obtain explicit approval before applying. Run locally from this directory. Use a disposable namespace only. Set DOMAIN and ACME_EMAIL from secure local sources, not shell history or Git. Create a separate Cloudflare token and keep it in an independent recovery store. Do not use production Vault credentials. Use a trusted administrative workstation.

```bash
kubectl create namespace vault-tls-rehearsal
read -rs -p 'Dedicated DNS token: ' CF_TOKEN; echo
printf '%s' "$CF_TOKEN" | kubectl -n vault-tls-rehearsal create secret generic vault-rehearsal-cloudflare --from-file=api-token=/dev/stdin
unset CF_TOKEN
envsubst '${DOMAIN} ${ACME_EMAIL}' < vault-tls-certificate.yaml | kubectl apply -f -
kubectl -n vault-tls-rehearsal wait --for=condition=Ready certificate/vault-rehearsal-tls --timeout=10m
envsubst '${DOMAIN}' < vault-rehearsal.yaml | kubectl apply -f -
kubectl -n vault-tls-rehearsal rollout status deployment/vault-rehearsal
kubectl -n vault-tls-rehearsal port-forward deployment/vault-rehearsal 18202:8202
```

In another terminal with DOMAIN set, expect HTTP 501 (uninitialized) with successful certificate validation:
```bash
curl --noproxy '*' --resolve "vault-rehearsal.$DOMAIN:18202:127.0.0.1" -sS -o /dev/null -w '%{http_code}\n' "https://vault-rehearsal.$DOMAIN:18202/v1/sys/health"
# Wrong hostname must fail TLS validation:
curl --noproxy '*' --resolve wrong.invalid:18202:127.0.0.1 https://wrong.invalid:18202/v1/sys/health
# HTTP loopback listener: expect uninitialized status (exit 2 or health response).
kubectl -n vault-tls-rehearsal exec deploy/vault-rehearsal -- vault status -address=http://127.0.0.1:8200
```

No initialization is necessary for listener smoke tests. For credential tests initialize only the disposable instance, keep generated credentials in a secure temporary location and never publish output. In-memory data is lost on restart.

Renewal: use cmctl renew on the rehearsal Certificate, wait for a new revision, verify mounted certificate changes, signal Vault with SIGHUP and compare served serial and expiry with the Secret. Verify hostname rejection and untrusted/expired certificate rejection using isolated test fixtures. Record only redacted pass/fail evidence. Clean up the disposable namespace after testing and revoke the dedicated token if no longer needed.

## Required before production approval

- Inventory all HTTP endpoints, ESO stores/generators, Semaphore and SSH signing, Prometheus, Terraform, scripts, Kong and Cloudflared, probes and recovery commands.
- Build a separate three-member Raft candidate with unique storage and service names. Test mixed listeners, forwarding and redirects, leader failover, join, manual unseal and quorum; verify no HTTP downgrade for HTTPS clients.
- Establish direct split DNS for certified internal hostname ahead of wildcard Kong routing; test resolution and both ingress/egress Calico policies for target port 8202. No public route required.
- Verify ESO refresh and Kubernetes auth, SSH issuance, Prometheus scrape, ingress upstream verification and CLI trust. No skip-verify.
- Verify independent DNS token, ACME account, domain substitution and certificate backup/restore without Vault; monitor expiry and renewal failures.
- Snapshot production Raft and verify recovery before any separately approved change. Stage certificate before listener config; restart one member at a time, unseal and verify quorum before proceeding. Migrate clients individually only after mixed-mode tests pass. Roll back clients first, then listener config with supervised member restarts. Never delete PVCs or reinitialize production.
- Remove HTTP only after all clients are verified and no legacy traffic remains.

Static review only; runtime, chart rendering and HA tests pending. This PR does not close #465.
