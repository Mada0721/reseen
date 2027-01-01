/** Human review for evidence-backed memory proposals. */
const MemoryReview = (() => {
  const $ = id => document.getElementById(id);
  const CERTAINTY = { inferred: 'Inferred from sources', observed: 'Directly stated in sources', user_confirmed: 'Confirmed by me' };

  function text(tag, value, className = '') {
    const element = document.createElement(tag);
    element.textContent = value;
    if (className) element.className = className;
    return element;
  }

  function sourceList(sources) {
    const list = document.createElement('div');
    list.className = 'memory-sources';
    for (const source of sources || []) {
      const button = text('button',
        `#${source.id} · ${source.window_title || source.app_name || source.source || t('Source')}`,
        'btn btn-ghost btn-sm');
      button.addEventListener('click', () => window.omni.send('open-overlay-with-detail', source.id));
      list.append(button);
      if (source.quote) list.append(text('blockquote', source.quote, 'memory-quote'));
    }
    return list;
  }

  async function showEditor(card, item) {
    const detail = await API.request('GET', `/api/memory/${item.id}`);
    if (!detail) return;
    const editor = document.createElement('div');
    editor.className = 'memory-editor';
    const title = document.createElement('input');
    title.value = detail.title;
    title.maxLength = 200;
    title.setAttribute('aria-label', t('Memory title'));
    const body = document.createElement('textarea');
    body.value = detail.body;
    body.maxLength = 4000;
    body.setAttribute('aria-label', t('Memory content'));
    const reason = document.createElement('input');
    reason.maxLength = 500;
    reason.placeholder = t('Reason for this change');
    reason.setAttribute('aria-label', t('Reason for this change'));
    const status = document.createElement('select');
    for (const value of ['active', 'retracted']) {
      const option = text('option', t(value));
      option.value = value;
      status.append(option);
    }
    status.value = detail.status;
    const certainty = document.createElement('select');
    for (const [value, label] of Object.entries(CERTAINTY)) {
      const option = text('option', t(label));
      option.value = value;
      certainty.append(option);
    }
    certainty.value = detail.certainty || 'inferred';
    certainty.setAttribute('aria-label', t('Evidence status'));
    const save = text('button', t('Save revision'), 'btn btn-ghost btn-sm');
    const feedback = text('div', '', 'setting-desc');
    save.addEventListener('click', async () => {
      if (!title.value.trim() || !body.value.trim() || !reason.value.trim()) {
        feedback.textContent = t('Title, content, and reason are required.');
        return;
      }
      save.disabled = true;
      const result = await API.request('PATCH', `/api/memory/${item.id}`, {
        expected_version: detail.version, title: title.value, body: body.value,
        status: status.value, certainty: certainty.value, reason: reason.value,
      });
      if (result) refresh();
      else {
        feedback.textContent = t('Could not save. Refresh the page and try again.');
        save.disabled = false;
      }
    });
    editor.append(title, body, status, certainty, reason, save, feedback);
    if (detail.status === 'active') {
      const evidence = document.createElement('details');
      evidence.append(text('summary', t('Repair supporting evidence')));
      evidence.append(text('p', t('Keep at least one source. A quote must match text in its capture exactly.'), 'setting-desc'));
      const rows = [];
      for (const source of detail.sources) {
        const row = document.createElement('div');
        row.className = 'memory-sources';
        const keep = document.createElement('input');
        keep.type = 'checkbox';
        keep.checked = true;
        keep.setAttribute('aria-label', t('Keep capture {id}', { id: source.id }));
        const quote = document.createElement('input');
        quote.value = source.quote || '';
        quote.maxLength = 500;
        quote.placeholder = t('Exact quote (optional)');
        quote.setAttribute('aria-label', t('Quote from capture {id}', { id: source.id }));
        row.append(keep, text('span', `${t('Capture')} #${source.id}`), quote);
        evidence.append(row);
        rows.push({ id: source.id, keep, quote });
      }
      const newId = document.createElement('input');
      newId.type = 'number';
      newId.min = '1';
      newId.step = '1';
      newId.placeholder = t('Add capture ID');
      newId.setAttribute('aria-label', t('Add supporting capture ID'));
      const newQuote = document.createElement('input');
      newQuote.maxLength = 500;
      newQuote.placeholder = t('Exact quote from new capture (optional)');
      newQuote.setAttribute('aria-label', t('Quote from new capture'));
      const saveEvidence = text('button', t('Save evidence change'), 'btn btn-ghost btn-sm');
      saveEvidence.addEventListener('click', async () => {
        const ids = rows.filter(row => row.keep.checked).map(row => row.id);
        const quotes = Object.fromEntries(rows.filter(row => row.keep.checked)
          .map(row => [row.id, row.quote.value.trim()]));
        if (newId.value.trim()) {
          const id = Number(newId.value);
          if (!Number.isSafeInteger(id) || id < 1 || ids.includes(id)) {
            feedback.textContent = t('Enter a distinct positive capture ID.');
            return;
          }
          ids.push(id);
          quotes[id] = newQuote.value.trim();
        }
        if (!ids.length || !reason.value.trim()) {
          feedback.textContent = t('Keep a source and explain the evidence change.');
          return;
        }
        saveEvidence.disabled = true;
        const result = await API.request('PATCH', `/api/memory/${item.id}/evidence`, {
          expected_version: detail.version, source_ids: ids,
          source_quotes: quotes, reason: reason.value,
        });
        if (result) refresh();
        else {
          feedback.textContent = t('Could not change evidence. Check capture IDs and exact quotes, then refresh if the memory changed.');
          saveEvidence.disabled = false;
        }
      });
      evidence.append(newId, newQuote, saveEvidence);
      editor.append(evidence);
    }
    const history = document.createElement('details');
    history.append(text('summary', tn(detail.revisions.length, 'History ({n} version)', 'History ({n} versions)')));
    for (const revision of detail.revisions) {
      history.append(text('p', `v${revision.version} · ${t(revision.status)} · ${t(CERTAINTY[revision.certainty] || revision.certainty)} · ${revision.reason}`));
      history.append(text('p', `${revision.title}: ${revision.body}`));
      if (revision.evidence_count === null) {
        history.append(text('p', t('Evidence for this older version was not recorded.'), 'setting-desc'));
      } else {
        history.append(sourceList(revision.evidence_sources));
        if (revision.evidence_sources.length < revision.evidence_count) {
          history.append(text('p', t('Some historical sources were deleted.'), 'setting-desc'));
        }
      }
    }
    editor.append(history);
    card.querySelector('.memory-editor')?.remove();
    card.append(editor);
  }

  async function refresh() {
    const query = $('memory-search-query')?.value.trim() || '';
    const params = new URLSearchParams({ include_retracted: 'true', q: query });
    const sourceId = $('memory-search-source')?.value.trim() || '';
    const fromDate = $('memory-search-from')?.value || '';
    const toDate = $('memory-search-to')?.value || '';
    const error = $('memory-search-error');
    if (error) error.textContent = '';
    if (sourceId && (!/^[1-9]\d*$/.test(sourceId) || !Number.isSafeInteger(Number(sourceId)))) {
      if (error) error.textContent = t('Enter a positive capture ID.');
      return;
    }
    if (fromDate && toDate && fromDate > toDate) {
      if (error) error.textContent = t('The start date must be before the end date.');
      return;
    }
    if (sourceId) params.set('source_id', sourceId);
    if (fromDate) params.set('from_ts', String(Math.floor(new Date(`${fromDate}T00:00:00`).getTime() / 1000)));
    if (toDate) {
      const end = new Date(`${toDate}T00:00:00`);
      end.setDate(end.getDate() + 1);
      params.set('to_ts', String(Math.floor(end.getTime() / 1000) - 1));
    }
    const [pending, changes, approved, audit] = await Promise.all([
      API.request('GET', '/api/memory/proposals?state=pending'),
      API.request('GET', '/api/memory/change-proposals?state=pending'),
      API.request('GET', `/api/memory?${params.toString()}`),
      API.request('GET', '/api/memory/review-audit'),
    ]);
    const proposals = $('memory-proposals');
    const memories = $('approved-memories');
    const review = $('memory-review-audit');
    if (!proposals || !memories || !review) return;
    proposals.replaceChildren();
    memories.replaceChildren();
    review.replaceChildren();

    if (!audit) review.append(text('p', t('Review signals unavailable.')));
    else if (!audit.items.length) review.append(text('p', t('No memories need review.'), 'setting-desc'));
    else {
      const labels = {
        missing_evidence: t('No source left'),
        private_evidence: t('A source is now private'),
        quote_changed: t('A quoted passage no longer matches its source'),
        old_evidence: t('The newest source is more than {n} days old', { n: audit.stale_after_days }),
      };
      for (const item of audit.items) {
        const card = document.createElement('div');
        card.className = 'memory-review-card';
        card.append(text('strong', `${t(item.kind)} · ${item.title}`));
        card.append(text('p', item.signals.map(signal => labels[signal] || signal).join(' · '), 'setting-desc'));
        const edit = text('button', t('Review / history'), 'btn btn-ghost btn-sm');
        edit.addEventListener('click', () => showEditor(card, { id: item.memory_id }));
        card.append(edit);
        review.append(card);
      }
      if (audit.truncated) review.append(text('p', t('Showing the newest 500 memories. Older memories were not checked.'), 'setting-desc'));
    }

    if (!pending || !changes) proposals.append(text('p', t('Proposals unavailable.')));
    else if (!pending.proposals.length && !changes.proposals.length) proposals.append(text('p', t('No proposals awaiting review.'), 'setting-desc'));
    else for (const item of pending.proposals) {
      const card = document.createElement('div');
      card.className = 'memory-review-card';
      card.append(text('strong', `${t(item.kind)} · ${item.title}`));
      card.append(text('p', item.body));
      card.append(sourceList(item.sources));
      const decisionFeedback = text('div', '', 'setting-desc');
      for (const [action, label] of [['accept', 'Accept'], ['reject', 'Reject']]) {
        const button = text('button', t(label), 'btn btn-ghost btn-sm');
        button.addEventListener('click', async () => {
          button.disabled = true;
          const result = await API.request('POST', `/api/memory/proposals/${item.id}/${action}`);
          if (result) refresh();
          else {
            decisionFeedback.textContent = t('Could not review this proposal. Its source or quote may have changed; inspect the captures and try again.');
            button.disabled = false;
          }
        });
        card.append(button);
      }
      card.append(decisionFeedback);
      proposals.append(card);
    }

    if (changes) for (const item of changes.proposals) {
      const card = document.createElement('div');
      card.className = 'memory-review-card';
      card.append(text('strong', `${item.action === 'retract' ? t('Withdraw') : t('Correct')} · ${t(item.memory?.kind || 'memory')} · #${item.memory_id}`));
      card.append(text('p', t('Now: {text}', { text: [item.memory?.title || t('deleted'), item.memory?.body].filter(Boolean).join('. ') }), 'setting-desc'));
      card.append(text('p', t('Proposed: {text}', { text: `${item.title}. ${item.body}` })));
      card.append(text('p', t('Reason: {text}', { text: item.reason }), 'setting-desc'));
      if (item.memory?.sources) card.append(sourceList(item.memory.sources));
      if (item.memory?.version !== item.base_version) card.append(text('p', t('Memory has changed since this proposal. Reject it and request a new proposal.'), 'setting-desc'));
      const feedback = text('div', '', 'setting-desc');
      for (const [action, label] of [['accept', 'Accept'], ['reject', 'Reject']]) {
        const button = text('button', t(label), 'btn btn-ghost btn-sm');
        if (action === 'accept' && item.memory?.version !== item.base_version) button.disabled = true;
        button.addEventListener('click', async () => {
          button.disabled = true;
          const result = await API.request('POST', `/api/memory/change-proposals/${item.id}/${action}`);
          if (result) refresh();
          else {
            feedback.textContent = t('Could not review this change. Refresh the memory and its evidence.');
            button.disabled = false;
          }
        });
        card.append(button);
      }
      card.append(feedback);
      proposals.append(card);
    }

    if (!approved) memories.append(text('p', t('Memories unavailable.')));
    else if (!approved.memories.length) memories.append(text('p', query ? t('No memory matches your search.') : t('No approved memory yet.'), 'setting-desc'));
    else for (const item of approved.memories) {
      const card = document.createElement('div');
      card.className = 'memory-review-card';
      card.append(text('strong', [t(item.kind), item.title, t(CERTAINTY[item.certainty] || 'Inferred from sources'), item.status === 'retracted' && t('retracted')].filter(Boolean).join(' · ')));
      card.append(text('p', item.body));
      card.append(sourceList(item.sources));
      const edit = text('button', t('Edit / history'), 'btn btn-ghost btn-sm');
      edit.addEventListener('click', () => showEditor(card, item));
      card.append(edit);
      memories.append(card);
    }
  }

  document.querySelector('[data-section="memory"]')?.addEventListener('click', refresh);
  $('memory-search-button')?.addEventListener('click', refresh);
  $('memory-search-query')?.addEventListener('keydown', event => {
    if (event.key === 'Enter') refresh();
  });
  return { refresh };
})();
