#!/usr/bin/env python3
"""Validate provisioned dashboards, datasource/link contracts and real PromQL.

Requires PyYAML, kubectl and promtool. Tests repository configuration and sample
metric semantics; live target health and user-created Grafana dashboards require
separate post-deployment verification.
"""
import json
import re
import subprocess
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'platform/observability'
GRAFANA = BASE / 'grafana'
SOURCE = GRAFANA / 'dashboards'


def read_yaml(path):
    return yaml.safe_load(path.read_text())


def panels(dashboard):
    for panel in dashboard['panels']:
        yield panel
        yield from panel.get('panels', [])


def expand(expr, values=None):
    values = {'__rate_interval': '5m', '__interval': '5m', '__interval_ms': '300000',
              'namespace': '.*', 'pvc': '.*',
              'pod': '.*', 'node': '.*', 'device': '.*', 'client': 'client-a',
              'device_id': '.*', 'solar_goal_kwh_m2': '1.0', '__from': '0', '__to': '300',
              '__range_s': '300', 'elec_t1_eur_kwh': '0.2703',
              'elec_t2_eur_kwh': '0.2703', 'credit_t1_eur_kwh': '0.2703',
              'credit_t2_eur_kwh': '0.2703', 'feedin_fee_eur_kwh': '0',
              'elec_fixed_eur_day': '-0.13', 'gas_eur_m3': '1.59',
              'gas_fixed_eur_day': '1.04', 'shelly_device_id': '.*',
              'heating_reference_c': '20', 'hotwater_m3_day': '0.5',
              'setpoint_delta_c': '0.5', 'gas_supply_eur_day': '0',
              'gas_network_eur_day': '0', 'elec_supply_eur_day': '0',
              'fixed_cost_detail': '0',
              'elec_network_eur_day': '0', 'tax_reduction_eur_day': '0',
              **(values or {})}
    # Consume the entire Grafana interpolation, including date:seconds.
    # The old pattern only consumed ':date', leaving ':seconds}' for promtool.
    return re.sub(r'\$\{(\w+)(?::\w+)*\}|\$(\w+)', lambda m: values[m[1] or m[2]], expr)


assert expand('last_over_time(up[15m] @ ${__from:date:seconds})') == 'last_over_time(up[15m] @ 0)'
assert expand('last_over_time(up[15m] @ ${__to:date:seconds})') == 'last_over_time(up[15m] @ 300)'
assert expand('up{namespace="$namespace"}') == 'up{namespace=".*"}'


dashboards = {}
paths = {}
for path in sorted(SOURCE.rglob('*.json')):
    dashboard = json.loads(path.read_text())  # Reject concatenated JSON.
    uid = dashboard['uid']
    assert uid not in dashboards, f'Duplicate UID: {uid}'
    dashboards[uid] = dashboard
    paths[uid] = path
assert len(dashboards) >= 21, 'Expected the existing dashboards and two entry points'

# Energy accounting must use boundary meter registers and make contract input editable.
energy = dashboards['home-energy-insights']
assert energy['timezone'] == 'Europe/Amsterdam'
assert energy['time'] == {'from': 'now/d', 'to': 'now'}
assert energy['editable'] is False
# Eight existing editable price fields plus one Shelly selector and three
# editable heating model inputs. The selector is a Prometheus query variable.
energy_vars = {v['name']: v for v in energy['templating']['list']}
assert len(energy_vars) == 12
assert sum(v['type'] == 'textbox' for v in energy_vars.values()) == 11
assert energy_vars['shelly_device_id']['type'] == 'query'
assert all(energy_vars[n]['type'] == 'textbox' for n in
           ['heating_reference_c', 'hotwater_m3_day', 'setpoint_delta_c'])
energy_panels = {p['id']: p for p in energy['panels']}
for panel_id, register in [(1, 'dsmr_electricity_import_total_kwh_tariff_1'),
                            (2, 'dsmr_electricity_export_total_kwh_tariff_1'),
                            (4, 'dsmr_gas_total_m3'),
                            (5, 'goodwe_total_generation_kwh')]:
    expr = energy_panels[panel_id]['targets'][0]['expr']
    assert register in expr
    assert '${__from:date:seconds}' in expr and '${__to:date:seconds}' in expr
    assert 'last_over_time(' in expr and '[15m] @' in expr
for chart_id, duration in [(20, '1h'), (23, '1d'), (26, '30d')]:
    expr = energy_panels[chart_id]['targets'][0]['expr']
    assert f'offset {duration}' in expr, (chart_id, expr)
# Monthly comparisons use a query range and time->local-month->diff transform.
# Panel ids and old rolling charts are retained, so their references remain stable.
for monthly_id in range(202, 210):
    monthly = energy_panels[monthly_id]
    assert monthly['type'] == 'table'
    assert monthly['targets'][0]['range'] and not monthly['targets'][0]['instant']
    assert monthly['targets'][0]['format'] == 'table'
    assert 'last_over_time(' in monthly['targets'][0]['expr']
    assert monthly['transformations'][0]['id'] == 'formatTime'
    assert monthly['transformations'][0]['options']['timezone'] == 'Europe/Amsterdam'
    assert monthly['transformations'][1]['id'] == 'groupBy'
    assert monthly['transformations'][1]['options']['fields']['Value']['aggregations'] == ['diff', 'count']
