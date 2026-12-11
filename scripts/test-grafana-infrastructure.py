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
assert not env.get('GF_PLUGINS_ALLOW_LOADING_UNSIGNED_PLUGINS')
assert env['GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET'].get('valueFrom', {}).get('secretKeyRef')
assert env['GRAFANA_DISCORD_WEBHOOK_URL'].get('valueFrom', {}).get('secretKeyRef')
for name in ['config', 'datasources', 'alerting-contact-points', 'alerting-notification-policies',
             'alerting-rules-longhorn', 'alerting-rules-pvc', 'alerting-rules-node-resources',
             'alerting-rules-time-sync', 'alerting-rules-pihole']:
    cm = cms[volumes[name]['configMap']['name']]
    mount = mounts[name]
    assert mount['readOnly'] and mount['subPath'] in cm['data']
    if name.startswith('alerting-'):
        assert mount['mountPath'].startswith('/etc/grafana/provisioning/alerting/')
datasources = yaml.safe_load(cms[volumes['datasources']['configMap']['name']]['data']['datasources.yaml'])['datasources']
assert any(d['uid'] == 'prometheus' and d['url'] == 'http://prometheus:9090' for d in datasources)
assert any(d['uid'] == 'loki' for d in datasources)

prometheus = read(BASE / 'prometheus/prometheus.yml')
jobs = {j['job_name']: j for j in prometheus['scrape_configs']}
assert jobs['daikin-prometheus-exporter']['scrape_interval'] == '30s'

# The Vault-specific projected JWT is mounted only in Agent. Prometheus reads
# the renewable token through a read-only RAM volume; it must start without Vault.
prom_dep = next(o for o in objects if o['kind'] == 'Deployment' and o['metadata']['name'] == 'prometheus')
prom_spec = prom_dep['spec']['template']['spec']
assert prom_spec['serviceAccountName'] == 'prometheus'
containers = {c['name']: c for c in prom_spec['containers']}
assert not prom_spec.get('initContainers'), 'Vault must not block Prometheus startup'
agent = containers['vault-agent']
assert agent['image'].startswith('hashicorp/vault:') and not agent['image'].endswith(':latest')
prom_volumes = {v['name']: v for v in prom_spec['volumes']}
assert prom_volumes['vault-token']['emptyDir'] == {'medium': 'Memory', 'sizeLimit': '1Mi'}
assert prom_volumes['data']['persistentVolumeClaim']['claimName'] == 'prometheus-data'
assert prom_volumes['vault-jwt']['projected']['sources'] == [
    {'serviceAccountToken': {'audience': 'vault', 'expirationSeconds': 3600, 'path': 'token'}}]
assert prom_volumes['vault-jwt']['projected']['defaultMode'] == 0o440
agent_mounts = {m['name']: m for m in agent['volumeMounts']}
prom_mounts = {m['name']: m for m in containers['prometheus']['volumeMounts']}
assert agent_mounts['vault-jwt']['readOnly'] and 'vault-jwt' not in prom_mounts
assert prom_mounts['vault-token']['readOnly'] and not agent_mounts['vault-token'].get('readOnly', False)
assert prom_mounts['vault-token']['mountPath'] == agent_mounts['vault-token']['mountPath'] == '/run/vault-token'
assert agent['securityContext']['runAsUser'] == prom_spec['securityContext']['runAsUser']
assert agent['securityContext']['readOnlyRootFilesystem']
assert agent['securityContext']['allowPrivilegeEscalation'] is False
assert agent['securityContext']['capabilities']['drop'] == ['ALL']
assert jobs['vault']['authorization'] == {'type': 'Bearer', 'credentials_file': '/run/vault-token/token'}
assert 'bearer_token_file' not in jobs['vault']
assert jobs['vault']['metrics_path'] == '/v1/sys/metrics'
assert jobs['vault']['params'] == {'format': ['prometheus']}
agent_hcl = cms[prom_volumes['vault-agent-config']['configMap']['name']]['data']['agent.hcl']
assert 'exit_after_auth = false' in agent_hcl
assert 'mount_path = "auth/kubernetes"' in agent_hcl
assert 'role       = "prometheus-metrics"' in agent_hcl
assert 'token_path = "/run/vault-jwt/token"' in agent_hcl
assert 'path = "/run/vault-token/token"' in agent_hcl
assert 'mode = "0600"' in agent_hcl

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
