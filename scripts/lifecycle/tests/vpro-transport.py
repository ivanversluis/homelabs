"""Exercise the actual Ansible transport locally, using read-only test fixtures."""
import json
import os
from pathlib import Path
import subprocess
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


def run_case(directory, source, play, expected_rc, markers, password=False):
    inventory = directory / "hosts.yml"
    inventory.write_text(HOSTS)
    override = directory / "vars.json"
    override.write_text(json.dumps({"vpro_helper": source}))
    env = os.environ.copy()
    # Do not inherit operator settings or secrets during CI.
    for name in list(env):
        if name.startswith("VPRO_"):
            del env[name]
    if password:
        env["VPRO_AMT_PASSWORD_K8S_MASTER01"] = FIXTURE_PASSWORD
    env["VPRO_AMT_IP"] = "172.16.20.210"
    env["ANSIBLE_NOCOLOR"] = "1"
    result = subprocess.run(
        ["ansible-playbook", "-i", str(inventory), f"playbooks/{play}",
         "--limit", "k8s-master01", "-e", "ansible_become=false", "-e", f"@{override}"],
        cwd=ANSIBLE, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, timeout=90, check=False,
    )
    if FIXTURE_PASSWORD in result.stdout:
        raise AssertionError("Fixture password leaked in task output")
    assert (result.returncode == 0) == expected_rc, result.stdout
    for marker in markers:
        assert marker in result.stdout, result.stdout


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
             ["missing/unusable", "Raw collector rc=0"])
    run_case(directory, MOCK, "98-vpro-inventory.yml", True,
             ["HP fixture", "response received (see WSMAN health)"], password=True)
    failing_auth = MOCK.replace('if password and password !=', 'if password: sys.exit(7)\nif password and password !=')
    run_case(directory, failing_auth, "98-vpro-inventory.yml", True,
             ["HP fixture", "Password-free baseline retained"], password=True)
    run_case(directory, "raise SystemExit(7)", "98-vpro-inventory.yml", False,
             ["collection failed", "Raw collector rc=7"])
    run_case(directory, MOCK, "99-vpro-configure.yml", True,
             ['"outcome": "plan"'], password=True)
    run_case(directory, "raise SystemExit(7)", "99-vpro-configure.yml", False,
             ["Configuration collector failed (rc=7"], password=True)
print("Six Ansible vPro transport cases passed")
