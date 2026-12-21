"""Exercise the actual Ansible transport locally, using read-only test fixtures."""
import json
import os
from pathlib import Path
import subprocess
import stat
import tempfile

ROOT = Path(__file__).resolve().parents[3]
ANSIBLE = ROOT / "automation" / "ansible"
FIXTURE_PASSWORD = "fixture-only-$HOME-'quoted'-password"
HOSTS = """all:
  children:
    k8s_homelab:
      hosts:
        k8s-master01:
          ansible_host: 172.16.20.200
          ansible_connection: local
          ansible_become: false
        k8s-worker01:
          ansible_host: 172.16.20.201
          ansible_connection: local
          ansible_become: false
"""
MOCK = """import json,sys
cfg=json.load(sys.stdin)
password=cfg.get("password","")
if password and password != "fixture-only-$HOME-'quoted'-password":
    sys.exit(6)
if cfg["action"] == "configure":
    if cfg["apply"] or not password:
        sys.exit(8)
    result={"outcome":"plan","changed":[],"planned":[]}
else:
    result={"outcome":"inventory","inventory":{
        "hardware":"HP fixture","bios":"U21","bios_date":"fixture","cpu":"Intel fixture",
        "kernel":"fixture","arch":"x86_64","mei":True,"rpc":"3.1.4","amt":"16.1",
        "build":"fixture","sku":"fixture","features":"vPro","uuid":"fixture",
        "mode":"activated in admin control mode","provisioning":"complete",
        "os_ip":"172.16.20.200","amt_ip":"172.16.20.210","dhcp":False,
        "mac":"fixture","link":"up","dns_suffix":"","tls":"Server","health":"ready",
        "sol_ttys":["ttyS4"],"getty":{"enabled":"enabled","active":"active"},"checks":{}}}
print("fixture banner")
print("VPRO_RESULT_JSON:"+json.dumps(result))
"""


def run_case(directory, source, play, expected_rc, markers, password=False,
             limit="k8s-master01", env_overrides=None, report=False, hosts=HOSTS):
    inventory = directory / "hosts.yml"
    inventory.write_text(hosts)
    override = directory / "vars.json"
    override.write_text(json.dumps({"vpro_helper": source}))
    env = os.environ.copy()
    # Do not inherit operator settings or secrets during CI.
    for name in list(env):
        if name.startswith("VPRO_"):
            del env[name]
    if password:
        env["VPRO_AMT_PASSWORD_" + (limit or "k8s-master01").upper().replace("-", "_")] = FIXTURE_PASSWORD
    env["VPRO_AMT_IP"] = "172.16.20.210"
    for key, value in (env_overrides or {}).items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    env["ANSIBLE_NOCOLOR"] = "1"
    command = ["ansible-playbook", "-i", str(inventory), f"playbooks/{play}",
               "-e", "ansible_become=false", "-e", f"@{override}"]
    if limit:
        command += ["--limit", limit]
    report_path = directory / "vpro-inventory.txt"
    report_path.unlink(missing_ok=True)
    if report:
        command = ["bash", str(ROOT / "scripts/lifecycle/run-vpro-inventory-report.sh"),
                   str(report_path), *command[1:]]
    result = subprocess.run(
        command,
        cwd=ANSIBLE, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, timeout=90, check=False,
    )
    if FIXTURE_PASSWORD in result.stdout:
        raise AssertionError("Fixture password leaked in task output")
    assert (result.returncode == 0) == expected_rc, result.stdout
    for marker in markers:
        assert marker in result.stdout, result.stdout
    if report:
        if not report_path.exists():
            assert not expected_rc, result.stdout
            assert "did not produce a readable report" in result.stdout, result.stdout
        else:
            report_text = report_path.read_text()
            assert stat.S_IMODE(report_path.stat().st_mode) == 0o600
            assert "INTEL vPro / AMT INVENTORY" in report_text
            assert FIXTURE_PASSWORD not in report_text
            assert report_text in result.stdout, result.stdout
            assert "PLAY RECAP" in result.stdout.split(report_text)[0], result.stdout
            assert '"msg": [' not in result.stdout, result.stdout
            assert max(map(len, report_text.splitlines())) <= 80, report_text
    return result.stdout


