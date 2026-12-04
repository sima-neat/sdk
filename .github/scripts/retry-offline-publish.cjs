'use strict';

const WORKFLOW_PATH = '.github/workflows/offline-sdk-bundle.yml';
const PUBLISH_JOB = 'Publish offline SDK package to Vulcan / Publish Vulcan artifacts';
const MAX_ATTEMPTS = 3; // Original execution plus at most two automatic retries.
const ARTIFACTS = ['sdk-offline-package-x86_64', 'sdk-offline-package-aarch64'];
const TRANSIENT_UPLOAD = /upload failed:[^\r\n]*An error occurred \((?:InvalidPart|RequestTimeout|InternalError|SlowDown|ServiceUnavailable)\) when calling the (?:CompleteMultipartUpload|UploadPart|PutObject|CreateMultipartUpload)/;

async function retryPublication({ github, context, runId, dryRun = false }) {
  const { owner, repo } = context.repo;
  const repository = `${owner}/${repo}`;
  const id = Number(runId);
  if (!Number.isSafeInteger(id) || id <= 0) throw new Error('A positive workflow run ID is required');
  const params = { owner, repo, run_id: id };
  const { data: run } = await github.request('GET /repos/{owner}/{repo}/actions/runs/{run_id}', params);
  const skip = reason => ({ retried: false, reason, runId: id });
  if (run.path !== WORKFLOW_PATH ||
      run.repository?.full_name !== repository || run.head_repository?.full_name !== repository ||
      !['workflow_run', 'workflow_dispatch'].includes(run.event)) {
    return skip('Not a trusted offline-bundle run');
  }
  if (run.status !== 'completed' || run.conclusion !== 'failure') return skip('Run is no longer a completed failure');
  if (!Number.isInteger(run.run_attempt) || run.run_attempt < 1 || run.run_attempt >= MAX_ATTEMPTS) {
    return skip('Retry limit reached');
  }
  const notifiedAttempt = context.payload.workflow_run?.run_attempt;
  if (notifiedAttempt !== undefined && notifiedAttempt !== run.run_attempt) return skip('Stale completion event');

  const jobs = await github.paginate('GET /repos/{owner}/{repo}/actions/runs/{run_id}/attempts/{attempt_number}/jobs',
    { ...params, attempt_number: run.run_attempt, per_page: 100 });
  const candidates = jobs.filter(job => job.name === PUBLISH_JOB && job.status === 'completed' && job.conclusion === 'failure');
  if (candidates.length !== 1) return skip('No single failed offline publisher job');
  if (jobs.some(job => job.conclusion === 'failure' && job.name !== PUBLISH_JOB)) return skip('Other jobs failed');
  const job = candidates[0];
  const failedSteps = (job.steps || []).filter(step => step.conclusion === 'failure');
  if (failedSteps.some(step => step.name !== 'Publish local artifacts to Vulcan')) return skip('Failure occurred outside the publisher action');
  const { data } = await github.request('GET /repos/{owner}/{repo}/actions/jobs/{job_id}/logs', { owner, repo, job_id: job.id });
  const log = (typeof data === 'string' ? data : Buffer.from(data).toString('utf8'))
    .replace(/\x1b\[[0-?]*[ -/]*[@-~]/g, '');
  if (!TRANSIENT_UPLOAD.test(log)) return skip('Failure is not a recognized transient S3 upload error');

  const artifacts = await github.paginate('GET /repos/{owner}/{repo}/actions/runs/{run_id}/artifacts', { ...params, per_page: 100 });
  if (!ARTIFACTS.every(name => artifacts.some(artifact => artifact.name === name && artifact.expired === false))) {
    return skip('Both retained architecture artifacts are required');
  }
  // Recheck before writing: another recovery event or a human may have rerun it.
  const { data: current } = await github.request('GET /repos/{owner}/{repo}/actions/runs/{run_id}', params);
  if (current.status !== 'completed' || current.conclusion !== 'failure' || current.run_attempt !== run.run_attempt) {
    return skip('Run changed while checking retry eligibility');
  }
  if (!dryRun) {
    await github.request('POST /repos/{owner}/{repo}/actions/jobs/{job_id}/rerun', { owner, repo, job_id: job.id });
  }
  return { retried: !dryRun, eligible: true, reason: dryRun ? 'Dry run: publisher retry is eligible' : 'Requested publisher-only retry',
    runId: id, jobId: job.id, nextAttempt: run.run_attempt + 1 };
}

module.exports = { retryPublication };
