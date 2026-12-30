#!/usr/bin/env python3
"""Check infrastructure ownership boundaries after dashboard migration.

Requires PyYAML, kubectl and promtool; no live cluster credentials needed.
Dashboard definitions and their query/panel tests run in the Git Sync repository.
"""
import configparser
import subprocess
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'platform/observability'
GRAFANA = BASE / 'grafana'

def read(path):
    return yaml.safe_load(path.read_text())

assert not (GRAFANA / 'dashboards').exists(), 'Dashboard definitions belong in Git Sync'
assert not (GRAFANA / 'dashboards-provider-configmap.yaml').exists()
kust = read(BASE / 'kustomization.yaml')
assert not any(g['name'].startswith('grafana-dashboard-') for g in kust.get('configMapGenerator', []))
assert not any('dashboards-provider' in r for r in kust['resources'])
assert 'default_home_dashboard_path' not in read(GRAFANA / 'configmap.yaml')['data']['grafana.ini']

rendered = subprocess.check_output(['kubectl', 'kustomize', str(BASE)], text=True)
objects = [o for o in yaml.safe_load_all(rendered) if o]
cms = {o['metadata']['name']: o for o in objects if o['kind'] == 'ConfigMap'}
assert not any(n.startswith('grafana-dashboard-') or n == 'grafana-dashboards-provider' for n in cms)

# Keep inline Git Sync README rendering disabled in the rendered ConfigMap.
ini = configparser.ConfigParser(interpolation=None)
ini.read_string(cms['grafana-config']['data']['grafana.ini'])
assert ini.getboolean('feature_toggles', 'provisioning.readmes') is False
deployment = next(o for o in objects if o['kind'] == 'Deployment' and o['metadata']['name'] == 'grafana')
spec = deployment['spec']['template']['spec']
container = next(c for c in spec['containers'] if c['name'] == 'grafana')
volumes = {v['name']: v for v in spec['volumes']}
mounts = {m['name']: m for m in container['volumeMounts']}
assert volumes.keys() == mounts.keys()
assert not any(n.startswith(('dashboard-', 'dashboards-')) for n in volumes)
assert not any('/provisioning/dashboards' in m['mountPath'] or '/var/lib/grafana/dashboards' in m['mountPath'] for m in mounts.values())
assert volumes['data']['persistentVolumeClaim']['claimName'] == 'grafana-data'
assert mounts['data']['mountPath'] == '/var/lib/grafana'
pvc = next(o for o in objects if o['kind'] == 'PersistentVolumeClaim' and o['metadata']['name'] == 'grafana-data')
assert pvc['spec']['accessModes'] == ['ReadWriteOnce']
assert pvc['spec']['resources']['requests']['storage'] == '2Gi'

# Preserve file provisioning for non-dashboard resources and the signed plugin.
env = {e['name']: e for e in container['env']}
assert env['GF_PLUGINS_PREINSTALL']['value'] == 'volkovlabs-echarts-panel@7.3.0'
assert env['GF_PLUGINS_PREINSTALL_SYNC']['value'] == 'grafana-clickhouse-datasource@4.26.0'
assert not env.get('GF_PLUGINS_ALLOW_LOADING_UNSIGNED_PLUGINS')
assert env['GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET'].get('valueFrom', {}).get('secretKeyRef')
assert env['GRAFANA_DISCORD_WEBHOOK_URL'].get('valueFrom', {}).get('secretKeyRef')
for name in ['config', 'alerting-contact-points', 'alerting-notification-policies',
             'alerting-rules-longhorn', 'alerting-rules-pvc', 'alerting-rules-node-resources',
             'alerting-rules-time-sync', 'alerting-rules-pihole']:
    cm = cms[volumes[name]['configMap']['name']]
    mount = mounts[name]
    assert mount['readOnly'] and mount['subPath'] in cm['data']
    if name.startswith('alerting-'):
        assert mount['mountPath'].startswith('/etc/grafana/provisioning/alerting/')
