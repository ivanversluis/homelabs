#!/usr/bin/env python3
"""Render every provisioned Grafana rule through the Discord notification template.

Requires PyYAML and Go. Uses text/template and synthetic Grafana-shaped data;
does not call a live Grafana or Discord instance.
"""
import copy
import json
from pathlib import Path
import subprocess

import yaml

ROOT = Path(__file__).resolve().parents[1]
GRAFANA = ROOT / 'platform/observability/grafana'
BASE_URL = 'https://grafana.example.invalid'
config = yaml.safe_load(
    yaml.safe_load((GRAFANA / 'alerting-contact-points-configmap.yaml').read_text())
    ['data']['contact-points.yaml']
)
receiver = config['contactPoints'][0]['receivers'][0]
assert receiver['type'] == 'discord' and receiver['disableResolveMessage'] is False
assert receiver['settings']['url'] == '$GRAFANA_DISCORD_WEBHOOK_URL'
group = config['templates'][0]
assert group['orgId'] == config['contactPoints'][0]['orgId']
rules = [
    rule
    for path in sorted(GRAFANA.glob('alerting-rules-*-configmap.yaml'))
    for content in yaml.safe_load(path.read_text())['data'].values()
    for rule_group in yaml.safe_load(content)['groups']
    for rule in rule_group['rules']
]
assert rules, 'No provisioned rules found'
assert len({r['uid'] for r in rules}) == len(rules)
# Synthetic values only; every existing label-based annotation is exercised.
labels = dict(instance='node-example:9100', node='node-example',
              manager_node='node-example', disk='disk-example',
              volume='volume-example', namespace='namespace-example',
              persistentvolumeclaim='claim-example', pvc='claim-example',
              pvc_namespace='namespace-example', condition_reason='ExampleReason',
              condition='schedulable', pod='pod-example',
              container='container-example', name='probe-example')
cases = []
checks = []


def alert(rule, status, value, target_labels=None):
    annotations = copy.deepcopy(rule['annotations'])
    result = dict(Status=status, Labels=dict(rule['labels'], alertname=rule['title'],
                   **(labels if target_labels is None else target_labels)),
                  Annotations=annotations, Values={'B': {'Value': value}},
                  GeneratorURL=f'{BASE_URL}/alerting/grafana/{rule["uid"]}/view?orgId=1')
    if '__dashboardUid__' in annotations:
        result['DashboardURL'] = (f'{BASE_URL}/d/{annotations["__dashboardUid__"]}'
                                  '?from=1000&to=2000&orgId=1')
        result['PanelURL'] = result['DashboardURL'] + f'&viewPanel={annotations["__panelId__"]}'
    return result


def add(items, check):
    names = {a['Labels'].get('alertname', '') for a in items}
    common = {'alertname': names.pop()} if len(names) == 1 else {}
    cases.append(dict(Alerts=items, CommonLabels=common, ExternalURL=BASE_URL + '/'))
    checks.append(check)


for rule in rules:
    annotations = rule['annotations']
    assert annotations.get('notification_detail'), rule['uid']
    for status in ('firing', 'resolved'):
        item = alert(rule, status, 88.8)
        add([item], ('rule', rule, status, item))

pvc = next(r for r in rules if r['uid'] == 'pvc_full_warning')
firing = alert(pvc, 'firing', 88.8, dict(namespace='example', persistentvolumeclaim='claim-a'))
resolved = alert(pvc, 'resolved', 63.2, dict(namespace='example', persistentvolumeclaim='claim-b'))
resolved['DashboardURL'] = resolved['DashboardURL'].replace('from=1000', 'from=3000')
resolved['PanelURL'] = resolved['PanelURL'].replace('from=1000', 'from=3000')
add([resolved, firing], ('mixed',))
add([copy.deepcopy(firing) for _ in range(50)] + [copy.deepcopy(resolved) for _ in range(50)], ('overflow',))
add([dict(Status='firing', Labels={'alertname': 'DatasourceNoData', 'rulename': 'example'},
          Annotations={'summary': 'Datasource returned no data'}, Values={})], ('fallback',))
add([dict(Status='firing', Labels={'alertname': 'Example', 'severity': 'info',
                                  'persistentvolumeclaim': 'claim-without-namespace'},
          Annotations={'description': 'Example description'}, Values={})], ('info',))