assert 'dsmr_gas_total_m3' in energy_panels[202]['targets'][0]['expr']
assert 'tariff_1' in energy_panels[203]['targets'][0]['expr']
assert 'tariff_2' in energy_panels[203]['targets'][0]['expr']
assert 'goodwe_total_generation_kwh' in energy_panels[205]['targets'][0]['expr']
assert 'shelly_temperature_celsius' in energy_panels[211]['targets'][0]['expr']
assert 'shelly_humidity_percent' in energy_panels[212]['targets'][0]['expr']
assert 'weather_temperature_celsius' in energy_panels[213]['targets'][0]['expr']
assert 'daikin_outdoor_temperature_celsius' in energy_panels[214]['targets'][0]['expr']
assert 'weather_forecast_temperature_celsius' in energy_panels[223]['targets'][0]['expr']
assert 'weather_up' in energy_panels[223]['targets'][0]['expr']
assert 'gas_eur_m3' in energy_panels[8]['targets'][0]['expr']
assert '__range_s' in energy_panels[9]['targets'][0]['expr']
# Compact dashboard, including the latest KPI cards and grouped monthly bars.
monthly = dashboards['home-energy-monthly']
assert monthly['timezone'] == 'Europe/Amsterdam'
assert monthly['time'] == {'from': 'now-5M/M', 'to': 'now'}
monthly_panels = {p['id']: p for p in panels(monthly)}
assert monthly['uid'] != energy['uid']
assert set(monthly_panels) == {1, 2, 3, 4, 5, 6, 21, 22, 23, 24, 31, 32, 56}
assert sum(p['type'] == 'stat' for p in monthly['panels']) == 6
assert sum(p['type'] == 'barchart' for p in monthly['panels']) == 3
assert sum(p['type'] == 'volkovlabs-echarts-panel' for p in monthly['panels']) == 1
assert sum(p['type'] == 'timeseries' for p in monthly['panels']) == 1
assert sum(p['type'] == 'table' for p in monthly['panels']) == 2
monthly_vars = {v['name']: v for v in monthly['templating']['list']}
assert all(v['hide'] == 3 for v in monthly_vars.values()), 'Use Grafana Controls menu'
assert all(v['skipUrlSync'] for n, v in monthly_vars.items() if n != 'shelly_device_id')
room = monthly_vars['shelly_device_id']
# The owner explicitly approved the existing default room selector.
# Keep the identifier in dashboard configuration only, not in test fixtures.
assert room['type'] == 'query'
assert room['current']['value'] not in ('', '$__all', '__unconfigured_room__')
assert room['current']['text'] == room['current']['value']
assert room['includeAll'] is False and room['multi'] is False
assert room['skipUrlSync'] is False
assert room['options'] == []
for name in ('gas_eur_m3', 'elec_t1_eur_kwh', 'elec_t2_eur_kwh', 'credit_t1_eur_kwh',
             'credit_t2_eur_kwh', 'feedin_fee_eur_kwh', 'gas_fixed_eur_day', 'elec_fixed_eur_day'):
    assert monthly_vars[name]['current']['value'] == energy_vars[name]['current']['value']
    assert monthly_vars[name]['query'] == energy_vars[name]['query']
assert monthly_vars['fixed_cost_detail']['current']['value'] == '0'

def monthly_source(panel_id, label):
    suffix = ', "bill_item", "' + label + '", "__name__", ".*")'
    rows = monthly_panels[panel_id]['targets'][0]['expr'].split('\n or \n')
    expr = next(row for row in rows if row.endswith(suffix))
    assert expr.startswith('label_replace(')
    return expr[len('label_replace('):-len(suffix)]

# Range queries use the exact same cumulative series as the working tables.
# A late-starting series must not require a measurement at the selected start.
kpi_sources = {1: (31, 'Gas (m3)'), 2: (31, 'Woningverbruik (kWh)'),
               3: (31, 'Netafname (kWh)'), 4: (31, 'PV-opwek (kWh)'),
               5: (31, 'Teruglevering (kWh)'), 6: (32, 'Totaal (EUR)')}
for panel_id, (table_id, label) in kpi_sources.items():
    panel = monthly_panels[panel_id]
    target = panel['targets'][0]
    assert target['range'] is True and target['instant'] is False
    assert target['format'] == 'time_series'
    assert target['interval'] == '1h'
    assert target['expr'] == monthly_source(table_id, label)
    assert 'offset $__range' not in target['expr']
    assert [tr['id'] for tr in panel['transformations']] == [
        'reduce', 'filterByValue', 'organize']
    assert panel['transformations'][0]['options'] == {
        'mode': 'seriesToRows', 'reducers': ['diff', 'count']}
    assert panel['transformations'][1]['options'] == {
        'type': 'include', 'match': 'all',
        'filters': [{'fieldName': 'Count',
                     'config': {'id': 'greaterOrEqual', 'options': {'value': 2}}}]}
    assert panel['transformations'][2]['options']['excludeByName'] == {
        'Field': True, 'Count': True}
    assert panel['options']['reduceOptions']['calcs'] == ['lastNotNull']

for chart_id in [21, 22, 23, 24, 31, 32]:
    panel = monthly_panels[chart_id]
    assert panel['targets'][0]['range'] and not panel['targets'][0]['instant']
    assert panel['targets'][0]['format'] == 'table'
    assert panel['targets'][0]['interval'] == '1h'
    assert 'label_replace(' in panel['targets'][0]['expr']
    expected_transforms = ['merge', 'formatTime', 'groupBy', 'groupingToMatrix', 'organize']
    if chart_id == 24:
        expected_transforms.append('calculateField')
    expected_transforms.append('sortBy')
    assert [t['id'] for t in panel['transformations']] == expected_transforms
    assert panel['transformations'][1]['options']['timezone'] == 'Europe/Amsterdam'
    grouped = panel['transformations'][2]['options']['fields']
    assert grouped['Value']['aggregations'] == ['diff']
    assert grouped['bill_item']['operation'] == 'groupby'
    assert panel['transformations'][3]['options']['valueField'] == 'Value (diff)'
    assert panel['transformations'][4]['options']['renameByName'] == {'Time\\bill_item': 'Maand'}
    assert panel['transformations'][3]['options']['rowField'] == 'Time'
    assert panel['transformations'][3]['options']['columnField'] == 'bill_item'
    assert 'count' not in str(panel['transformations']).lower()
