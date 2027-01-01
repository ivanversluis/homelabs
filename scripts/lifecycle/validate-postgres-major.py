#!/usr/bin/env python3
"""Guard the supported PostgreSQL major in repository-owned YAML image references."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ROOTS = ("compute", "infra", "platform", "services", "workloads")
# Deliberate migration PRs must change this policy and document a tested
# dump/restore or pg_upgrade, application compatibility, cutover and rollback.
APPROVED_MAJOR = 16
IMAGE = re.compile(r'^\s*(?:-\s*)?image:\s*["\']?((?:(?:docker\.io|index\.docker\.io)/)?(?:library/)?postgres)(?=[:@\s"\']|$)([^\s"\'#]*)')
TAG = re.compile(r'^:(\d+)(?:[.\-]|$)')


def violations(root):
    for directory in ROOTS:
        for path in sorted((root / directory).rglob("*")):
            if path.suffix not in (".yaml", ".yml") or "vendor" in path.parts:
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                match = IMAGE.match(line)
                if match:
                    tag = TAG.match(match.group(2).split("@", 1)[0])
                    if not tag or int(tag.group(1)) != APPROVED_MAJOR:
                        yield f"{path.relative_to(root)}:{number}: unapproved PostgreSQL major or unversioned image"


def main():
    errors = list(violations(ROOT))
    if errors:
        print("\n".join(errors), file=sys.stderr)
        print("Use a reviewed migration PR, not an image-only major bump.", file=sys.stderr)
        return 1
    print(f"PostgreSQL image major policy: {APPROVED_MAJOR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
