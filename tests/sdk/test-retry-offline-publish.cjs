'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { retryPublication } = require('../../.github/scripts/retry-offline-publish.cjs');

function fixture() {
  const run = { id: 42, path: '.github/workflows/offline-sdk-bundle.yml', name: 'Build SDK Offline Bundle — codex/pib-swu-after-container',
    repository: { full_name: 'sima-neat/sdk' }, head_repository: { full_name: 'sima-neat/sdk' },
    event: 'workflow_run', status: 'completed', conclusion: 'failure', run_attempt: 1 };
  const state = { run, recheck: null,
    jobs: [{ id: 7, name: 'Publish offline SDK package to Vulcan / Publish Vulcan artifacts', status: 'completed', conclusion: 'failure' }],
    log: 'upload failed: sdk-image-aarch64.tar.zst to s3://bucket/archive An error occurred (InvalidPart) when calling the CompleteMultipartUpload operation: One or more of the specified parts could not be found.',
    artifacts: ['sdk-offline-package-x86_64', 'sdk-offline-package-aarch64'].map(name => ({ name, expired: false })),
    writes: [], reads: 0 };
  const context = { repo: { owner: 'sima-neat', repo: 'sdk' }, payload: { workflow_run: { run_attempt: 1 } } };
  const github = {
    async request(route, params) {
      if (route.startsWith('POST')) { state.writes.push({ route, params }); return {}; }
      if (route.endsWith('/logs')) return { data: state.log };
      state.reads++;
      return { data: state.reads > 1 && state.recheck ? state.recheck : { ...state.run } };
    },
    async paginate(route) { return route.endsWith('/jobs') ? state.jobs : state.artifacts; },
  };
  return { state, context, github, call: (extra = {}) => retryPublication({ github, context, runId: 42, ...extra }) };
}

test('InvalidPart reruns only the failed publisher, reusing completed build artifacts', async () => {
  const f = fixture();
  assert.deepEqual(await f.call(), { retried: true, eligible: true, reason: 'Requested publisher-only retry', runId: 42, jobId: 7, nextAttempt: 2 });
  assert.equal(f.state.writes.length, 1);
  assert.equal(f.state.writes[0].route, 'POST /repos/{owner}/{repo}/actions/jobs/{job_id}/rerun');
  assert.equal(f.state.writes[0].params.job_id, 7);
});

test('one further retry is allowed; attempt three stops', async () => {
  for (const attempt of [2, 3]) {
    const f = fixture(); f.state.run.run_attempt = attempt; f.context.payload.workflow_run.run_attempt = attempt;
    const result = await f.call();
    assert.equal(result.retried, attempt === 2);
    assert.equal(f.state.writes.length, attempt === 2 ? 1 : 0);
  }
});

for (const code of ['RequestTimeout', 'InternalError', 'SlowDown', 'ServiceUnavailable']) {
  test(`retries transient S3 ${code}`, async () => {
    const f = fixture(); f.state.log = f.state.log.replace('InvalidPart', code);
    assert.equal((await f.call()).retried, true);
  });
}

for (const message of ['AccessDenied', 'SignatureDoesNotMatch', 'checksum mismatch', 'NoSuchUpload']) {
  test(`does not retry permanent or unclassified error: ${message}`, async () => {
    const f = fixture(); f.state.log = f.state.log.replace('InvalidPart', message);
    assert.equal((await f.call()).retried, false); assert.equal(f.state.writes.length, 0);
  });
}

test('dry run reports eligibility without writing', async () => {
  const f = fixture(); const result = await f.call({ dryRun: true });
  assert.equal(result.eligible, true); assert.equal(result.retried, false); assert.equal(f.state.writes.length, 0);
});

test('refuses wrong workflow, repository, fork, PR and uncompleted or successful runs', async () => {
  for (const change of [{ path: '.github/workflows/docker-build.yml' },
    { repository: { full_name: 'other/sdk' } }, { head_repository: { full_name: 'fork/sdk' } },
    { event: 'pull_request' }, { status: 'in_progress' }, { conclusion: 'success' }]) {
    const f = fixture(); Object.assign(f.state.run, change);
    assert.equal((await f.call()).retried, false); assert.equal(f.state.writes.length, 0);
  }
});

test('refuses stale notifications and a run changed by another retry', async () => {
  const stale = fixture(); stale.context.payload.workflow_run.run_attempt = 2;
  assert.equal((await stale.call()).retried, false);
  const changed = fixture(); changed.state.recheck = { ...changed.state.run, run_attempt: 2, status: 'queued' };
  assert.equal((await changed.call()).retried, false); assert.equal(changed.state.writes.length, 0);
});

test('refuses build failures, ambiguous publisher jobs and missing or expired artifacts', async () => {
  for (const change of ['build', 'ambiguous', 'missing', 'expired']) {
    const f = fixture();
    if (change === 'build') f.state.jobs.push({ name: 'Build offline package (aarch64)', conclusion: 'failure' });
    if (change === 'ambiguous') f.state.jobs.push({ ...f.state.jobs[0], id: 8 });
    if (change === 'missing') f.state.artifacts.pop();
    if (change === 'expired') f.state.artifacts[0].expired = true;
    assert.equal((await f.call()).retried, false); assert.equal(f.state.writes.length, 0);
  }
});

test('handles binary ANSI-colored logs from GitHub', async () => {
  const f = fixture(); f.state.log = Buffer.from('\x1b[31m' + f.state.log + '\x1b[0m');
  assert.equal((await f.call()).retried, true);
});


test('does not retry artifact cleanup failures even if an earlier transient error was logged', async () => {
  const f = fixture(); f.state.jobs[0].steps = [{ name: 'Delete temporary GitHub artifacts', conclusion: 'failure' }];
  assert.equal((await f.call()).retried, false); assert.equal(f.state.writes.length, 0);
});