electricity = monthly_panels[22]
assert electricity['type'] == 'barchart'
assert electricity['options']['stacking'] == 'none'
assert 'Totaal woningverbruik (kWh)' in electricity['targets'][0]['expr']
solar = monthly_panels[23]
assert solar['type'] == 'volkovlabs-echarts-panel'
assert solar['pluginVersion'] == '7.3.0'
assert solar['options']['editorMode'] == 'code'
assert solar['options']['map'] == 'none'
assert 'Totaal PV-opwek (kWh)' in solar['targets'][0]['expr']
assert "type: 'scatter'" in solar['options']['getOption']
assert "stack: 'solar'" in solar['options']['getOption']
assert "position: 'inside'" in solar['options']['getOption']
assert "position: 'top'" in solar['options']['getOption']
assert monthly_panels[24]['transformations'][5]['options']['alias'] == 'Totaal (EUR)'
for panel_id in (31, 32):
    assert monthly_panels[panel_id]['options']['footer']['show'] is True
    assert monthly_panels[panel_id]['options']['footer']['reducer'] == ['sum']
assert 'dsmr_gas_total_m3' in monthly_panels[31]['targets'][0]['expr']
assert 'dsmr_electricity_import_total_kwh_tariff_2' in monthly_panels[31]['targets'][0]['expr']
assert 'goodwe_total_generation_kwh' in monthly_panels[31]['targets'][0]['expr']
assert 'feedin_fee_eur_kwh' in monthly_panels[32]['targets'][0]['expr']
assert 'tax_reduction_eur_day' in monthly_panels[32]['targets'][0]['expr']
assert 'fixed_cost_detail' in monthly_panels[32]['targets'][0]['expr']
climate = monthly_panels[56]['targets']
assert len(climate) == 4 and all(t['range'] and not t['instant'] for t in climate)
assert '${shelly_device_id:regex}' in climate[0]['expr']
assert 'daikin_outdoor_temperature_celsius' in climate[1]['expr']
assert 'weather_temperature_celsius' in climate[2]['expr']
assert '[30m]' in climate[2]['expr']
assert monthly_panels[56]['fieldConfig']['defaults']['thresholds'] == {
    'mode': 'absolute', 'steps': [
        {'color': '#F2495C20', 'value': None},
        {'color': '#FADE2A16', 'value': 5}]}
assert monthly_panels[56]['fieldConfig']['defaults']['custom']['thresholdsStyle']['mode'] == 'area'
assert monthly_panels[56]['interval'] == '1h'
assert climate[3]['interval'] == '1h'
assert climate[3]['legendFormat'] == 'Gasverbruik'
assert 'dsmr_gas_total_m3' in climate[3]['expr']
assert '${__interval}' in climate[3]['expr'] and '${__interval_ms}' in climate[3]['expr']
climate_overrides = {
    o['matcher']['options']: {p['id']: p['value'] for p in o['properties']}
    for o in monthly_panels[56]['fieldConfig']['overrides']
}
for temperature in ('Woonkamer', 'Buiten · Daikin', 'Buiten · Open-Meteo'):
    assert climate_overrides[temperature]['custom.thresholdsStyle']['mode'] == 'area'
gas_style = climate_overrides['Gasverbruik']
assert gas_style['custom.axisPlacement'] == 'right'
assert gas_style['unit'].startswith('suffix:')
assert gas_style['custom.thresholdsStyle']['mode'] == 'off'
assert gas_style['custom.spanNulls'] is False
assert gas_style['custom.drawStyle'] == 'line'
assert '/d/home-energy-monthly' in paths['homelab-overview'].read_text()
assert 'grafana-dashboard-home-energy-monthly' in str(read_yaml(BASE / 'kustomization.yaml'))
assert all(not l['includeVars'] for l in monthly['links'])
monthly_nav = next(l for l in dashboards['homelab-overview']['links']
                   if l['url'] == '/d/home-energy-monthly')
assert not monthly_nav['keepTime'] and not monthly_nav['includeVars']

assert '/d/home-energy-insights' in paths['homelab-overview'].read_text()
assert 'grafana-dashboard-home-energy-insights' in read_yaml(BASE / 'kustomization.yaml').__str__()

ds_config = read_yaml(GRAFANA / 'datasources-configmap.yaml')
datasources = yaml.safe_load(ds_config['data']['datasources.yaml'])['datasources']
assert any(d['uid'] == 'prometheus' and d['url'] == 'http://prometheus:9090' for d in datasources)
provider = yaml.safe_load(read_yaml(GRAFANA / 'dashboards-provider-configmap.yaml')['data']['default.yaml'])['providers'][0]
assert provider['options'] == {'path': '/var/lib/grafana/dashboards', 'foldersFromFilesStructure': True}
assert not provider.get('folder') and not provider.get('folderUid')
assert provider['allowUiUpdates'] is False

