/** Explicit local exports. No summary, extraction or clipboard access until requested. */
const Exports = (() => {
  const price = row => (row.price
    ? new Intl.NumberFormat(I18n.locale, { style: 'currency', currency: row.price.currency }).format(row.price.amount) : '');
  const rating = row => (row.rating ? `${I18n.number(row.rating.value)} / 5` : '');

  /** A cell that starts like a formula would run in a spreadsheet. */
  const csvCell = value => {
    const text = String(value ?? '');
    return `"${(/^(?:\s*[=+\-@]|[\t\r\n])/.test(text) ? `'${text}` : text).replace(/"/g, '""')}"`;
  };
  const headings = () => [t('Page'), t('Site'), t('Price'), t('Rating'), t('Seen'), t('Link')];
  const cells = row => [row.name, row.site, price(row), rating(row), I18n.dateTime(row.seen), row.url || ''];
  // Excel splits on ; where the decimal mark is a comma.
  const separator = I18n.number(1.5).includes(',') ? ';' : ',';
  const csv = rows => [headings(), ...rows.map(cells)].map(line => line.map(csvCell).join(separator)).join('\r\n');
  const markdown = rows => {
    const line = values => `| ${values.map(value => String(value).replace(/\|/g, '\\|').replace(/\s+/g, ' ')).join(' | ')} |`;
    return [line(headings()), line(headings().map(() => '---')), ...rows.map(row => line(cells(row)))].join('\n');
  };

  function download(text) {
    const link = document.createElement('a');
    // The mark makes Excel read accents correctly.
    link.href = URL.createObjectURL(new Blob(['\ufeff', text], { type: 'text/csv;charset=utf-8' }));
    link.download = 'reseen.csv';
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 10000);
  }

  const _sessionTitle = s => [...new Set((s.apps ? Object.keys(s.apps) : [s.dominant_app]).filter(Boolean).map(I18n.app))].slice(0, 3).join(', ') || t('Work session');

  function _buildMarkdown(sessions, status) {
    const date = I18n.date(Date.now() / 1000, { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' });
    const totalMin = sessions.reduce((s, x) => s + (x.duration_min || 0), 0);
    const count = status?.today_captures ?? 0;

    let md = `# Reseen — ${date}\n\n`;
    md += `${[I18n.duration(totalMin), tn(count, '{n} capture', '{n} captures'), tn(sessions.length, '{n} session', '{n} sessions')].join(' · ')}\n\n`;

    sessions.forEach((s, i) => {
      const start = I18n.time(s.start_ts);
      const end   = I18n.time(s.end_ts);
      const dur   = I18n.duration(s.duration_min || 0);
      const tags  = (s.tags || []).map(tag => t(tag)).join(', ');
      md += `## ${i + 1}. ${_sessionTitle(s)}\n`;
      md += `${start} – ${end} · ${dur}${tags ? ' · ' + tags : ''}\n\n`;
    });

    return md.trim();
  }

  async function copyDay() {
    const [day, status] = await Promise.all([API.getSessions(null, 1), API.getStatus()]);
    if (!day?.sessions || !status) throw new Error();
    await navigator.clipboard.writeText(_buildMarkdown(day.sessions, status));
  }

  async function copyResults({ query, results }) {
    let md = '# ' + t('Reseen search: {query}', { query }) + '\n\n';
    md += tn(results.length, '{n} result', '{n} results') + '\n\n';
    results.forEach((r, i) => {
      md += '## ' + (i + 1) + '. ' + (r.window_title || r.app_name || t('Unknown app')) + '\n';
      md += (r.app_name || t('Unknown app')) + ' · ' + I18n.dateTime(r.timestamp) + '\n\n';
      if (r.url) md += r.url + '\n\n';
      if (r.ocr_text) md += r.ocr_text.slice(0, 300) + (r.ocr_text.length > 300 ? '…' : '') + '\n\n';
    });
    await navigator.clipboard.writeText(md);
  }

  async function pages({ results }, asCSV) {
    const ids = results.slice(0, 200).map(item => item.id);
    const data = await API.request('POST', '/api/comparison', { capture_ids: ids });
    if (!data?.rows?.length) throw new Error();
    if (asCSV) download(csv(data.rows));
    else await navigator.clipboard.writeText(markdown(data.rows));
  }

  const OPEN_ERRORS = {
    place: () => t('Reseen cannot use this place. Choose another folder.'),
    exists: () => t('A file with this name is already there. Choose another name.'),
    busy: () => t('Reseen was busy with this memory. Try again in a moment.'),
    damaged: () => t('This file is damaged, or is not an open memory. Nothing was changed.'),
    newer: () => t('This file was made by a newer version of Reseen. Update Reseen, then try again. Nothing was changed.'),
    'no-room': () => t('There is not enough room on the disk. Free some space, then try again.'),
  };
  /** One sentence for what the main process did with an open file; none when the person gave up. */
  function told(answer) {
    if (answer?.canceled) return '';
    if (!answer || answer.error) return (OPEN_ERRORS[answer?.error] || (() => t('It did not work. Try again.')))();
    const count = tn(answer.result.observations, '{n} capture', '{n} captures');
    return answer.saved ? t('Saved: {name}, {count}. This file is not encrypted.', { name: answer.saved, count }) : t('Brought in: {count}.', { count });
  }

  const menu = () => document.getElementById('exports');
  function close() {
    if (!menu()?.open) return false;
    menu().open = false;
    menu().querySelector('summary')?.focus();
    return true;
  }

  function init() {
    const actions = {
      'export-day': copyDay,
      'export-search': copyResults,
      'export-pages': selection => pages(selection, false),
      'export-csv': selection => pages(selection, true),
    };
    const getSelection = () => document.getElementById('view-search').classList.contains('active') && Search.selection();
    menu().addEventListener('toggle', () => {
      if (!menu().open) return;
      const selection = getSelection();
      for (const id of Object.keys(actions)) {
        document.getElementById(id).hidden = id !== 'export-day' && !selection;
      }
    });
    document.addEventListener('click', event => {
      if (menu().open && !menu().contains(event.target)) menu().open = false;
    });
    let timer;
    const status = document.getElementById('export-status');
    const say = (text, time) => {
      status.textContent = text;
      clearTimeout(timer);
      timer = setTimeout(() => { status.textContent = ''; }, time);
    };
    globalThis.omni?.on?.('open-memory-progress', percent => say(t('Working on the open file: {n} %', { n: percent }), 12000));
    for (const [id, act] of [['open-save', () => window.omni.saveOpenMemory(null)], ['open-bring', () => window.omni.bringOpenMemory()]]) {
      document.getElementById(id).addEventListener('click', async event => {
        const button = event.currentTarget || document.getElementById(id);
        close();
        button.disabled = true;
        say(told(await act().catch(() => null)), 12000);
        button.disabled = false;
      });
    }
    for (const [id, action] of Object.entries(actions)) {
      document.getElementById(id).addEventListener('click', async () => {
        close();
        try {
          await action(getSelection());
          say(id === 'export-csv' ? t('Saved') : t('Copied'), 4000);
        } catch (_) {
          say(t('Export failed. Try again.'), 4000);
        }
      });
    }
  }

  return { init, close, csv, markdown, told };
})();