with tempfile.TemporaryDirectory() as work:
    directory = Path(work)
    # Exercise the actual helper in read-only mode on the CI machine: replace
    # only root/firmware-access checks to prevent accessing real AMT or getty.
    actual = (ANSIBLE / "scripts/vpro.py").read_text()
    actual = actual.replace('if __name__ == "__main__":\n    main()',
                            'if __name__ == "__main__":\n'
                            '    os.geteuid = lambda: 0\n'
                            '    trusted_rpc = lambda: False\n'
                            '    sol_ttys = lambda: []\n'
                            '    main()')
    run_case(directory, actual, "98-vpro-inventory.yml", True,
             ["missing/unusable", "Raw collector rc=0"], report=True)
    run_case(directory, MOCK, "98-vpro-inventory.yml", True,
             ["HP fixture", "response received (see WSMAN health)"], password=True, report=True)
    failing_auth = MOCK.replace('if password and password !=', 'if password: sys.exit(7)\nif password and password !=')
    run_case(directory, failing_auth, "98-vpro-inventory.yml", True,
             ["HP fixture", "Password-free baseline retained"], password=True, report=True)
    run_case(directory, "raise SystemExit(7)", "98-vpro-inventory.yml", False,
             ["collection failed", "Raw collector rc=7"], report=True)
    run_case(directory, MOCK, "99-vpro-configure.yml", True,
             ['"outcome": "plan"'], password=True)
    run_case(directory, "raise SystemExit(7)", "99-vpro-configure.yml", False,
             ["Configuration collector failed (rc=7"], password=True)
    # JSON profiles select the correct target while retaining the whole fleet
    # for duplicate-address and OS-IP checks. Exercise the real templating.
    fleet = {"defaults": {"gateway": "172.16.20.254", "dns": "172.16.16.1"},
             "nodes": {"k8s-master01": {"amt_ip": "172.16.20.100"},
                       "k8s-worker01": {"amt_ip": "172.16.20.101", "dns": "172.16.16.2"}}}
    json_env = {"VPRO_AMT_IP": None, "VPRO_AMT_CONFIG_JSON": json.dumps(fleet)}
    fleet_fixture = MOCK.replace('"amt_ip":"172.16.20.210"', '"amt_ip":"172.16.20.100"')
    run_case(directory, fleet_fixture, "98-vpro-inventory.yml", True,
             ["Nodes: 2 | Local ready: 2 | ACM: 2 | IP drift: 1", "MATCH", "DRIFT",
              "Semaphore JSON environment", "VPRO_AMT_PASSWORD_K8S_WORKER01"],
             limit=None, env_overrides=json_env, report=True)
    selected_fixture = MOCK.replace('if cfg["apply"] or not password:',
                                    'if cfg["apply"] or not password or cfg["amt_ip"] != "172.16.20.101" or cfg["dns"] != "172.16.16.2" or cfg["gateway"] != "172.16.20.254":')
    run_case(directory, selected_fixture, "99-vpro-configure.yml", True,
             ['"outcome": "plan"', "172.16.20.101", "Semaphore JSON environment"],
             password=True, limit="k8s-worker01", env_overrides=json_env)
    run_case(directory, MOCK, "99-vpro-configure.yml", False,
             ["Remove legacy VPRO_AMT_IP/GATEWAY/DNS"],
             env_overrides={"VPRO_AMT_CONFIG_JSON": json.dumps(fleet)})
    invalid = {"nodes": {"k8s-master01": {"amt_ip": "172.16.20.100", "password": FIXTURE_PASSWORD}}}
    run_case(directory, MOCK, "98-vpro-inventory.yml", False,
             ["no credentials"], env_overrides={"VPRO_AMT_IP": None, "VPRO_AMT_CONFIG_JSON": json.dumps(invalid)}, report=True)
    run_case(directory, MOCK, "99-vpro-configure.yml", False,
             ["No desired AMT IPv4 for this node"],
             limit="k8s-worker01", env_overrides={"VPRO_AMT_IP": None, "VPRO_AMT_CONFIG_JSON": '{"nodes":{}}'})
    # Direct CLI remains backward-compatible without a report-file path.
    run_case(directory, MOCK, "98-vpro-inventory.yml", True,
             ["INTEL vPro / AMT INVENTORY", "HP fixture"])
    # Simulate offline SSH using a local executable, never sending a packet.
    offline_ssh = directory / "offline-ssh"
    offline_ssh.write_text("#!/bin/sh\necho 'fixture: connection refused' >&2\nexit 255\n")
    offline_ssh.chmod(0o700)
    offline_hosts = HOSTS.rsplit("ansible_connection: local", 1)
    offline_hosts = (offline_hosts[0] + "ansible_connection: ssh\n"
                     + "          ansible_ssh_executable: " + str(offline_ssh)
                     + offline_hosts[1])
    run_case(directory, fleet_fixture, "98-vpro-inventory.yml", True,
             ["SSH unavailable: 1", "SSH OFFLINE", "k8s-worker01"],
             limit=None, env_overrides=json_env, report=True, hosts=offline_hosts)
    run_case(directory, fleet_fixture, "98-vpro-inventory.yml", True,
             ["SSH unavailable: 1", "SSH OFFLINE", "k8s-worker01"],
             limit="k8s-worker01", env_overrides=json_env, report=True, hosts=offline_hosts)
print("Fourteen Ansible vPro transport cases passed")
