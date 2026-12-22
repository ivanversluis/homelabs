# AGENTS.md (homelabs)

Instructions for every AI coding agent working in this repository (GitHub Copilot,
Codex, Claude and others). Full repository conventions are in
[.github/copilot-instructions.md](.github/copilot-instructions.md).

## 1. Private values: NON-NEGOTIABLE

The real homelab domain (and any value listed in the private pattern sources in
[docs/sensitive-data-guard.md](docs/sensitive-data-guard.md)) is private. It is
public **nowhere** that this repository controls.

Never write it in:

- repository files: manifests, docs, comments, scripts, tests, fixtures;
- commit messages, branch names and tags;
- GitHub issue/PR titles and bodies, comments, review comments, release notes,
  gists or discussions;
- anything you paste from live systems: `kubectl` output, pod logs, cloudflared
  logs, Grafana URLs, browser screenshots and Cloudflare error pages all contain
  it.

Instead:

- manifests/config: use the Flux substitution variable `${DOMAIN}`;
- prose: use `<domain>` or `grafana.${DOMAIN}`;
- evidence from logs: redact hostnames, public IPs and Cloudflare ray IDs before
  quoting them, or filter them out:
  `... | grep -v -i -F -f "$(git rev-parse --git-common-dir)/info/forbidden-patterns"`.

### Publication preflight

Review the exact outbound content before any Git/GitHub write, including
changes, file names, refs, commit messages, issue/PR bodies, and comments.
When the checker and private patterns are available, scan it with:

```bash
scripts/check-sensitive-data.sh --label "PR body" /path/to/body.md
```

Exit 0 permits publication after review; exit 1 requires redaction and a rescan.
Exit 3 means the patterns are unavailable, not that the scan passed.
Any other checker error must be resolved before publishing.

### Temporary repository-only agent mode

If private patterns are unavailable (exit 3), or a connector-only session
cannot run the local checker, agents may publish branches, commits, issues,
comments, and pull requests under these conditions:

- Use only public repository material and public technical references. Do not
  publish private context, credentials, or live-system evidence such as logs,
  screenshots, telemetry, and real hostnames.
- The agent reviews every outgoing change and text for private values, uses
  placeholders, and reports that the local private-pattern scan was unavailable.
- Leave GitHub security checks and review/merge requirements in place. They
  run after publication and do not prevent initial exposure.
- If a private value is found, the checker fails unexpectedly, or private/live
  evidence is needed, stop until the normal preflight can be performed.

With local Git hooks enabled and missing patterns, use
`ALLOW_MISSING_SENSITIVE_PATTERNS=1` for the individual commit or push command
only under these conditions. Connector-only agents can use GitHub write tools
after the same review. Never use `--no-verify`, override `core.hooksPath`, or
suppress a finding.

If a private value was published, stop and tell the user immediately. Follow the
incident steps in [docs/sensitive-data-guard.md](docs/sensitive-data-guard.md).

## 2. Read the repository instructions

Read [.github/copilot-instructions.md](.github/copilot-instructions.md) and the
role file in [.github/agents/](.github/agents/) that matches the task before
changing anything.