rules = []
for uid, dashboard in dashboards.items():
    assert dashboard['editable'] is False
    ids = [p['id'] for p in panels(dashboard)]
    assert len(ids) == len(set(ids)), f'{uid}: duplicate panel IDs'
    for panel in panels(dashboard):
        pos = panel['gridPos']
        assert 0 <= pos['x'] and pos['x'] + pos['w'] <= 24 and pos['h'] > 0
        if panel['type'] in ['text', 'row']:
            continue
        assert panel['datasource'] == {'type': 'prometheus', 'uid': 'prometheus'}, uid
        refs = [t['refId'] for t in panel.get('targets', [])]
        assert len(refs) == len(set(refs)), f'{uid}/{panel["id"]}: duplicate target refs'
        for target in panel.get('targets', []):
            assert target['datasource'] == panel['datasource']
            if panel['type'] in ['stat', 'gauge', 'bargauge', 'piechart']:
                if uid == 'home-energy-monthly' and panel['id'] in kpi_sources:
                    assert target['range'] and target['instant'] is False
                else:
                    assert target['instant'] and target['range'] is False
            if target.get('expr'):
                expr = expand(target['expr'])
                for selector in re.findall(r'\{([^{}]+)\}', expr):
                    jobs = re.findall(r'\bjob="([^"]+)"', selector)
                    assert len(set(jobs)) <= 1, f'{uid}/{panel["id"]}: contradictory job matchers'
                rules.append({'record': f'dashboard_query_{len(rules)}', 'expr': expr})
    # Both top-level navigation and panel data links must resolve to managed UIDs.
    for match in re.finditer(r'/d/([\w-]+)', json.dumps(dashboard)):
        assert match[1] in dashboards, f'{uid}: broken link to {match[1]}'
    assert any(link.get('url') == '/d/homelab-overview' for link in dashboard['links']) or uid == 'homelab-overview'

# Verify what Kustomize actually deploys, not just source JSON and raw names.
rendered = subprocess.check_output(['kubectl', 'kustomize', str(BASE)], text=True)
objects = list(yaml.safe_load_all(rendered))
cms = {o['metadata']['name']: o for o in objects if o['kind'] == 'ConfigMap'}
deployment = next(o for o in objects if o['kind'] == 'Deployment' and o['metadata']['name'] == 'grafana')
spec = deployment['spec']['template']['spec']
env = {e['name']: e.get('value') for e in spec['containers'][0]['env']}
assert env['GF_PLUGINS_PREINSTALL'] == 'volkovlabs-echarts-panel@7.3.0'
assert not env.get('GF_PLUGINS_ALLOW_LOADING_UNSIGNED_PLUGINS'), 'Plugin signatures must stay enforced'
mounts = {m['name']: m for m in spec['containers'][0]['volumeMounts']}
mounted = {}
folders = set()
for volume in spec['volumes']:
    if volume['name'].startswith('dashboards-') and 'projected' in volume:
        mount = mounts[volume['name']]
        assert mount['readOnly'] and 'subPath' not in mount
        assert Path(mount['mountPath']).parent == Path(provider['options']['path'])
        folders.add(Path(mount['mountPath']).name)
        sources = volume['projected']['sources']
    elif volume['name'] == 'dashboard-homelab-overview':
        mount = mounts[volume['name']]
        assert mount['readOnly'] and mount['subPath'] == 'homelab-overview.json'
        assert mount['mountPath'] == provider['options']['path'] + '/homelab-overview.json'
        sources = [{'configMap': {**volume['configMap'], 'items': [{'key': 'homelab-overview.json', 'path': 'homelab-overview.json'}]}}]
    else:
        continue
    for source in sources:
        configmap = source['configMap']
        assert re.search(r'-[a-z0-9]{10}$', configmap['name']), 'Dashboard hashes must trigger rollouts'
        cm = cms[configmap['name']]
        for item in configmap['items']:
            assert '/' not in item['path'], 'Projection must have file symlinks, not folder symlinks'
            dashboard_json = cm['data'][item['key']]
            dashboard = json.loads(dashboard_json)
            uid = dashboard['uid']
            if uid == 'home-energy-consumption':
                assert cm['metadata'].get('annotations', {}).get(
                    'kustomize.toolkit.fluxcd.io/substitute') == 'disabled'
                assert '${__from:date:seconds}' in dashboard_json
                assert '${__to:date:seconds}' in dashboard_json
                assert '${bucket:text}' in dashboard_json
            if uid == 'home-energy-monthly':
                assert cm['metadata'].get('annotations', {}).get(
                    'kustomize.toolkit.fluxcd.io/substitute') == 'disabled', (
                    'Monthly dashboard contains Grafana dollar interpolation'
                )
                assert '${shelly_device_id:regex}' in dashboard_json
                assert '${gas_eur_m3}' in dashboard_json
            if uid == 'home-energy-insights':
                # Flux is configured with strict postBuild substitution. Its
                # controller must preserve *all* Grafana ${...} expressions.
                assert cm['metadata'].get('annotations', {}).get(
                    'kustomize.toolkit.fluxcd.io/substitute') == 'disabled', (
                    'Grafana energy ConfigMap would fail Flux envsubst'
                )
                assert '${__to:date:seconds}' in dashboard_json
                assert '${__from:date:seconds}' in dashboard_json
                assert '${elec_t1_eur_kwh}' in dashboard_json
                assert '${gas_eur_m3}' in dashboard_json
                assert '${DOMAIN}' not in dashboard_json
            assert uid not in mounted
            mounted[uid] = dashboard
            assert item['path'] == paths[uid].name
assert mounted == dashboards, 'Every dashboard must be rendered and mounted exactly once'
assert folders == {'Kubernetes', 'DNS', 'Home', 'Firewall Manager', 'Platform Services'}

prometheus = read_yaml(BASE / 'prometheus/prometheus.yml')
jobs = {j['job_name']: j for j in prometheus['scrape_configs']}
assert jobs['daikin-prometheus-exporter']['scrape_interval'] == '30s'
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
    details = f'{exc.stdout or ""}\n{exc.stderr or ""}'
    if 'field kubernetes_sd_configs not found in type config.ScrapeConfig' in details:
        print('Skipping promtool config syntax check: installed promtool lacks kubernetes_sd_configs support')
    else:
        raise


def query(uid, panel_id, target=0, values=None):
    panel = next(p for p in panels(dashboards[uid]) if p['id'] == panel_id)
    return expand(panel['targets'][target]['expr'], values)


