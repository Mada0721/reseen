// Renders each capture in the real details panel and presses its open button.
// The address is intercepted where Windows would receive it. null: nothing to open.
const fs = require('node:fs');
const { open } = require('../../../ui/tests/overlay');
const { safeExternalUrl } = require('../../../ui/ipc-policy');

(async () => {
  const results = [];
  for (const capture of JSON.parse(fs.readFileSync(0, 'utf8'))) {
    let url = null;
    const started = performance.now();
    try {
      const { context, node } = open();
      Object.assign(context.API, { getCapture: async () => capture, getMoments: async () => ({ moments: [] }),
        getCaptureImageUrl: id => '/api/captures/' + id + '/image' });
      context.window.omni.openUrl = value => { url = safeExternalUrl(value); };
      context.One.show(capture.id);
      await new Promise(resolve => setImmediate(resolve));
      if (node('detail-panel').innerHTML.includes('id="detail-open-url"')) node('detail-open-url').dispatch('click');
    } catch (error) { url = null; }
    results.push({ url, ms: performance.now() - started });
  }
  process.stdout.write(JSON.stringify(results));
})();
