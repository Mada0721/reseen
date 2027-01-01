/** A concise, evidence-linked invitation to resume recent work. */
const Resume = (() => {
  const el = () => document.getElementById('resume-card');
  const make = (tag, value = '', cls = '') => {
    const node = document.createElement(tag);
    node.textContent = value;
    if (cls) node.className = cls;
    return node;
  };
  const button = (label, run, cls = 'btn btn-ghost btn-sm') => {
    const node = make('button', label, cls);
    node.type = 'button';
    node.addEventListener('click', run);
    return node;
  };
  const sourceButton = source => button(`${source.title || I18n.app(source.app_name) || `#${source.id}`} · ${I18n.dateTime(source.timestamp)}`,
    () => Detail.show(source.id));

  function showEditor(card, target, note) {
    target.querySelector('.resume-editor')?.remove();
    const editor = document.createElement('div');
    editor.className = 'resume-editor';
    const goal = document.createElement('input');
    goal.placeholder = t('What are you working toward?');
    goal.value = note?.goal || '';
    goal.maxLength = 500;
    goal.setAttribute('aria-label', t('Current goal'));
    const next = document.createElement('input');
    next.placeholder = t('What will you do next?');
    next.value = note?.next_step || '';
    next.maxLength = 500;
    next.setAttribute('aria-label', t('Next step'));
    const more = document.createElement('details');
    more.append(make('summary', t('State and blocker')));
    const state = document.createElement('select');
    for (const [value, label] of [
      ['in_progress', t('In progress')], ['blocked', t('Blocked')],
      ['waiting', t('Waiting')], ['done', t('Done')],
    ]) {
      const option = make('option', label);
      option.value = value;
      state.append(option);
    }
    state.value = note?.state || 'in_progress';
    state.setAttribute('aria-label', t('Work state'));
    const blocker = document.createElement('input');
    blocker.placeholder = t('What is blocking you?');
    blocker.value = note?.blocker || '';
    blocker.maxLength = 500;
    blocker.setAttribute('aria-label', t('Blocker'));
    more.append(state, blocker);
    const save = make('button', t('Save my note'), 'btn btn-ghost btn-sm');
    const feedback = make('p', '', 'text-muted text-small');
    save.addEventListener('click', async () => {
      save.disabled = true;
      const result = await API.request('PUT', '/api/sessions/resume', {
        source_id: note?.source_id || card.sources[0].id,
        expected_version: note?.version || 0,
        goal: goal.value, next_step: next.value,
        state: state.value, blocker: blocker.value,
      });
      if (result) render(result.card);
      else {
        feedback.textContent = t('Could not save. Try again.');
        save.disabled = false;
      }
    });
    editor.append(goal, next, more, save, feedback,
      make('p', t('This note is kept with its source, and deleted with it.'), 'text-muted text-small'));
    target.append(editor);
  }

  // ── What to reopen ────────────────────────────────────────
  const OPENED = 'reseen.reopened';   // numbers of captures, for this window only
  const opened = () => { try { return new Set(JSON.parse(sessionStorage.getItem(OPENED) || '[]')); } catch (_) { return new Set(); } };
  function remember(id) {
    try { sessionStorage.setItem(OPENED, JSON.stringify([...opened().add(id)].slice(-200))); } catch (_) { /* only for this time */ }
  }

  const openPages = pages => (pages.length ? API.request('POST', '/api/sessions/resume/open', { capture_ids: pages.map(page => page.capture_id) })
    : Promise.resolve({ open: {}, unread: 0 }));

  /** Shows each page and file with what is known of it now. Nothing opens here. */
  async function preview(card, panel) {
    panel.replaceChildren(make('p', t('Checking what is still there and what is already open…'), 'text-muted text-small'));
    const [state, files] = await Promise.all([openPages(card.pages),
      Promise.all(card.files.map(file => window.omni.originalFile(file.capture_id).catch(() => ({}))))]);
    const before = opened();
    const items = [
      ...card.pages.map(page => ({ ...page, note: page.site, page: true })),
      ...card.files.map((file, index) => ({ ...file, note: file.folder, found: files[index] || {} })),
    ];
    panel.replaceChildren(make('h4', t('Choose what to reopen')),
      make('p', t('Nothing opens before you confirm. Programs and commands are never started.'), 'text-muted text-small'));
    const recent = card.end_ts - 1800;
    let ready = 3;     // chosen in advance: the last ones only, never a wall of tabs
    for (const item of items) {
      const row = make('label', '', 'resume-item');
      item.box = make('input');
      item.box.type = 'checkbox';
      item.status = make('span', '', 'text-muted text-small');
      const name = make('span', item.title);
      name.append(make('small', item.note ? ` · ${item.note}` : ''));
      row.append(item.box, name, item.status);
      panel.append(row);
      if (item.page) {
        const open = state?.open?.[item.capture_id];
        item.ready = open !== 'address';
        item.status.textContent = open === 'address' ? t('Already open') : open ? t('A tab with this title is already open') : '';
        item.box.checked = !open && item.seen >= recent;
      } else {
        const { state: place = '', opens } = item.found;
        item.ready = ['same', 'changed'].includes(place);
        item.show = !opens;
        item.status.textContent = { same: '', changed: t('The file has changed since this copy.'),
          other: t('Another file, or a newer version, is now at its saved place.'), missing: t('The file was moved or deleted.'),
        }[place] ?? t('Not available: its folder is no longer followed.');
        if (item.ready && item.show) item.status.textContent = `${item.status.textContent} ${t('It will be shown in its folder.')}`.trim();
        item.box.checked = item.ready && item.seen >= recent;
      }
      item.box.checked = item.box.checked && ready > 0;
      ready -= item.box.checked;
      item.box.disabled = !item.ready;
      if (before.has(item.capture_id)) {
        item.box.checked = false;
        item.status.textContent = item.status.textContent || t('Opened a moment ago');
      }
    }
    if (!state || state.unread) panel.append(make('p', t('Some browser tabs could not be checked: a page may already be open.'), 'text-muted text-small'));
    const status = make('p', '', 'text-muted text-small');
    status.setAttribute('role', 'status');
    const actions = make('div', '', 'resume-actions');
    let stopped = false, running = false;
    const go = button(t('Reopen the selection'), async () => {
      if (running) return;
      const chosen = items.filter(item => item.ready && item.box.checked);
      if (!chosen.length) { status.textContent = t('Nothing is selected.'); return; }
      running = true;
      stopped = false;
      go.disabled = true;
      cancel.hidden = false;
      let done = 0;
      try {
        // Opened by hand while the person was choosing.
        const now = await openPages(chosen.filter(item => item.page));
        for (const item of chosen) {
          if (stopped) break;
          if (item.page && now?.open?.[item.capture_id] === 'address') {
            item.status.textContent = t('Already open');
            item.box.checked = false;
            continue;
          }
          const ok = item.page ? await window.omni.openUrl(item.url).then(answer => answer !== false, () => false)
            : await window.omni.originalFile(item.capture_id, item.show ? 'show' : 'open')
              .then(found => (item.show ? ['same', 'changed'].includes(found?.state) : found?.opened === true), () => false);
          item.status.textContent = ok ? t('Opened') : t('Could not be opened.');
          if (!ok) continue;
          remember(item.capture_id);
          item.box.checked = false;    // once: trying again opens only what is left
          done += 1;
        }
      } finally {
        running = false;
        go.disabled = false;
        cancel.hidden = true;
      }
      const left = chosen.filter(item => item.box.checked).length;
      status.textContent = [tn(done, '{n} opened.', '{n} opened.'), left ? tn(left, '{n} not opened.', '{n} not opened.') : ''].filter(Boolean).join(' ');
    }, 'btn btn-primary btn-sm');
    const cancel = button(t('Stop'), () => { stopped = true; });
    cancel.hidden = true;
    actions.append(go, cancel);
    panel.append(actions, status);
  }

  // ── The card ──────────────────────────────────────────────
  function render(card, unavailable = false) {
    const target = el();
    if (!target) return;
    target.replaceChildren();
    if (!card) {
      target.append(make('h3', t('My last pages and files')));
      target.append(make('p', unavailable ? t('Recent activity is unavailable right now.') :
        t('Nothing to reopen yet.'), 'text-muted text-small'));
      return;
    }
    target.append(make('h3', t('Your last session')));
    target.append(make('p', `${t('From {from} to {to}', { from: I18n.dateTime(card.start_ts), to: I18n.dateTime(card.end_ts) })} · ${
      tn(card.capture_count, '{n} saved moment', '{n} saved moments')}`, 'text-secondary'));
    const note = card.user_note;
    if (note) {
      target.append(make('p', note.earlier ? t('Your note from an earlier session, {when}', { when: I18n.dateTime(note.updated_at) })
        : t('Your note, {when}', { when: I18n.dateTime(note.updated_at) }), 'text-muted text-small'));
      if (note.goal) target.append(make('p', t('Your goal: {text}', { text: note.goal })));
      target.append(make('p', t('State: {text}', { text: t({ in_progress: 'In progress', blocked: 'Blocked', waiting: 'Waiting', done: 'Done' }[note.state] || note.state) })));
      if (note.blocker) target.append(make('p', t('Blocker: {text}', { text: note.blocker })));
      if (note.next_step) target.append(make('p', t('Your next step: {text}', { text: note.next_step })));
    }
    const actions = make('div', '', 'resume-actions');
    if (note) actions.append(button(t('Edit my note'), () => showEditor(card, target, note)));
    if (!note || note.earlier) actions.append(button(t('Add a note to this session'), () => showEditor(card, target, null)));
    const panel = make('div', '', 'resume-reopen');
    const some = card.pages.length + card.files.length;
    target.append(panel);
    if (some) preview(card, panel);      // what the person came for: no other button to find
    if (!some) target.append(make('p', t('No page address or followed file was saved in this session.'), 'text-muted text-small'));
    // What is already listed above is not repeated.
    const listed = new Set([...card.pages, ...card.files].map(item => item.capture_id));
    const others = card.sources.filter(source => !listed.has(source.id));
    const sources = make('div', '', 'resume-sources');
    sources.hidden = !others.length && !note?.earlier;
    sources.append(make('span', t('Also in this session'), 'text-muted text-small'), ...others.map(sourceButton));
    if (note?.earlier) sources.append(sourceButton(note.source));
    target.append(sources, actions);
  }

  async function load() {
    const result = await API.request('GET', '/api/sessions/resume');
    render(result?.card || null, !result);
  }
  return { load, render };
})();
