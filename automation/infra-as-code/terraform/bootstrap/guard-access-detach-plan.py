#!/usr/bin/env python3
"""Fail closed on anything except the repository-declared Access state detachments.

Accept Terraform show -json on stdin only. Never print plan data or addresses.
"""
import json
import sys

ACCESS_KIND = "cloudflare_zero_trust_access_application"
# Derived from the two legacy callers that enabled Access with no policy_ids.
# These are repository addresses, not live IDs; unexpected state needs review.
EXPECTED = frozenset(
    f"module.{app}.module.oidc.module.cloudflare.{ACCESS_KIND}.app[0]"
    for app in ("homepage", "longhorn")
)


class UnsafePlan(Exception):
    pass


def check(plan):
    if (not isinstance(plan, dict)
            or not str(plan.get("format_version", "")).startswith("1.")
            or plan.get("complete") is not True
            or plan.get("errored") is not False
            or plan.get("deferred_changes")
            or plan.get("action_invocations")
            or plan.get("resource_drift")):
        raise UnsafePlan()
    changes = plan.get("resource_changes")
    # Terraform may omit this array for a genuinely empty plan.
    if changes is None:
        changes = []
    if not isinstance(changes, list):
        raise UnsafePlan()
    detached = set()
    seen = set()
    for entry in changes:
        change = entry["change"]
        address = entry["address"]
        if (not isinstance(address, str) or not address
                or entry.get("mode") not in ("managed", "data")
                or not isinstance(entry.get("type"), str)
                or address in seen or entry.get("previous_address")
                or entry.get("deposed") or change.get("importing")
                or entry.get("importing")):
            raise UnsafePlan()
        seen.add(address)
        actions = change["actions"]
        if actions == ["forget"] and entry.get("mode") == "managed":
            if address not in EXPECTED or entry.get("type") != ACCESS_KIND:
                raise UnsafePlan()
            detached.add(address)
        elif actions != ["no-op"]:
            # Includes refresh reads deferred to apply, updates, replaces and
            # destructive or create-and-forget actions of any resource type.
            raise UnsafePlan()
        elif entry.get("mode") == "managed" and str(entry.get("type", "")).startswith(
                "cloudflare_zero_trust_access_"):
            raise UnsafePlan()
    outputs = plan.get("output_changes", {})
    if not isinstance(outputs, dict) or any(
            change.get("actions") != ["no-op"] for change in outputs.values()):
        raise UnsafePlan()
    # Do not silently accept partial ownership or a new historical address.
    if detached and detached != EXPECTED:
        raise UnsafePlan()
    if plan.get("applyable") is not bool(detached):
        raise UnsafePlan()
    return len(detached)


def main():
    try:
        count = check(json.load(sys.stdin))
    except Exception:
        print("Access detachment guard: BLOCKED (unexpected or incomplete plan).")
        return 2
    print("Access detachment guard: PASS; state-only detachments=" + str(count))
    return 0


if __name__ == "__main__":
    sys.exit(main())
