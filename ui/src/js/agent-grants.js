/** Create and revoke operation-scoped credentials; never persist the plaintext key. */
const AgentGrants = (() => {
  const $ = id => document.getElementById(id);
  const label = (tag, value, cls = '') => {
    const element = document.createElement(tag);
    element.textContent = value;
    if (cls) element.className = cls;
    return element;
  };
  const SCOPES = { 'context.read': 'Search and read captures', 'memory.read': 'Read approved memories',
    'memory.propose': 'Propose memories for review', 'capture.write': 'Save agent-attributed notes' };
  const ACTIONS = {
    search: '{name} searched your captures', recent: '{name} read the list of recent captures', today: '{name} read the summary of the day',
    question: '{name} asked a question', memories: '{name} read your approved memories',
    proposal: '{name} proposed a memory', correction: '{name} proposed a correction', note: '{name} saved a note',
    connection: '{name} connected', other: '{name} made another request',
  };
  const NAMED = 5;              // items of one access shown before "show all"
  const parseIds = value => value.trim() ? value.split(',').map(part => Number(part.trim())) : [];
  const validIds = ids => ids.length <= 100 && ids.every(id => Number.isSafeInteger(id) && id > 0) &&
    new Set(ids).size === ids.length;

  function renderProjects(projects) {
    const list = $('agent-projects');
    const choices = $('agent-project-choices');
    list.replaceChildren();
    choices.replaceChildren();
    if (!projects.length) list.append(label('p', t('No groups yet.')));
    for (const project of projects) {
      const card = label('div', '', 'memory-review-card');
      card.append(label('strong', `${project.name} · ${tn(project.captures.length, '{n} capture', '{n} captures')}`));
      const members = label('div', '', 'setting-desc');
      for (const capture of project.captures) {
        const row = label('div', `#${capture.id} · ${capture.window_title || capture.app_name || t('Capture')}`);
        const remove = label('button', t('Remove'), 'btn btn-danger btn-sm');
        remove.addEventListener('click', async () => {
          remove.disabled = true;
          await API.request('DELETE', `/api/projects/${project.id}/captures/${capture.id}`);
          refresh();
        });
        row.append(remove);
        members.append(row);
      }
      card.append(members);
      const input = document.createElement('input');
      input.placeholder = t('Capture IDs, e.g. 12, 27');
      input.setAttribute('aria-label', t('Add captures to {name}', { name: project.name }));
      const add = label('button', t('Add captures'), 'btn btn-ghost btn-sm');
      add.addEventListener('click', async () => {
        const capture_ids = parseIds(input.value);
        const output = $('agent-project-result');
        output.replaceChildren();
        if (!capture_ids.length || !validIds(capture_ids)) {
          output.append(label('p', t('Enter distinct, positive capture IDs separated by commas.')));
          return;
        }
        const result = await API.request('POST', `/api/projects/${project.id}/captures`, { capture_ids });
        if (result) refresh();
        else output.append(label('p', t('Could not add these captures. Check their IDs and privacy settings.')));
      });
      card.append(input, add);
      const removeProject = label('button', t('Delete the group'), 'btn btn-danger btn-sm');
      removeProject.addEventListener('click', async () => {
        if (!confirm(t('Delete the group “{name}”? Its captures stay in Reseen.', { name: project.name }))) return;
        removeProject.disabled = true;
        await API.request('DELETE', `/api/projects/${project.id}`);
        refresh();
      });
      const share = label('button', t('Save as an open file…'), 'btn btn-ghost btn-sm');
      share.addEventListener('click', async () => {
        share.disabled = true;
        const said = Exports.told(await window.omni.saveOpenMemory(project.id).catch(() => null));
        $('agent-project-result').replaceChildren(...(said ? [label('p', said)] : []));
        share.disabled = false;
      });
      card.append(removeProject, share);
      list.append(card);
      const choice = document.createElement('label');
      const checkbox = document.createElement('input');
      checkbox.type = 'checkbox';
      checkbox.className = 'agent-project';
      checkbox.value = String(project.id);
      choice.append(checkbox, document.createTextNode(` ${project.name}`));
      choices.append(choice);
    }
  }

  async function refresh() {
    const [grants, log, projects] = await Promise.all([
      API.request('GET', '/api/agents'),
      API.request('GET', '/api/agents/access-log?limit=30'),
      API.request('GET', '/api/projects'),
    ]);
    if (projects) renderProjects(projects.projects);
    const grantList = $('agent-grants');
    const accessList = $('agent-access-log');
    grantList.replaceChildren();
    accessList.replaceChildren();
    if (!grants) grantList.append(label('p', t('Keys unavailable.')));
    else if (!grants.agents.length) grantList.append(label('p', t('No agent has access.')));
    else for (const grant of grants.agents) {
      const since = grant.not_before ? ` · ${t('since {date}', { date: I18n.date(grant.not_before) })}` : '';
      const sources = grant.source_types?.length ? ` · ${grant.source_types.map(I18n.source).join(', ')}` : '';
      const selected = grant.source_ids?.length ? ` · ${tn(grant.source_ids.length, '{n} chosen capture', '{n} chosen captures')}` : '';
      const projectLimit = grant.project_ids?.length ? ` · ${tn(grant.project_ids.length, '{n} group', '{n} groups')}` : '';
      const expiry = !grant.expires_at ? '' : grant.expired ? ` · ${t('expired')}`
        : ` · ${t('until {date}', { date: I18n.dateTime(grant.expires_at, { dateStyle: 'short', timeStyle: 'short' }) })}`;
      const card = label('div', '', 'memory-review-card access-card'), said = label('div', '');
      said.append(label('strong', grant.name), label('div', `${grant.scopes.map(scope => t(SCOPES[scope] || scope)).join(', ')}${since}${sources}${selected}${projectLimit}${expiry}${grant.revoked_at ? ` · ${t('access cut')}` : ''}`, 'setting-desc'));
      card.append(said);
      if (!grant.revoked_at && !grant.expired) {
        const revoke = label('button', t('Cut access'), 'btn btn-danger btn-sm');
        revoke.addEventListener('click', async () => {
          revoke.disabled = true;
          if (await API.request('DELETE', `/api/agents/${grant.id}`)) refresh();
          else revoke.disabled = false;
        });
        card.append(revoke);
      }
      grantList.append(card);
    }
    const programs = await API.request('GET', '/api/agents/programs');
    $('agent-programs').replaceChildren(...(programs?.programs || []).map(program => {
      const state = program.allowed ? t('allowed') : t('refused');
      const card = label('div', `${program.name} · ${program.grant_id ? program.key : t('Browser extension')} · ${state}`, 'memory-review-card');
      card.title = program.path;
      const forget = label('button', t('Ask again'), 'btn btn-ghost btn-sm');
      forget.addEventListener('click', async () => {
        forget.disabled = true;
        await API.request('DELETE', `/api/agents/programs/${program.id}`);
        refresh();
      });
      card.append(forget);
      return card;
    }));
    if (!programs?.programs.length) $('agent-programs').append(label('p', t('No program has asked yet.')));
    if (!log) accessList.append(label('p', t('Access log unavailable.')));
    else if (!log.events.length) accessList.append(label('p', t('No agent requests yet.')));
    else {
      accessList.append(...log.events.slice(0, NAMED).map(access));
      const older = log.events.slice(NAMED);
      if (older.length) {
        const all = label('button', t('Show all'), 'btn btn-ghost btn-sm');
        all.addEventListener('click', () => all.replaceWith(...older.map(access)));
        accessList.append(all);
      }
    }
  }

  /** Who, when, what for, and which items. Never what was asked: the service does not keep it. */
  function access(event) {
    const name = event.agent_name || t('An unknown key');
    const parts = [I18n.dateTime(event.occurred_at)];
    if (event.allowed && event.status_code >= 400) parts.push(t('no answer'));
    if (event.given) parts.push(tn(event.given, '{n} item received', '{n} items received'));
    const row = label('div', '', 'memory-review-card');
    row.append(label('strong', t(event.allowed ? ACTIONS[event.action] || ACTIONS.other : '{name} was refused', { name })), label('div', parts.join(' · '), 'setting-desc'));
    const items = event.items || [];
    const list = label('ul', '', 'setting-desc');
    const show = shown => list.replaceChildren(...shown.map(item => label('li', item.title || t('Capture'))));
    show(items.slice(0, NAMED));
    if (items.length) row.append(list);
    const gone = (event.given || 0) - items.length;
    if (gone > 0) row.append(label('p', tn(gone, '{n} item deleted or hidden since', '{n} items deleted or hidden since')));
    if (items.length > NAMED) {
      const all = label('button', t('Show all'), 'btn btn-ghost btn-sm');
      all.addEventListener('click', () => { show(items); all.hidden = true; });
      row.append(all);
    }
    return row;
  }

  /** The limits on screen, the same for a preview and for a key. Says what is wrong instead when something is. */
  function limits(output) {
    const checked = name => [...document.querySelectorAll(`.${name}:checked`)].map(input => input.value);
    const scopes = checked('agent-scope');
    const source_types = checked('agent-source');
    const project_ids = checked('agent-project').map(Number);
    const source_ids = parseIds($('agent-source-ids').value.trim());
    const date = $('agent-not-before').value;
    const wrong = !scopes.length ? t('Select at least one permission.')
      : !validIds(source_ids) ? t('Enter distinct, positive capture IDs separated by commas.')
      : scopes.includes('capture.write') && (source_ids.length || project_ids.length) ? t('Create a separate writing key without capture or group restrictions.')
      : scopes.includes('capture.write') && source_types.length && !source_types.includes('agent_note') ? t('Select Agent notes among the source types for a writing key.')
      : '';
    if (wrong) { output.replaceChildren(label('p', wrong)); return null; }
    return { scopes, source_types, project_ids, source_ids, seconds: Number($('agent-duration').value) || null,
      not_before: date ? Math.floor(new Date(`${date}T00:00:00`).getTime() / 1000) : null };
  }

  const seen = item => [item.title || item.app_name || t('Capture'), I18n.dateTime(item.timestamp), item.url].filter(Boolean).join(' · ');

  /** Read by the service with the same rules as for an agent. Creates nothing. */
  async function preview() {
    const output = $('agent-preview');
    output.replaceChildren();
    const chosen = limits(output);
    if (!chosen) return;
    const query = $('agent-preview-query').value.trim();
    const found = await API.request('POST', '/api/agents/preview', { ...chosen, query });
    if (!found) { output.append(label('p', t('Preview unavailable. Check the limits, then try again.'))); return; }
    output.append(label('p', `${tn(found.total, 'It can search the text of {n} capture.', 'It can search the text of {n} captures.')} ${tn(found.memories.length, 'It can read {n} approved memory.', 'It can read {n} approved memories.')}`));
    if (found.search) {
      output.append(label('p', tn(found.search.memories.length, 'For these words it would receive {n} item:', 'For these words it would receive {n} items:')));
      for (const item of found.search.memories) {
        const card = label('div', seen(item), 'memory-review-card');
        card.append(label('p', item.excerpt));
        output.append(card);
      }
      return;
    }
    const list = label('ul', '', 'setting-desc');
    const add = page => list.append(...page.captures.map(item => label('li', seen(item))));
    add(found);
    list.append(...found.memories.map(memory => label('li', `${t('Memory')} · ${memory.title}`)));
    output.append(list);
    let cursor = found.next_cursor;
    if (!cursor) return;
    const more = label('button', t('Show more'), 'btn btn-ghost btn-sm');
    more.addEventListener('click', async () => {
      more.disabled = true;
      const page = await API.request('POST', '/api/agents/preview', { ...chosen, cursor });
      if (page) { add(page); cursor = page.next_cursor; }
      more.disabled = false;
      more.hidden = !cursor;
    });
    output.append(more);
  }

  $('agent-project-create')?.addEventListener('click', async () => {
    const name = $('agent-project-name').value.trim();
    const output = $('agent-project-result');
    output.replaceChildren();
    if (!name) { output.append(label('p', t('Enter a group name.'))); return; }
    const result = await API.request('POST', '/api/projects', { name });
    if (result) { $('agent-project-name').value = ''; refresh(); }
    else output.append(label('p', t('Could not create this group. The name may already exist.')));
  });

  $('agent-create')?.addEventListener('click', async () => {
    const name = $('agent-name').value.trim();
    const output = $('agent-key-result');
    output.replaceChildren();
    if (!name) {
      output.append(label('p', t('Enter a name for this agent.')));
      return;
    }
    const chosen = limits(output);
    if (!chosen) return;
    const result = await API.request('POST', '/api/agents', { name, ...chosen });
    if (!result) {
      output.append(label('p', t('Key creation failed.')));
      return;
    }
    output.append(label('p', t('Copy this key now. It will not be displayed again.')));
    const key = document.createElement('input');
    key.readOnly = true;
    key.value = result.token;
    key.setAttribute('aria-label', t('New agent API key'));
    output.append(key);
    key.select();
    refresh();
  });

  $('agent-preview-show')?.addEventListener('click', preview);

  for (const page of ['agents', 'mcp']) document.querySelector(`[data-section="${page}"]`)?.addEventListener('click', refresh);
  document.querySelectorAll('.nav-item:not([data-section="agents"])').forEach(button => {
    button.addEventListener('click', () => $('agent-key-result')?.replaceChildren());
  });
  return { refresh };
})();