# Keep the original non-secret data sources and project only the ESO-managed
# ClickHouse provisioning file. Missing ClickHouse credentials must not prevent
# mounting Prometheus/Loki, and projected files must not replace each other.
projection = volumes['datasources']['projected']
assert projection['defaultMode'] == 0o440
assert projection['sources'] == [
    {'configMap': {'name': 'grafana-datasources',
                   'items': [{'key': 'datasources.yaml', 'path': 'datasources.yaml'}]}},
    {'secret': {'name': 'grafana-clickhouse-datasource', 'optional': True,
                'items': [{'key': 'clickhouse.yaml', 'path': 'clickhouse.yaml'}]}},
]
mount = mounts['datasources']
assert mount['readOnly'] and mount['mountPath'] == '/etc/grafana/provisioning/datasources'
assert 'subPath' not in mount and 'subPathExpr' not in mount
datasources = yaml.safe_load(cms['grafana-datasources']['data']['datasources.yaml'])['datasources']
assert any(d['uid'] == 'prometheus' and d['url'] == 'http://prometheus:9090' for d in datasources)
assert any(d['uid'] == 'loki' for d in datasources)
assert not any(d['uid'] == 'clickhouse' for d in datasources)

clickhouse_es = next(o for o in objects if o['kind'] == 'ExternalSecret'
                     and o['metadata']['name'] == 'grafana-clickhouse-datasource')
assert clickhouse_es['metadata']['namespace'] == 'observability'
es_spec = clickhouse_es['spec']
assert es_spec['secretStoreRef'] == {'name': 'vault-backend', 'kind': 'ClusterSecretStore'}
assert es_spec['target']['name'] == 'grafana-clickhouse-datasource'
assert es_spec['target']['creationPolicy'] == 'Owner'
assert es_spec['data'] == [
    {'secretKey': 'password', 'remoteRef': {
        'key': 'services/telemetry/clickhouse/grafana', 'property': 'password'}},
    {'secretKey': 'ca', 'remoteRef': {
        'key': 'services/telemetry/clickhouse/grafana', 'property': 'ca'}},
]
template = es_spec['target']['template']['data']
assert set(template) == {'clickhouse.yaml'}
assert template['clickhouse.yaml'].count('{{ .password | toJson }}') == 1
assert template['clickhouse.yaml'].count('{{ .ca | toJson }}') == 1
synthetic = template['clickhouse.yaml'].replace('{{ .password | toJson }}', '"synthetic-password"')
synthetic = synthetic.replace('{{ .ca | toJson }}', '"synthetic-ca"')
clickhouse_sources = yaml.safe_load(synthetic)['datasources']
assert len(clickhouse_sources) == 1
clickhouse = clickhouse_sources[0]
assert clickhouse['uid'] == 'clickhouse' and clickhouse['type'] == 'grafana-clickhouse-datasource'
assert clickhouse['editable'] is False
settings = clickhouse['jsonData']
assert settings['username'] == 'grafana_reader' and settings['protocol'] == 'http'
assert settings['host'] == 'clickhouse.network-telemetry.svc.cluster.local' and settings['port'] == 8443
assert settings['secure'] is True and settings['tlsSkipVerify'] is False
assert settings['tlsAuthWithCACert'] is True
assert clickhouse['secureJsonData'] == {'password': 'synthetic-password', 'tlsCACert': 'synthetic-ca'}

prometheus = read(BASE / 'prometheus/prometheus.yml')
jobs = {j['job_name']: j for j in prometheus['scrape_configs']}
assert jobs['daikin-prometheus-exporter']['scrape_interval'] == '30s'

# ESO is the sole credential delivery mechanism. Preserve the existing
# Prometheus mount (a directory, never subPath) and scrape configuration so
# Kubernetes Secret updates are consumed without a workload rollout.
prom_dep = next(o for o in objects if o['kind'] == 'Deployment' and o['metadata']['name'] == 'prometheus')
prom_spec = prom_dep['spec']['template']['spec']
assert prom_spec['serviceAccountName'] == 'prometheus'
assert [c['name'] for c in prom_spec['containers']] == ['prometheus']
assert not prom_spec.get('initContainers')
prom_volumes = {v['name']: v for v in prom_spec['volumes']}
assert prom_volumes['vault-token']['secret']['secretName'] == 'vault-prometheus-token'
assert prom_volumes['data']['persistentVolumeClaim']['claimName'] == 'prometheus-data'
prom_mounts = {m['name']: m for m in prom_spec['containers'][0]['volumeMounts']}
token_mount = prom_mounts['vault-token']
assert token_mount['readOnly'] and 'subPath' not in token_mount and 'subPathExpr' not in token_mount
assert jobs['vault']['bearer_token_file'] == token_mount['mountPath'] + '/token'
assert jobs['vault']['metrics_path'] == '/v1/sys/metrics'
assert jobs['vault']['params'] == {'format': ['prometheus']}
generator_sa = next(o for o in objects if o['kind'] == 'ServiceAccount'
                    and o['metadata']['name'] == 'prometheus-vault-generator')