def check(expr, value, labels='{}'):
    return {'expr': expr, 'eval_time': '5m', 'exp_samples': [{'labels': labels, 'value': value}]}


# Different exporter labels reproduce the previous empty-vector subtraction.
# A distractor pod/room proves filtering; POD/empty containers must not count.
input_series = [
    {'series': 'kube_node_status_condition{job="kube-state-metrics",node="worker01",condition="Ready",status="true"}', 'values': '1+0x10'},
    {'series': 'kube_node_status_condition{job="kube-state-metrics",node="worker02",condition="Ready",status="true"}', 'values': '0+0x10'},
    {'series': 'kube_node_status_condition{job="other",node="ignore",condition="Ready",status="true"}', 'values': '1+0x10'},
    {'series': 'kube_node_info{job="kube-state-metrics",node="worker01"}', 'values': '1+0x10'},
    {'series': 'kube_node_info{job="kube-state-metrics",node="worker02"}', 'values': '1+0x10'},
    {'series': 'kube_node_info{job="other",node="ignore"}', 'values': '1+0x10'},
    {'series': 'goodwe_power_watts{job="goodwe-prometheus-exporter",instance="goodwe:9100",inverter="roof"}', 'values': '1000+0x10'},
    {'series': 'dsmr_electricity_power_export_kw{job="dsmr-p1-prometheus-exporter",instance="meter:9100"}', 'values': '0.2+0x10'},
    {'series': 'daikin_last_scrape_success_timestamp{job="daikin-prometheus-exporter"}', 'values': '1700000000+0x10'},
    {'series': 'daikin_indoor_temperature_celsius{device_name="Kitchen",device_id="one"}', 'values': '22+0x10'},
    {'series': 'daikin_indoor_temperature_celsius{device_name="Bedroom",device_id="two"}', 'values': '18+0x10'},
    {'series': 'node_time_seconds{job="node-exporter",node="worker01"}', 'values': '1700000000+0x10'},
    {'series': 'node_cpu_seconds_total{job="node-exporter",instance="worker01:9100",cpu="0",mode="idle"}', 'values': '0+30x10'},
    {'series': 'node_cpu_seconds_total{job="other",instance="ignore:9100",cpu="0",mode="idle"}', 'values': '0+0x10'},
    {'series': 'container_cpu_usage_seconds_total{job="kubernetes-cadvisor",namespace="app",pod="web",container="api"}', 'values': '0+15x10'},
    {'series': 'container_cpu_usage_seconds_total{job="kubernetes-cadvisor",namespace="app",pod="web",container="POD"}', 'values': '0+60x10'},
    {'series': 'container_cpu_usage_seconds_total{job="kubernetes-cadvisor",namespace="other",pod="other",container="api"}', 'values': '0+60x10'},
    {'series': 'container_memory_working_set_bytes{job="kubernetes-cadvisor",namespace="app",pod="web",container="api"}', 'values': '100+0x10'},
    {'series': 'container_memory_working_set_bytes{job="kubernetes-cadvisor",namespace="app",pod="web",container="POD"}', 'values': '900+0x10'},
    {'series': 'container_memory_working_set_bytes{job="kubernetes-cadvisor",namespace="other",pod="other",container="api"}', 'values': '900+0x10'},
]
checks = [
    check(query('k8s-platform-overview', 1), 1),
    check(query('k8s-platform-overview', 2), 2),
    check(query('dsmr-energy', 24, 2), 800),
    check(query('dsmr-energy', 29), 80),
    check(query('home-climate', 10), 1700000000000, '{job="daikin-prometheus-exporter"}'),
    check(query('home-climate', 1, values={'device': 'Kitchen'}), 22),
    check(query('k8s-time-sync', 3), 1700000000000, '{job="node-exporter",node="worker01"}'),
    check(query('k8s-platform-overview', 5), 0.5),
    check(query('k8s-workloads', 5, values={'namespace': 'app', 'pod': 'web'}), 0.25, '{namespace="app",pod="web"}'),
    check(query('k8s-workloads', 6, values={'namespace': 'app', 'pod': 'web'}), 100, '{namespace="app",pod="web"}'),
]
test_cases = [{'name': 'dashboard conversions, selection and cross-exporter arithmetic', 'interval': '1m', 'input_series': input_series, 'promql_expr_test': checks}]
test_cases.append({'name': 'zero solar power has no self-consumption ratio', 'interval': '1m', 'input_series': [
    {'series': 'goodwe_power_watts{inverter="roof"}', 'values': '0+0x10'},
    {'series': 'dsmr_electricity_power_export_kw', 'values': '0+0x10'}],
    'promql_expr_test': [{'expr': query('dsmr-energy', 29), 'eval_time': '5m', 'exp_samples': []}]})
test_cases.append({'name': 'missing telemetry stays missing', 'interval': '1m', 'input_series': [],
    'promql_expr_test': [{'expr': query('home-climate', 10), 'eval_time': '5m', 'exp_samples': []},
                         {'expr': query('k8s-workloads', 5), 'eval_time': '5m', 'exp_samples': []}]})
# GoodWe keeps the lifetime register on failed inverter polls. The calendar
# fallback must expire, require a healthy HTTP scrape, and evaluate freshness
# at the requested historical boundary, not the current query evaluation time.
def pv_cache_check(target, evaluation, expected, values=None):
    return {'expr': query('home-energy-consumption', 10, target=target, values=values),
            'eval_time': evaluation,
            'exp_samples': [] if expected is None else [
                {'labels': '{energy_register="solar_cached"}', 'value': expected}]}


