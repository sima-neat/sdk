const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const path = require('node:path');
const {test} = require('node:test');
const settingsPath = path.resolve(__dirname, '../site-settings.cjs');
function settings(channel) {
  return JSON.parse(execFileSync(process.execPath,
    ['-e', `console.log(JSON.stringify(require(${JSON.stringify(settingsPath)})))`],
    {env: {...process.env, DOCS_CHANNEL: channel}, encoding: 'utf8'}));
}
test('production stays on the released SDK documentation domain', () => {
  const site = settings('production');
  assert.equal(site.hostname, 'sdk.neat.sima.ai');
  assert.equal(site.baseUrl, '/');
  assert.equal(site.sourceRef, 'main');
  assert.equal(site.preview, false);
  assert.equal(site.installTarget, 'sdk/pib');
});
test('develop preview stays inside the Vulcan staging prefix', () => {
  const site = settings('preview');
  assert.equal(site.hostname, 'developer-stg.sima.ai');
  assert.equal(site.baseUrl, '/docs/sys-builder/');
  assert.equal(site.sourceRef, 'develop');
  assert.equal(site.preview, true);
  assert.equal(site.installTarget, 'sdk/pib@develop');
});