assert generator_sa['metadata']['namespace'] == 'observability'
assert generator_sa['automountServiceAccountToken'] is False
generator = next(o for o in objects if o['kind'] == 'VaultDynamicSecret'
                 and o['metadata']['name'] == 'prometheus-metrics')
assert generator['apiVersion'] == 'generators.external-secrets.io/v1alpha1'
assert generator['metadata']['namespace'] == 'observability'
gen = generator['spec']
assert gen['path'] == '/auth/token/create/prometheus-metrics'
assert gen['method'] == 'POST' and gen['resultType'] == 'Auth'
assert gen['parameters'] == {'policies': ['prometheus-metrics'], 'ttl': '1h',
                             'renewable': False, 'no_default_policy': True}
assert gen['provider']['server'] == 'http://vault.vault.svc.cluster.local:8200'
assert gen['provider']['auth'] == {'kubernetes': {
    'mountPath': 'kubernetes', 'role': 'prometheus-metrics-generator',
    'serviceAccountRef': {'name': 'prometheus-vault-generator', 'audiences': ['vault']}}}
es = next(o for o in objects if o['kind'] == 'ExternalSecret'
          and o['metadata']['name'] == 'vault-prometheus-token')['spec']
assert es['refreshPolicy'] == 'Periodic' and es['refreshInterval'] == '15m'
assert 'secretStoreRef' not in es and not es.get('data')
assert es['target']['name'] == 'vault-prometheus-token'
assert es['target']['creationPolicy'] == 'Owner'
assert es['target']['deletionPolicy'] == 'Retain'
assert es['target']['template'] == {'engineVersion': 'v2', 'mergePolicy': 'Replace',
                                   'type': 'Opaque', 'data': {'token': '{{ .client_token }}'}}
assert es['dataFrom'] == [{'sourceRef': {'generatorRef': {
    'apiVersion': generator['apiVersion'], 'kind': generator['kind'],
    'name': generator['metadata']['name']}}}]
# No new workload permissions for the generator identity.
for binding in objects:
    if binding['kind'] in ('RoleBinding', 'ClusterRoleBinding'):
        assert not any(s.get('name') == 'prometheus-vault-generator'
                       and s.get('kind') == 'ServiceAccount'
                       for s in binding.get('subjects', []))

grafana_job = jobs['grafana']
assert grafana_job['metrics_path'] == '/metrics'
assert grafana_job['static_configs'] == [{'targets': ['grafana:3000']}]
assert grafana_job['scrape_interval'] == '30s'
assert grafana_job['scrape_timeout'] == '10s'
grafana_service = next(o for o in objects if o['kind'] == 'Service' and o['metadata']['name'] == 'grafana')
assert grafana_service['spec']['type'] == 'ClusterIP'
assert any(p['port'] == 3000 for p in grafana_service['spec']['ports'])
cadvisor = jobs['kubernetes-cadvisor']
assert cadvisor['scheme'] == 'https' and cadvisor['tls_config']['ca_file']
assert not cadvisor['tls_config'].get('insecure_skip_verify', False)
assert cadvisor['authorization']['credentials_file']
assert any(r.get('replacement') == '/api/v1/nodes/$1/proxy/metrics/cadvisor' for r in cadvisor['relabel_configs'])
assert cadvisor['metric_relabel_configs'][0]['action'] == 'keep'
try:
    subprocess.run(['promtool', 'check', 'config', '--syntax-only', str(BASE / 'prometheus/prometheus.yml')],
                   check=True, text=True, capture_output=True)
except subprocess.CalledProcessError as exc:
    details = (exc.stdout or '') + (exc.stderr or '')
    if 'field kubernetes_sd_configs not found in type config.ScrapeConfig' in details:
        print('Skipping config syntax check: installed promtool lacks kubernetes_sd_configs support')
    else:
        raise

print('PASS: no legacy dashboard provisioning; Grafana PVC, datasource, alerting, plugin and scrape contracts retained')
