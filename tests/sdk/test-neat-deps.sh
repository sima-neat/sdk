#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT

# shellcheck disable=SC1091
source "${ROOT_DIR}/scripts/neat-deps.sh"

export SDK_DEPS_MANIFEST="${TMP_DIR}/manifest.json"
cat > "${SDK_DEPS_MANIFEST}" <<'JSON'
{
  "core": {
    "ref": "v0.3.0"
  }
}
JSON

[[ "$(neat_dependency_target core core)" == "core@v0.3.0" ]]
[[ "$(neat_dependency_ref core)" == "v0.3.0" ]]

# String entries and surrounding whitespace are accepted.
printf '{"core": " v0.4.0 "}\n' > "${SDK_DEPS_MANIFEST}"
[[ "$(neat_dependency_ref core)" == "v0.4.0" ]]
printf '{"core": {"ref": " main:latest "}}\n' > "${SDK_DEPS_MANIFEST}"
[[ "$(neat_dependency_ref core)" == "main:latest" ]]

assert_invalid_ref() {
  local ref_json="$1" message="$2"
  printf '{"core": %s}\n' "${ref_json}" > "${SDK_DEPS_MANIFEST}"
  if neat_dependency_target core core > /dev/null 2> "${TMP_DIR}/invalid-ref.err"; then
    echo "Expected core ref ${ref_json} to be rejected" >&2
    exit 1
  fi
  grep -Fq "${message}" "${TMP_DIR}/invalid-ref.err"
}
assert_invalid_ref '{"ref": ""}' 'must define a non-empty ref'
assert_invalid_ref '{"ref": "v1.0 bad"}' "must not contain '@' or whitespace"
assert_invalid_ref '{"ref": "main:not-a-hash"}' "spec must be 'latest' or a git hash"
printf '{}\n' > "${SDK_DEPS_MANIFEST}"
if neat_dependency_target core core > /dev/null 2> "${TMP_DIR}/invalid-ref.err"; then
  echo "Expected a missing core dependency to be rejected" >&2
  exit 1
fi
grep -Fq "must define dependency 'core'" "${TMP_DIR}/invalid-ref.err"

# Production pins come from deps/manifest.json; only their parsing is asserted here.
export SDK_DEPS_MANIFEST="${ROOT_DIR}/deps/manifest.json"
for dependency in core apps insight sima-cli; do
  if ! actual="$(neat_dependency_ref "${dependency}")" || [[ -z "${actual}" ]]; then
    echo "Expected a valid ${dependency} ref in ${SDK_DEPS_MANIFEST}" >&2
    exit 1
  fi
done

git_repo="${TMP_DIR}/git-source"
git init --quiet "${git_repo}"
git -C "${git_repo}" config user.name test
git -C "${git_repo}" config user.email test@example.com
printf 'source\n' > "${git_repo}/README"
git -C "${git_repo}" add README
git -C "${git_repo}" commit --quiet -m source
git -C "${git_repo}" branch -M main
git -C "${git_repo}" tag -a v1.0.0 -m v1.0.0
expected_commit="$(git -C "${git_repo}" rev-parse HEAD)"

[[ "$(neat_resolve_git_ref "${git_repo}" v1.0.0)" == "${expected_commit}" ]]
[[ "$(neat_resolve_git_ref "${git_repo}" main:latest)" == "${expected_commit}" ]]
[[ "$(neat_resolve_git_ref "${git_repo}" "main:${expected_commit}")" == "${expected_commit}" ]]
[[ "$(neat_resolve_git_ref "${git_repo}" "${expected_commit}")" == "${expected_commit}" ]]

set +e
neat_resolve_git_ref "${git_repo}" v9.9.9 > "${TMP_DIR}/missing-ref.out" 2> "${TMP_DIR}/missing-ref.err"
missing_ref_status=$?
set -e
[[ "${missing_ref_status}" == "3" ]]
grep -Fq 'ref v9.9.9 does not exist yet' "${TMP_DIR}/missing-ref.err"

export SDK_DEPS_MANIFEST="${TMP_DIR}/manifest.json"
cat > "${SDK_DEPS_MANIFEST}" <<JSON
{
  "core": {
    "ref": "main:${expected_commit}"
  }
}
JSON
[[ "$(neat_resolve_dependency_source_ref core "${git_repo}")" == "${expected_commit}" ]]

echo "Neat dependency manifest tests passed."
