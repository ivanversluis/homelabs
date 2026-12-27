#!/bin/bash
# Manual, tightly scoped state-only handoff. No raw Terraform outputs in logs.
set +x
set -euo pipefail
umask 077
unset TF_LOG TF_LOG_CORE TF_LOG_PROVIDER TF_LOG_PATH TF_CLI_ARGS TF_CLI_ARGS_init TF_CLI_ARGS_plan TF_CLI_ARGS_show TF_CLI_ARGS_apply
export TF_IN_AUTOMATION=1

fail() { printf '%s\n' "$1" >&2; exit 2; }
mode=${1:-}
if [[ "$mode" == plan && $# == 1 ]]; then
    :
elif [[ "$mode" == apply && $# == 2 && "$2" =~ ^[a-f0-9]{64}$ ]]; then
    :
else
    fail 'Usage: terraform-access-detach.sh plan | apply PLAN_SHA256'
fi
for tool in terraform python3 git sha256sum; do
    command -v "$tool" >/dev/null 2>&1 || fail 'Required runner tool missing.'
done

bootstrap=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
cd -- "$bootstrap/../deployments"
state_dir=/var/lib/terraform-state/homelab
state="$state_dir/terraform.tfstate"
private="$state_dir/phase2-access-detach"
[[ -s "$state" && ! -L "$state" ]] || fail 'Existing state is unavailable.'
[[ ! -L "$private" ]] || fail 'Private plan directory is unsafe.'
mkdir -p -m 700 -- "$private" || fail 'Cannot prepare private plan directory.'
chmod 700 -- "$private"
mkdir -- "$private/run.lock" 2>/dev/null || fail 'Another phase-2 run is active; inspect lock privately.'
trap 'rmdir -- "$private/run.lock" 2>/dev/null || true' EXIT
[[ ! -e "$state_dir/.terraform.tfstate.lock.info" ]] || fail 'Terraform state is locked.'
revision=$(git rev-parse HEAD 2>/dev/null) || fail 'Cannot determine repository revision.'
checkout_status=$(git status --porcelain --untracked-files=normal -- ../ 2>/dev/null) ||
    fail 'Cannot verify repository checkout.'
[[ -z "$checkout_status" ]] || fail 'Checkout has unreviewed Terraform changes.'
plan="$private/access-detach.tfplan"
commit_file="$private/revision"
guard() {
    terraform show -json "$plan" 2>/dev/null | python3 -I -B "$bootstrap/guard-access-detach-plan.py"
}

terraform init -input=false -lockfile=readonly >/dev/null 2>&1 || fail 'Terraform init failed; inspect privately.'
[[ "$(terraform workspace show 2>/dev/null)" == default ]] || fail 'Unexpected Terraform workspace.'
if [[ "$mode" == plan ]]; then
    # Invalidate any previous approval before generating a new saved plan.
    rm -f -- "$plan" "$commit_file"
    terraform plan -refresh=false -input=false -lock-timeout=60s -out="$plan" >/dev/null 2>&1 ||
        fail 'Terraform plan failed; no approved plan available. Inspect privately.'
    chmod 600 -- "$plan"
    if ! result=$(guard); then
        rm -f -- "$plan"
        fail 'No approved plan saved. Do not apply; inspect privately.'
    fi
    printf '%s\n' "$result"
    if [[ "$result" == *"detachments=0" ]]; then
        rm -f -- "$plan"
        printf '%s\n' 'No detachments needed; nothing to apply.'
        exit 0
    fi
    printf '%s\n' "$revision" > "$commit_file"
    digest=$(sha256sum "$plan")
    printf 'Private plan SHA256: %s\n' "${digest%% *}"
    printf '%s\n' 'Plan only; no changes applied. Review privately before approving this exact digest.'
else
    [[ -f "$plan" && ! -L "$plan" && -f "$commit_file" && ! -L "$commit_file" ]] ||
        fail 'No saved phase-2 plan.'
    [[ "$(cat -- "$commit_file")" == "$revision" ]] || fail 'Repository revision changed; replan.'
    digest=$(sha256sum "$plan")
    [[ "${digest%% *}" == "$2" ]] || fail 'Plan digest mismatch; replan/review.'
    result=$(guard) || fail 'Plan guard blocked apply.'
    [[ "$result" == *"detachments=2" ]] || fail 'No approved detachments to apply.'
    printf '%s\n' "$result"
    backup=$(mktemp "$private/state-backup.XXXXXX") || fail 'Cannot create private state backup.'
    cat -- "$state" > "$backup" || fail 'Cannot save private state backup.'
    chmod 600 -- "$backup"
    # Terraform also verifies the saved plan still matches the backend state
    # serial/lineage and acquires its own state lock.
    terraform apply -input=false -lock-timeout=60s "$plan" >/dev/null 2>&1 ||
        fail 'Apply failed or plan is stale. Inspect state privately; do not retry blindly.'
    rm -f -- "$plan" "$commit_file"
    printf '%s\n' 'Guarded apply finished. Run the existing private audit and verify Access in the dashboard.'
fi