def pv_cache_fixture(http_up=1, success=60):
    return [
        {'series': 'goodwe_total_generation_kwh{job="goodwe-prometheus-exporter",inverter="fixture"}', 'values': '500+0x1500'},
        {'series': 'goodwe_up{job="goodwe-prometheus-exporter",inverter="fixture"}', 'values': '0+0x1500'},
        {'series': 'up{job="goodwe-prometheus-exporter"}', 'values': f'{http_up}+0x1500'},
        {'series': 'goodwe_last_scrape_success_timestamp{job="goodwe-prometheus-exporter",inverter="fixture"}', 'values': f'{success}+0x1500'},
    ]


test_cases.extend([
    {'name': 'calendar PV fallback is bounded and uses historical evaluation time',
     'interval': '1m', 'input_series': pv_cache_fixture(),
     'promql_expr_test': [
         pv_cache_check(0, '5m', 500),
         pv_cache_check(0, '25h', None),
         pv_cache_check(1, '25h', 500, {'__from': '300'}),
         pv_cache_check(2, '25h', 500, {'__to': '300'})]},
    {'name': 'calendar PV fallback requires exporter scrape and prior successful poll',
     'interval': '1m', 'input_series': pv_cache_fixture(http_up=0),
     'promql_expr_test': [pv_cache_check(0, '5m', None)]},
    {'name': 'calendar PV fallback rejects uninitialized last success',
     'interval': '1m', 'input_series': pv_cache_fixture(success=0),
     'promql_expr_test': [pv_cache_check(0, '5m', None)]},
])

# Synthetic meter registers: monthly chart arithmetic must represent total
# household consumption, not net import, and export is a positive separate bar.
monthly_meter_fixture = [
    {'series': 'dsmr_electricity_import_total_kwh_tariff_1{job="dsmr-p1-prometheus-exporter"}', 'values': '100+2x5'},
    {'series': 'dsmr_electricity_import_total_kwh_tariff_2{job="dsmr-p1-prometheus-exporter"}', 'values': '50+1x5'},
    {'series': 'dsmr_electricity_export_total_kwh_tariff_1{job="dsmr-p1-prometheus-exporter"}', 'values': '20+1x5'},
    {'series': 'dsmr_electricity_export_total_kwh_tariff_2{job="dsmr-p1-prometheus-exporter"}', 'values': '10+0x5'},
    {'series': 'goodwe_total_generation_kwh{job="goodwe-prometheus-exporter"}', 'values': '80+3x5'},
]
def monthly_samples(values):
    names = ['Netafname (kWh)', 'Eigen zonnestroom (kWh)', 'Teruglevering (kWh)',
             'Totaal woningverbruik (kWh)']
    return [{'labels': '{bill_item="' + n + '"}', 'value': v}
            for n, v in zip(names, values) if v is not None]

test_cases.extend([
    {'name': 'house demand equals grid import plus local PV; export is separate',
     'interval': '1m', 'input_series': monthly_meter_fixture,
     'promql_expr_test': [
         {'expr': query('home-energy-monthly', 22), 'eval_time': '0m',
          'exp_samples': monthly_samples((150, 50, 30, 200))},
         {'expr': query('home-energy-monthly', 22), 'eval_time': '5m',
          'exp_samples': monthly_samples((165, 60, 35, 225))}]},
    {'name': 'missing PV does not turn household consumption into grid import',
     'interval': '1m', 'input_series': monthly_meter_fixture[:-1],
     'promql_expr_test': [
         {'expr': query('home-energy-monthly', 22), 'eval_time': '5m',
          'exp_samples': monthly_samples((165, None, 35, None))}]},
    {'name': 'room graph selects one explicitly configured synthetic sensor',
     'interval': '1m', 'input_series': [
         {'series': 'shelly_temperature_celsius{job="shelly-prometheus-exporter",device_id="fixture-room"}', 'values': '20+0x5'},
         {'series': 'shelly_temperature_celsius{job="shelly-prometheus-exporter",device_id="fixture-other"}', 'values': '25+0x5'}],
     'promql_expr_test': [
         check(query('home-energy-monthly', 56, values={'shelly_device_id': 'fixture-room'}), 20),
         {'expr': query('home-energy-monthly', 56, values={'shelly_device_id': '__unconfigured_room__'}),
          'eval_time': '5m', 'exp_samples': []}]},
])

# Meter deltas expressed as an hourly rate at both short and long query steps.
# This is a consumption proxy, not a burner-state metric.
hourly_fixture = [
    {'series': 'dsmr_gas_total_m3{job="dsmr-p1-prometheus-exporter"}',
     'values': '_ 100 102 104 106 108'},
]
def gas_rate_query(step, millis):
    return query('home-energy-monthly', 56, target=3,
                 values={'__interval': step, '__interval_ms': str(millis)})

test_cases.extend([
    {'name': 'gas overlay normalizes hourly and three-hour intervals',
     'interval': '1h', 'input_series': hourly_fixture,
     'promql_expr_test': [
         {'expr': gas_rate_query('1h', 3600000), 'eval_time': '1h',
          'exp_samples': []},
         {'expr': gas_rate_query('1h', 3600000), 'eval_time': '2h',
          'exp_samples': [{'labels': '{}', 'value': 2}]},
         {'expr': gas_rate_query('3h', 10800000), 'eval_time': '4h',
          'exp_samples': [{'labels': '{}', 'value': 2}]}]},
    {'name': 'gas overlay does not turn a meter reset into negative use',
     'interval': '1h', 'input_series': [
         {'series': 'dsmr_gas_total_m3{job="dsmr-p1-prometheus-exporter"}',
          'values': '100 102 1 3'}],
     'promql_expr_test': [
         {'expr': gas_rate_query('1h', 3600000), 'eval_time': '2h',
          'exp_samples': []}]},
    {'name': 'solar total equals direct and exported registers on shared coverage',
     'interval': '1m', 'input_series': monthly_meter_fixture,
     'promql_expr_test': [
         {'expr': query('home-energy-monthly', 23), 'eval_time': '5m',
          'exp_samples': [
              {'labels': '{bill_item="Direct gebruikt (kWh)"}', 'value': 60},
              {'labels': '{bill_item="Teruggeleverd (kWh)"}', 'value': 35},
              {'labels': '{bill_item="Totaal PV-opwek (kWh)"}', 'value': 95}]}]},
    {'name': 'solar chart requires production as well as export for split',
     'interval': '1m', 'input_series': monthly_meter_fixture[:-1],
     'promql_expr_test': [
         {'expr': query('home-energy-monthly', 23), 'eval_time': '5m',
          'exp_samples': []}]},
    {'name': 'solar chart does not invent an export component',
     'interval': '1m', 'input_series': monthly_meter_fixture[:3] + monthly_meter_fixture[4:],
     'promql_expr_test': [
         {'expr': query('home-energy-monthly', 23), 'eval_time': '5m',
          'exp_samples': []}]},
])

