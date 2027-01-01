/**
 * Reseen — Visual search settings
 * One button covers install, cancel, enable and disable. Nothing downloads before a click.
 */
(function visualSearch() {
  const button = document.getElementById('btn-visual');
  const text = document.getElementById('visual-status');
  const bar = document.getElementById('visual-progress');
  if (!button) return;

  const MB = 1024 * 1024;
  let action = null;
  let timer = null;
  let busy = false;

  /** Pure description of the card for one status answer. */
  function view(status) {
    if (!status) return { text: t('Reseen is not responding.'), label: t('Try again'), action: 'refresh' };
    const { ready, download } = status.model;
    if (!ready && download.state === 'downloading') {
      const done = download.downloaded_bytes, total = download.total_bytes;
      return { text: t('Downloading: {done} of {total} MB', { done: Math.round(done / MB), total: Math.round(total / MB) }),
        label: t('Cancel'), action: 'cancel', progress: done / total, poll: 1000 };
    }
    if (!ready) {
      const error = download.state === 'error' ? `${download.error} ` : '';
      return { text: error + t('The model ({size} MB) is downloaded once from Hugging Face. Your pictures stay on this computer.', { size: Math.round(download.total_bytes / MB) }),
        label: error ? t('Try again') : t('Install and turn on'), action: 'install' };
    }
    if (!status.enabled) return { text: t('The model is installed. Image search is off.'), label: t('Turn on'), action: 'enable' };
    const count = tn(status.indexed, '{n} picture ready.', '{n} pictures ready.');
    const left = status.pending ? ` ${tn(status.pending, '{n} left.', '{n} left.')}` : '';
    return { text: `${status.message} ${count}${left}`,
      label: t('Turn off'), action: 'disable', poll: 5000 };
  }

  async function refresh() {
    clearTimeout(timer);
    const next = view(await API.request('GET', '/api/visual/status'));
    if (busy) return;
    action = next.action;
    text.textContent = next.text;
    button.textContent = next.label;
    button.disabled = false;
    bar.hidden = next.progress === undefined;
    bar.value = next.progress || 0;
    if (next.poll) timer = setTimeout(refresh, next.poll);
  }

  button.addEventListener('click', async () => {
    const chosen = action;
    busy = button.disabled = true;
    if (chosen === 'install' || chosen === 'enable') {
      const saved = await API.updateSettings({ visual_search_enabled: true });
      if (saved && chosen === 'install') await API.request('POST', '/api/visual/model', { action: 'download' });
    } else if (chosen === 'disable') await API.updateSettings({ visual_search_enabled: false });
    else if (chosen === 'cancel') {
      await API.request('POST', '/api/visual/model', { action: 'cancel' });
      await API.updateSettings({ visual_search_enabled: false });
    }
    busy = false;
    refresh();
  });

  refresh();
})();
