#!/usr/bin/env python3
"""Offline policy tests and PromQL syntax check in the alerting CI job."""
import copy
import importlib.util
import json
import pathlib
import tempfile
import subprocess
import shutil
import yaml
from unittest.mock import patch

root = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("retention", root / "automation/ansible/scripts/longhorn-prometheus-retention.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
now = m.timestamp("2026-01-03T00:00:00Z")
v = {"metadata":{"name":"example"}, "spec":{"size":str(60*m.GIB),"numberOfReplicas":2,"backupTargetName":"default"}, "status":{"robustness":"healthy","state":"attached"}}
target = {"status":{"available":True}}
snapshots = [{"metadata":{"name":n},"spec":{"volume":"example"},"status":{"creationTime":t,"readyToUse":True,"markRemoved":False}} for n,t in [("backup-d-old","2026-01-01T00:00:00Z"),("manual-protect","2026-01-02T00:00:00Z"),("backup-d-new","2026-01-02T12:00:00Z"),("backup-d-latest","2026-01-02T18:00:00Z")]]
backups = [{"metadata":{"labels":{"backup-volume":"example","backup-target":"default"}},"status":{"volumeName":"example","state":"Completed","progress":100,"snapshotName":s["metadata"]["name"],"backupCreatedAt":s["status"]["creationTime"]}} for s in snapshots if s["metadata"]["name"].startswith("backup-")]
replicas = [{"spec":{"volumeName":"example","nodeID":n,"diskID":n},"status":{"currentState":"running"}} for n in ("a","b")]
nodes = [{"metadata":{"name":n},"status":{"diskStatus":{"disk":{"diskUUID":n,"storageAvailable":100*m.GIB,"conditions":[{"type":"Ready","status":"True"},{"type":"Schedulable","status":"True"}]}}}} for n in ("a","b")]
engines = [{"spec":{"volumeName":"example"},"status":{"currentState":"running","replicaModeMap":{"a":"RW","b":"RW"}}}]
home = [v,target,backups,replicas,nodes,snapshots,engines,now]
assert m.plan(*home) == "backup-d-old"
def blocked(index, change):
    data = copy.deepcopy(home)
    change(data[index])
    try:
        m.plan(*data)
    except ValueError:
        return
    raise AssertionError("unsafe case not blocked")
blocked(0,lambda x:x["status"].update(robustness="degraded"))
blocked(1,lambda x:x["status"].update(available=False))
blocked(2,lambda x:[b["status"].update(backupCreatedAt="2025-01-01T00:00:00Z") for b in x])
blocked(2,lambda x:x[0]["status"].update(state="InProgress"))
# Active CRs can have no status.volumeName (or even no status) yet.
def append_backup(items, owner=None, state=None, reported=None):
    labels = {"backup-target":"default"}
    if owner is not None:
        labels["backup-volume"] = owner
    status = {}
    if state is not None:
        status["state"] = state
    if reported is not None:
        status["volumeName"] = reported
    items.append({"metadata":{"labels":labels},"status":status})
blocked(2,lambda x:append_backup(x,"example","InProgress"))
blocked(2,lambda x:append_backup(x,"example"))
blocked(2,lambda x:append_backup(x))
blocked(2,lambda x:append_backup(x,"other","InProgress","example"))
blocked(2,lambda x:x[0]["metadata"].update(deletionTimestamp="2026-01-03T00:00:00Z"))
blocked(2,lambda x:[b["metadata"]["labels"].update({"backup-target":"other"}) for b in x])
data=copy.deepcopy(home); append_backup(data[2],"other","InProgress"); assert m.plan(*data) == "backup-d-old"
data=copy.deepcopy(home); append_backup(data[2],"example","Error"); assert m.plan(*data) == "backup-d-old"
blocked(4,lambda x:x[0]["status"]["diskStatus"]["disk"].update(storageAvailable=1))
blocked(5,lambda x:x[0]["status"].update(markRemoved=True))
blocked(6,lambda x:x[0]["status"].update(replicaModeMap={"a":"RW","b":"WO"}))
data=copy.deepcopy(home); data[2].pop(0); assert m.plan(*data) is None
# A backup starting between audit and apply must stop the deletion.
with patch.object(m, "kubectl", return_value=json.dumps({"spec":{"volumeName":"example"},"status":{"phase":"Bound"}})) as cli, \
        patch.object(m, "current_candidate", side_effect=["backup-d-old", ValueError("backup still active")]), \
        patch.dict(m.os.environ, {"STORAGE_LIFECYCLE_APPLY":"true"}):
    try:
        m.main()
    except ValueError:
        pass
    else:
        raise AssertionError("apply did not repeat backup guard")
    assert cli.call_count == 1  # PVC lookup only, no deletion.
jobs=list(yaml.safe_load_all((root/"platform/storage/longhorn/recurring-jobs/recurring-jobs.yaml").read_text()))
by_name={j["metadata"]["name"]:j["spec"] for j in jobs}
assert [by_name[n]["retain"] for n in ("backup-daily","backup-weekly","backup-monthly")]==[7,4,6]
assert by_name["prometheus-snapshot-cleanup"]["groups"]==["prometheus-maintenance"]
assert by_name["prometheus-filesystem-trim"]["groups"]==["prometheus-maintenance"]
assert by_name["system-configuration-monthly"]["parameters"]=={"volume-backup-policy":"disabled"}
assert by_name["system-configuration-monthly"]["retain"]==2
cfg=yaml.safe_load((root/"platform/observability/grafana/alerting-rules-longhorn-lifecycle-configmap.yaml").read_text())
rules=json.loads(cfg["data"]["rules-longhorn-lifecycle.yaml"])["groups"][0]["rules"]
assert len(rules)==3 and len({r["uid"] for r in rules})==3
prom_rules=[{"alert":r["title"],"expr":f"({r['data'][0]['model']['expr']}) > {r['data'][2]['model']['conditions'][0]['evaluator']['params'][0]}","for":r["for"]} for r in rules]
if shutil.which("promtool"):
    with tempfile.TemporaryDirectory() as tmp:
        path=pathlib.Path(tmp)/"rules.yml"
        path.write_text(yaml.safe_dump({"groups":[{"name":"lifecycle","rules":prom_rules}]}))
        subprocess.run(["promtool","check","rules",str(path)],check=True)
else:
    print("promtool unavailable: syntax check deferred to CI")
print("PASS: fail-closed storage retention, backup retention and alert definitions")