# Missing start-of-range measurements are normal during installation or
# retention changes. Prometheus emits no sample before telemetry exists, then
# the real cumulative values. The KPI's Grafana diff/count pipeline can use
# these observations, without a boundary offset or a fabricated zero.
late_meter_fixture = [
    {'series': 'dsmr_gas_total_m3{job="dsmr-p1-prometheus-exporter"}', 'values': '_ _ 50 54 58'},
    {'series': 'dsmr_electricity_import_total_kwh_tariff_1{job="dsmr-p1-prometheus-exporter"}', 'values': '_ _ 100 110 120'},
    {'series': 'dsmr_electricity_import_total_kwh_tariff_2{job="dsmr-p1-prometheus-exporter"}', 'values': '_ _ 50 55 60'},
    {'series': 'dsmr_electricity_export_total_kwh_tariff_1{job="dsmr-p1-prometheus-exporter"}', 'values': '_ _ 20 22 24'},
    {'series': 'dsmr_electricity_export_total_kwh_tariff_2{job="dsmr-p1-prometheus-exporter"}', 'values': '_ _ 10 11 12'},
    {'series': 'goodwe_total_generation_kwh{job="goodwe-prometheus-exporter"}', 'values': '_ _ 80 88 96'},
    {'series': 'dsmr_up{job="dsmr-p1-prometheus-exporter"}', 'values': '_ _ 1 1 1'},
]
synthetic_rates = {'gas_eur_m3': '2', 'elec_t1_eur_kwh': '0.25',
                   'elec_t2_eur_kwh': '0.25', 'credit_t1_eur_kwh': '0.125',
                   'credit_t2_eur_kwh': '0.125', 'feedin_fee_eur_kwh': '0',
                   'gas_fixed_eur_day': '0', 'elec_fixed_eur_day': '0',
                   'fixed_cost_detail': '0'}
# Synthetic beginning/end samples (not private household readings).
kpi_first = (50, 200, 150, 80, 30, 133.75)
kpi_last = (58, 240, 180, 96, 36, 156.5)
late_checks = []
for panel_id, first, last in zip(range(1, 7), kpi_first, kpi_last):
    expr = query('home-energy-monthly', panel_id, values=synthetic_rates)
    late_checks.extend([
        {'expr': expr, 'eval_time': '0h', 'exp_samples': []},
        {'expr': expr, 'eval_time': '2h', 'exp_samples': [{'labels': '{}', 'value': first}]},
        {'expr': expr, 'eval_time': '4h', 'exp_samples': [{'labels': '{}', 'value': last}]},
    ])
assert tuple(b - a for a, b in zip(kpi_first, kpi_last)) == (8, 40, 30, 16, 6, 22.75)
test_cases.append({'name': 'monthly KPI registers start late but retain observed values',
                   'interval': '1h', 'input_series': late_meter_fixture,
                   'promql_expr_test': late_checks})

# Validate charging recommendations against synthetic complete/partial forecasts
# and independent freshness conditions. A 15-minute Prometheus scrape interval
# uses the same 30-minute last_over_time windows as the dashboard.
def solar_forecast_fixture(first_wm2, second_wm2, *, stale=False, missing_hour=None):
    length = 80 if stale else 10
    series = [
        {'series': 'weather_up{job="weather-prometheus-exporter"}', 'values': f'1+0x{length}'},
        {'series': 'up{job="weather-prometheus-exporter"}', 'values': f'1+0x{length}'},
        {'series': 'weather_last_success_timestamp_seconds{job="weather-prometheus-exporter"}',
         'values': f'{0 if stale else 250}+0x{length}'},
    ]
    for hour in range(48):
        if hour == missing_hour:
            continue
        watts = first_wm2 if hour < 24 else second_wm2
        series.append({
            'series': f'weather_forecast_solar_radiation_watts_per_square_meter{{job="weather-prometheus-exporter",horizon_hours="{hour}"}}',
            'values': f'{watts}+0x{length}',
        })
    return series


def ev_checks(expected, evaluation='5m', solar_goal=None):
    checks = []
    for panel_id, value in zip((23, 24, 25), expected):
        checks.append({
            'expr': query('home-weather', panel_id,
                          values={'solar_goal_kwh_m2': str(solar_goal)} if solar_goal is not None else None),
            'eval_time': evaluation,
            'exp_samples': [] if value is None else [{'labels': '{}', 'value': value}],
        })
    return checks