missing_value = copy.deepcopy(resolved)
missing_value['Values'] = {}
missing_value['Annotations']['grafana_state_reason'] = 'MissingSeries'
add([missing_value], ('missing',))
oversized = copy.deepcopy(firing)
oversized['Labels']['persistentvolumeclaim'] = 'x' * 3000
add([oversized, firing], ('oversized',))
add([dict(Status='firing', Labels={'severity': 'critical'}, Annotations={}, Values={})],
    ('unnamed',))
other = copy.deepcopy(firing)
other['Labels']['alertname'] = 'OtherRule'
add([firing, other], ('different-rules',))
unicode_item = copy.deepcopy(firing)
unicode_item['Labels']['persistentvolumeclaim'] = 'é' * 1000
add([unicode_item], ('unicode-overflow',))
add([], ('empty',))

payload = dict(Template=group['template'], Title=receiver['settings']['title'],
               Message=receiver['settings']['message'], Cases=cases)
outputs = json.loads(subprocess.check_output(
    ['go', 'run', str(ROOT / 'scripts/test-grafana-discord-template.go')],
    input=json.dumps(payload), text=True, cwd=ROOT,
))
assert len(outputs) == len(checks)
for output, check in zip(outputs, checks):
    title, msg = output['title'], output['message']
    assert len(msg.encode()) <= 2000, (check[0], len(msg.encode()))
    assert len(title.encode('utf-16-le')) // 2 <= 256
    assert '%!' not in msg and '<no value>' not in msg, msg
    assert '{{' not in msg, msg
    kind = check[0]
    if kind == 'rule':
        _, rule, status, item = check
        assert title == 'Homelab · Alerting'
        assert rule['title'] in msg
        assert f'{status.upper()} (1)' in msg, (rule['uid'], msg)
        assert f'[Alert rule]({item["GeneratorURL"]})' in msg
        for field, link in [('DashboardURL', 'Dashboard'), ('PanelURL', 'Panel')]:
            if item.get(field):
                assert f'[{link}]({item[field]})' in msg
            else:
                assert f'[{link}](' not in msg
        if status == 'firing':
            assert rule['annotations']['notification_detail'] in msg
            assert rule['labels']['severity'].upper() in msg
            if 'notification_threshold' in rule['annotations']:
                assert rule['annotations']['notification_threshold'] in msg
        else:
            assert 'Alert resolved.' in msg
            assert rule['annotations']['notification_detail'] not in msg
            assert 'Trigger:' not in msg and 'Reason: ExampleReason' not in msg
        if 'notification_value' in rule['annotations']:
            assert 'Reported:' in msg
    elif kind == 'mixed':
        assert msg.index('FIRING (1)') < msg.index('RESOLVED (1)')
        assert '88.8%' in msg and '63.2%' in msg
        assert 'example/claim-a' in msg and 'example/claim-b' in msg
        assert firing['PanelURL'] in msg and resolved['PanelURL'] in msg
        assert 'Additional instances omitted' not in msg
    elif kind == 'overflow':
        assert 'FIRING (50)' in msg and 'RESOLVED (50)' in msg
        assert f'[View all alerts]({BASE_URL}/alerting/list)' in msg
        assert 'Additional instances omitted' in msg
        assert msg.count('](') == msg.count(')') - 2  # two section counts
    elif kind == 'fallback':
        assert 'UNKNOWN' in msg and 'Datasource returned no data' in msg
        assert 'Rule: example' in msg and '[Dashboard]' not in msg
    elif kind == 'info':
        assert 'INFO' in msg and 'claim-without-namespace' in msg
    elif kind == 'missing':
        assert 'MissingSeries' in msg and 'Reported:' not in msg
    elif kind == 'oversized':
        assert 'Additional instances omitted' in msg and 'claim-a' in msg
    elif kind == 'unnamed':
        assert 'Unnamed alert' in msg and 'CRITICAL' in msg
    elif kind == 'different-rules':
        assert 'PVCFilesystemUsageHigh' in msg and 'OtherRule' in msg
    elif kind == 'unicode-overflow':
        assert 'Additional instances omitted' in msg
    elif kind == 'empty':
        assert 'No alert instances' in msg

print(f'Grafana Discord templates: PASS ({len(rules)} rules, {len(outputs)} rendered cases)')
