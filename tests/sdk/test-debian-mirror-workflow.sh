#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
workflow="${repo_root}/.github/workflows/sync-debian-pre-release-mirror.yml"
sync_script="${repo_root}/scripts/sync-debian-pre-release-mirror.sh"
apt_mirror2_installer="${repo_root}/scripts/install-apt-mirror2.sh"
documentation="${repo_root}/docs/debian-pre-release-mirror.md"
summary_workflow="${repo_root}/.github/workflows/daily-pre-release-mirror-summary.yml"

bash -n "${sync_script}"
bash -n "${apt_mirror2_installer}"
python3 -m py_compile "${repo_root}/scripts/validate-debian-mirror.py"
python3 -m py_compile "${repo_root}/scripts/compare-debian-mirror-inventories.py"
python3 -m py_compile "${repo_root}/scripts/prepare-debian-by-hash.py"
python3 -m py_compile "${repo_root}/scripts/prepare-debian-package-paths.py"
python3 -m py_compile "${repo_root}/scripts/collect-debian-mirror-summary.py"
python3 -m py_compile "${repo_root}/scripts/generate-debian-mirror-summary.py"
python3 -m py_compile "${repo_root}/scripts/post-debian-mirror-summary.py"
python3 "${repo_root}/tests/sdk/test-debian-mirror-sync.py"
python3 "${repo_root}/tests/sdk/test-debian-by-hash.py"
python3 "${repo_root}/tests/sdk/test-debian-mirror-summary.py"

grep -Fq 'workflow_dispatch:' "${workflow}"
grep -Fq 'schedule:' "${workflow}"
grep -Fq 'cron: "17,47 * * * *"' "${workflow}"
grep -Fq 'github.event_name }}" == "schedule"' "${workflow}"
grep -Fq "inputs.minimum_free_gib || '25'" "${workflow}"
grep -Fq "inputs.download_workers || '16'" "${workflow}"
grep -Fq 'runs-on: [self-hosted, Linux, X64, apt-mirror]' "${workflow}"
grep -Fq 'cancel-in-progress: false' "${workflow}"
grep -Fq 'environment: production' "${workflow}"
grep -Fq 'id-token: write' "${workflow}"
grep -Fq 'scripts/install-apt-mirror2.sh' "${workflow}"
grep -Fq 'apt-cache show apt-mirror2' "${apt_mirror2_installer}"
grep -Fq '22.04|24.04|26.04' "${apt_mirror2_installer}"
grep -Fq 'signed-by=${PACKAGECLOUD_KEYRING}' "${apt_mirror2_installer}"
grep -Fq 'DDE9C7D7C3EEBA0B18758002D8DAB1FC88E4447F' "${apt_mirror2_installer}"
grep -Fq 'ln -s "$(command -v apt-mirror)" /usr/local/bin/apt-mirror2' "${apt_mirror2_installer}"
grep -Fq 'cron: "10 15 * * *"' "${summary_workflow}"
grep -Fq -- '--schedule "${EVENT_SCHEDULE}"' "${summary_workflow}"
grep -Fq 'runs-on: [self-hosted, Linux, X64, issue-triage]' "${summary_workflow}"
if grep -Eqi 'alice' "${summary_workflow}" "${documentation}"; then
  echo "User-facing mirror summary text must use agent summary terminology" >&2
  exit 1
fi
grep -Fq 'actions: read' "${summary_workflow}"
grep -Fq 'GH_TOKEN: ${{ github.token }}' "${summary_workflow}"
if grep -Eqi 'codex exec|CODEX_HOME|OPENAI_API_KEY|prompt-output' \
  "${summary_workflow}" "${repo_root}/scripts/generate-debian-mirror-summary.py"; then
  echo "The mirror digest must not execute an agent over untrusted package metadata" >&2
  exit 1
fi
if grep -Eq 'AWS_|VULCAN_|configure-aws-credentials|id-token: write' "${summary_workflow}"; then
  echo "The daily summary must read GitHub workflow results without AWS/Vulcan credentials" >&2
  exit 1
