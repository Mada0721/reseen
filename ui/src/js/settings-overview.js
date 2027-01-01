/** One screen for what Reseen saw today, what it did not, and what it keeps. */
const Overview = (() => {
  const make = (tag, className, value = '') => {
    const node = document.createElement(tag);
    node.className = className;
    node.textContent = value;
    return node;
  };

  function line(name, detail, section) {
    const row = make('div', 'setting-row');
    const info = make('div', 'setting-info');
    info.append(make('div', 'setting-name', name), make('div', 'setting-desc', detail));
    row.append(info);
    if (section) {
      const change = make('button', 'btn btn-ghost btn-sm', t('Change'));
      change.type = 'button';
      change.addEventListener('click', () => showSection(section));
      row.append(change);
    }
    return row;
  }

  /** A cause only when it was recorded. */
  function gap({ from, to, reason }) {
    const cause = { paused: t('paused'), battery: t('low battery'), closed: t('Reseen closed or computer asleep') }[reason];
    return `${I18n.time(from)} – ${I18n.time(to)}${cause ? ` (${cause})` : ''}`;
  }

  function render(data) {
    const body = document.getElementById('overview-body');
    if (!body) return;
    body.replaceChildren();
    if (!data) {
      body.append(make('p', 'setting-desc', t('Settings are unavailable. Check that Reseen is running, then reopen Settings.')));
      return;
    }
    const state = data.capturing ? t('Capturing now') : data.private_mode ? t('Paused: private mode is on') : t('Capture is off');
    body.append(line(state, data.captures
      ? tn(data.captures, '{n} capture today, between {from} and {to}', '{n} captures today, between {from} and {to}',
        { from: I18n.time(data.first), to: I18n.time(data.last) })
      : t('Nothing captured today'), 'capture'));
    if (data.apps.length) {
      body.append(line(t('Seen today'), data.apps.map(app => `${I18n.app(app.name)} (${I18n.number(app.captures)})`).join(', ')));
    }
    if (data.captures) {
      body.append(line(t('Periods without capture'), data.gaps.length
        ? data.gaps.map(gap).join(', ')
        : t('None of 15 minutes or more')));
    }
    body.append(
      line(t('Never captured'), `${tn(data.excluded_apps, '{n} blocked app', '{n} blocked apps')}, ${
        tn(data.excluded_sites, '{n} word blocked in addresses', '{n} words blocked in addresses')}${
        data.dropped ? `. ${tn(data.dropped, '{n} capture refused today: it could have shown a secret', '{n} captures refused today: they could have shown a secret')}` : ''}`, 'privacy'),
      line(t('Space used'), t('{used} MB of {limit} GB', { used: I18n.number(data.storage_mb), limit: I18n.number(data.limit_gb) }), 'storage'),
      line(t('Kept for'), `${data.retention_days ? tn(data.retention_days, '{n} day', '{n} days') : t('No time limit')}. ${
        data.oldest ? t('The oldest capture is from {date}.', { date: I18n.date(data.oldest, { dateStyle: 'medium' }) }) : ''}`, 'storage'));
  }

  const load = async () => render(await API.request('GET', '/api/coverage'));
  document.querySelector('.nav-item[data-section="overview"]')?.addEventListener('click', load);
  return { render, load };
})();
