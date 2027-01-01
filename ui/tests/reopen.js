// Used by the Python replay. Render the selected capture and intercept the OS handoff.
const fs = require('node:fs');
const { open } = require('./overlay');
const { safeExternalUrl } = require('../ipc-policy');

async function reopen(captures) {
  const opened = [];
  for (const capture of captures) {
    const { context, node } = open();
    context.API.getCapture = async id => id === capture.id ? capture : null;
    context.API.getCaptureImageUrl = id => '/api/captures/' + id + '/image';
    context.API.getMoments = async () => ({ moments: [] });
    context.window.omni.openUrl = value => opened.push(safeExternalUrl(value));
    context.One.show(capture.id);
    await new Promise(resolve => setImmediate(resolve));
    if (!node('detail-panel').innerHTML.includes('id="detail-open-url"')) throw Error('Missing reopen action');
    if (capture.image_path && !node('detail-panel').innerHTML.includes(
      'src="' + context.API.getCaptureImageUrl(capture.id) + '"')) throw Error('Wrong preview for the reopened item');
    node('detail-open-url').dispatch('click');
  }
  return opened;
}

reopen(JSON.parse(fs.readFileSync(0, 'utf8'))).then(urls => process.stdout.write(JSON.stringify(urls)));