fi
grep -Fq 'SLACK_BOT_TOKEN' "${summary_workflow}"
grep -Fq 'SLACK_MIRROR_NOTIFICATION_CHANNEL_ID' "${summary_workflow}"
grep -Fq 'post_to_slack != true' "${summary_workflow}"
grep -Fq "github.event_name == 'workflow_dispatch' && inputs.post_to_slack == true" "${summary_workflow}"
grep -Fq 'set nthreads ${APT_MIRROR2_THREADS}' "${sync_script}"
grep -Fq 'set gpg_verify off' "${sync_script}"
grep -Fq 'by-hash=no' "${sync_script}"
grep -Fq 'Acquire-By-Hash' "${repo_root}/scripts/prepare-debian-by-hash.py"
grep -Fq -- "--include '*/by-hash/*/*'" "${sync_script}"
grep -Fq -- '-name Release -print0' "${sync_script}"
grep -Fq 'deb [trusted=yes] https://debian.neat.sima.ai/daily agate non-free' "${documentation}"
if grep -Eq 'gpgv|SIGNING_KEY|PINNED_KEY' "${sync_script}" "${workflow}"; then
  echo "The internal pre-release mirror must not require an APT signing key" >&2
  exit 1
fi
grep -Fq 'Added package files:' "${sync_script}"
grep -Fq 'Removed from package indexes:' "${sync_script}"
grep -Fq 'Package version changes:' "${sync_script}"
grep -Fq 'pool filename(s) with different content; publishing digest-specific paths' "${sync_script}"
# shellcheck disable=SC2016
grep -Fq '.mirror/agate/inventories/${source_digest}.json' "${sync_script}"
# shellcheck disable=SC2016
grep -Fq '.mirror/agate/changes/${source_digest}.json' "${sync_script}"
grep -Fq '.Metadata["source-inrelease-sha256"]' "${sync_script}"
grep -Fq '.Metadata["inventory-key"]' "${sync_script}"
grep -Fq -- '--metadata "source-inrelease-sha256=${source_digest},inventory-key=${inventory_key}"' "${sync_script}"
grep -Fq 'debian-pre-release-mirror-result-${{ github.run_id }}' "${workflow}"
grep -Fq 'DEBIAN_MIRROR_REPORT_DIR' "${workflow}"
grep -Fq 'retention-days: 3' "${workflow}"
grep -Fq 'window-hours must be between 1 and 72' "${repo_root}/scripts/collect-debian-mirror-summary.py"

# These grep patterns intentionally match literal shell expressions in the
# implementation rather than expanding them in this test process.
# shellcheck disable=SC2016
pool_upload_line="$(grep -nF 's3 sync "${PUBLISH_REPOSITORY}/pool/' "${sync_script}" | cut -d: -f1)"
# shellcheck disable=SC2016
by_hash_upload_line="$(grep -nF 's3 sync "${PUBLISH_DISTS}/' "${sync_script}" | head -n 1 | cut -d: -f1)"
# shellcheck disable=SC2016
release_upload_line="$(grep -nF 'aws s3 cp "${PUBLISH_DISTS}/${SUITE}/Release"' "${sync_script}" | cut -d: -f1)"
manifest_upload_line="$(grep -n '/.mirror/agate/publication.json' "${sync_script}" | tail -n 1 | cut -d: -f1)"
publication_upload_line="$(grep -nF 'aws s3 cp "${PUBLICATION_JSON}"' "${sync_script}" | cut -d: -f1)"
publication_time_line="$(grep -nF 'publication_time="$(date -u' "${sync_script}" | head -n 1 | cut -d: -f1)"
report_write_line="$(grep -nF 'write_change_report "${result}"' "${sync_script}" | head -n 1 | cut -d: -f1)"
invalidation_line="$(grep -nF 'aws cloudfront create-invalidation' "${sync_script}" | cut -d: -f1)"

test "${pool_upload_line}" -lt "${by_hash_upload_line}"
test "${by_hash_upload_line}" -lt "${release_upload_line}"
test "${release_upload_line}" -lt "${publication_time_line}"
test "${publication_time_line}" -lt "${report_write_line}"
test "${release_upload_line}" -lt "${manifest_upload_line}"
test "${report_write_line}" -lt "${publication_upload_line}"
test "${report_write_line}" -lt "${invalidation_line}"

echo "Debian mirror workflow checks passed"