test_cases.extend([
    {
        'name': 'EV weather outlook prefers strong first 24h and shows weaker second 24h',
        'interval': '1m',
        'input_series': solar_forecast_fixture(50, 25),
        'promql_expr_test': ev_checks((100, 60, 1)),
    },
    {
        'name': 'EV weather outlook prefers strong second 24h',
        'interval': '1m',
        'input_series': solar_forecast_fixture(25, 50),
        'promql_expr_test': ev_checks((60, 100, 2)),
    },
    {
        'name': 'EV weather outlook declines both weak windows without inventing sunshine',
        'interval': '1m',
        'input_series': solar_forecast_fixture(20, 30),
        'promql_expr_test': ev_checks((48, 72, 0)),
    },
    {
        'name': 'EV weather outlook hides stale API data instead of suggesting charging',
        'interval': '1m',
        'input_series': solar_forecast_fixture(50, 50, stale=True),
        'promql_expr_test': ev_checks((None, None, None), '60m'),
    },
    {
        'name': 'EV outlook requires all 24 forecast hours per window',
        'interval': '1m',
        'input_series': solar_forecast_fixture(50, 50, missing_hour=20),
        'promql_expr_test': ev_checks((None, 100, None)),
    },
])

# A prior 30-minute sample of a horizon must NOT make the latest, incomplete
# scrape look like a complete forecast. The first scrape contains 48 series;
# at 15m the next snapshot intentionally lacks horizon 20, so raw range-vector
# last_over_time still has its old value, but latest-scrape count is 23.
def forecast_with_missing_horizon_on_latest_scrape():
    data = [
        {'series': 'weather_up{job="weather-prometheus-exporter"}',
         'values': '1 _ _ 1 _'},
        {'series': 'up{job="weather-prometheus-exporter"}',
         'values': '1 _ _ 1 _'},
        {'series': 'weather_last_success_timestamp_seconds{job="weather-prometheus-exporter"}',
         'values': '0 _ _ 900 _'},
    ]
    for hour in range(48):
        values = '50 _ _ _ _' if hour == 20 else '50 _ _ 50 _'
        data.append({
            'series': f'weather_forecast_solar_radiation_watts_per_square_meter{{job="weather-prometheus-exporter",horizon_hours="{hour}"}}',
            'values': values,
        })
    return data


test_cases.append({
    'name': 'EV outlook does not combine 30m-old horizon with a newer incomplete scrape',
    'interval': '5m',
    'input_series': forecast_with_missing_horizon_on_latest_scrape(),
    'promql_expr_test': ev_checks((None, 100, None), '16m'),
})


# Codex regression: an entire 24h solar forecast window disappears from the
# latest effective scrape. count(...) by itself yields no sample, so a 30m
# last_over_time without "or vector(0)" incorrectly returns the OLD count=24.
def forecast_with_entire_window_missing_on_latest_scrape(window):
    data = [
        {'series': 'weather_up{job="weather-prometheus-exporter"}',
         'values': '1 _ _ 1 _'},
        {'series': 'up{job="weather-prometheus-exporter"}',
         'values': '1 _ _ 1 _'},
        {'series': 'weather_last_success_timestamp_seconds{job="weather-prometheus-exporter"}',
         'values': '0 _ _ 900 _'},
    ]
    for hour in range(48):
        omitted = window == "both" or (window == "first" and hour < 24) or (
            window == "second" and hour >= 24)
        values = '50 _ _ _ _' if omitted else '50 _ _ 50 _'
        data.append({
            'series': f'weather_forecast_solar_radiation_watts_per_square_meter{{job="weather-prometheus-exporter",horizon_hours="{hour}"}}',
            'values': values,
        })
    return data


test_cases.extend([
    {
        'name': 'EV rejects entirely missing latest first 24h window',
        'interval': '5m',
        'input_series': forecast_with_entire_window_missing_on_latest_scrape("first"),
        'promql_expr_test': ev_checks((None, 100, None), '16m'),
    },
    {
        'name': 'EV rejects entirely missing latest second 24h window',
        'interval': '5m',
        'input_series': forecast_with_entire_window_missing_on_latest_scrape("second"),
        'promql_expr_test': ev_checks((100, None, None), '16m'),
    },
    {
        'name': 'EV rejects entirely missing latest 48h forecast',
        'interval': '5m',
        'input_series': forecast_with_entire_window_missing_on_latest_scrape("both"),
        'promql_expr_test': ev_checks((None, None, None), '16m'),
    },
])

# The exporter is scraped every 15 minutes. A *healthy* scrape at minute
# zero remains valid at minute 11, even though Prometheus' instant lookback is
# only five minutes. Count snapshots must be recorded only while up{} exists.
# An unconditional count(...) or vector(0) would invent a zero every minute and
# blank the gauges between normal scrapes.
test_cases.extend([
    {
        'name': 'EV outlook remains usable through normal 15m scrape gaps',
        'interval': '5m',
        'input_series': forecast_with_entire_window_missing_on_latest_scrape("none"),
        'promql_expr_test': ev_checks((100, 100, 1), '11m'),
    },
    {
        'name': 'EV solar-goal floor is consistent below 0.1 in gauge and advisor',
        'interval': '1m',
        'input_series': solar_forecast_fixture(2.5, 2.5),
        'promql_expr_test': ev_checks((60, 60, 0), '5m', solar_goal='0.05'),
    },
])

with tempfile.TemporaryDirectory() as temp:
    path = Path(temp)
    (path / 'queries.yaml').write_text(yaml.safe_dump({'groups': [{'name': 'dashboard-queries', 'rules': rules}]}))
    subprocess.run(['promtool', 'check', 'rules', str(path / 'queries.yaml')], check=True)
    (path / 'tests.yaml').write_text(yaml.safe_dump({'evaluation_interval': '1m', 'tests': test_cases}))
    subprocess.run(['promtool', 'test', 'rules', str(path / 'tests.yaml')], check=True)
print(f'PASS: {len(dashboards)} dashboards, {len(rules)} PromQL queries, five folders, provisioning and metric regression tests')
