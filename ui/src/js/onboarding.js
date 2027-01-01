/**
 * Reseen — First minute
 * One question, then its proof: the screen is remembered after an explicit click, the first capture
 * is shown, and one word of it is searched. All of it happens in this window.
 */
const Onboarding = (() => {
  const KEY = 'reseen.onboarding';
  const PATIENCE = 12000;   // a first capture takes a few seconds; after that, say what to do
  let status = null;
  let retention = null;     // days, 0 when nothing is deleted, null until the service says it
  let proof = null;         // the first capture shown, kept so that nothing moves under the pointer
  let looking = false;
  let late = false;
  let lateTimer = null;
  let refused = '';

  function read() {
    try { return JSON.parse(localStorage.getItem(KEY) || localStorage.getItem('omnimind.onboarding')) || {}; } catch (_) { return {}; }
  }

  function mark(step) {
    const state = read();
    if (state[step]) return;
    try { localStorage.setItem(KEY, JSON.stringify({ ...state, [step]: true })); } catch (_) {}
    render();
  }

  function stage() {
    const state = read();
    if (!status || state.dismissed) return '';
    const captures = status.total_captures > 0;
    // A memory older than this welcome needs no proof.
    if (!state.searched && !(captures && !state.began)) {
      if (status.can_read === false && !proof) return 'unreadable';
      if (!status.capture_enabled && !captures) return retention === null ? '' : 'ask';   // never a half promise
      if (proof) return 'proof';
      if (status.private_mode) return 'private';
      if (status.capture_enabled) return 'wait';
    }
    return state.agent ? '' : 'agent';
  }

  /** A word the person will recognise: one of the title that is also in the text, else the longest. */
  function wordFrom(capture) {
    const words = text => String(text || '').match(/(?<![\p{L}\p{N}_])\p{L}{5,16}(?![\p{L}\p{N}_])/gu) || [];
    const fold = word => word.toLowerCase();
    const app = fold(I18n.app(capture.app_name));
    const title = new Set(words(capture.window_title).map(fold).filter(word => !app.includes(word)));
    const page = words(capture.ocr_text);
    return page.find(word => title.has(fold(word))) || page.sort((a, b) => b.length - a.length)[0] || '';
  }

  async function lookForProof() {
    if (looking || proof || !(status?.total_captures > 0) || !['wait', 'private'].includes(stage())) return;
    looking = true;
    const captures = (await API.request('GET', '/api/captures?limit=5'))?.captures || [];
    looking = false;
    const capture = captures.find(wordFrom) || captures[0];
    if (!capture) return;
    proof = { ...capture, word: wordFrom(capture) };
    render();
  }

  async function begin(event) {
    event.target.disabled = true;
    refused = '';
    if (!(await API.updateSettings({ capture_enabled: true }))?.updated) {
      refused = t('Your screen is not remembered yet: Reseen did not answer. Restart it, then try again.');
      render();
      return;
    }
    status = { ...status, capture_enabled: true };
    mark('began');
    window.omni.lookBehind();
  }

  function bringBack() {
    window.omni.openSettings('restore');
  }

  async function leavePrivateMode(event) {
    event.target.disabled = true;
    const result = await API.togglePrivateMode();
    if (result) status = { ...status, private_mode: result.private_mode };
    render();
    if (result && !result.private_mode) window.omni.lookBehind();
  }

  function searchProof() {
    const input = document.getElementById('search-input');
    input.value = proof.word;
    input.dispatchEvent(new Event('input'));
    input.focus();
  }

  const promise = () => {
    const kept = retention
      ? tn(retention, 'Captures are deleted after {n} day.', 'Captures are deleted after {n} days.')
      : t('Captures are kept until you delete them.');
    return [t('Everything stays on this computer.'), kept, t('You can pause at any time from the Reseen icon near the clock.')].join(' ');
  };

  const STAGES = {
    ask: () => ({ title: t('Find again anything you have seen on your screen'), text: promise(), alert: refused,
      action: [t('Remember my screen'), begin], other: [t('I already have a memory'), bringBack] }),
    wait: () => (late
      ? { title: t('Nothing captured yet'), text: t('Click a page or a document: this window stays in view. Private windows and blocked apps are never captured.') }
      : { title: t('Reseen is looking at your screen'), text: t('Your first capture appears here in a few seconds.') }),
    unreadable: () => ({ title: t('Windows cannot read the text of your screen yet'),
      text: t('Reseen needs it to find your pages again and to hide your passwords. Add a language in the Windows settings, or text recognition to yours. Reseen notices it by itself.'),
      action: [t('Open the Windows settings'), () => window.omni.openLanguageSettings()] }),
    private: () => ({ title: t('Private mode is on'), text: t('Nothing is captured until you turn it off.'),
      action: [t('Turn off private mode'), leavePrivateMode] }),
    proof: () => ({ title: t('Here is what Reseen just saw'), capture: proof,
      text: proof.word ? t('Now find it again with one word it contains.') : t('This picture has no text to search. Try a word from another page.'),
      action: proof.word ? [t('Search “{query}”', { query: proof.word }), searchProof] : [t('Search'), () => Search.focus()] }),
    agent: () => ({ title: t('Connect your AI agent'), minor: true,
      text: t('A read-only key you can revoke, for ChatGPT, Claude, Gemini, Copilot, Cursor or any other agent.'),
      action: [t('Prepare the configuration'), () => window.omni.openSettings('mcp')] }),
  };

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }

  function captureCard(capture) {
    const card = element('button', 'onboarding-capture');
    card.type = 'button';
    const image = element('img');
    image.alt = '';
    image.dataset.missing = 'self';
    image.src = API.getCaptureThumbnailUrl(capture.id);
    card.append(image, element('span', '', [I18n.app(capture.app_name), capture.window_title].filter(Boolean).join(' · ')));
    card.addEventListener('click', () => Detail.show(capture.id));
    return card;
  }

  function render() {
    const root = document.getElementById('onboarding');
    if (!root) return;
    const name = stage();
    root.hidden = !name;
    // The last step is only a suggestion under the usual home.
    const welcome = Boolean(name) && name !== 'agent';
    document.getElementById('search-state-empty')?.classList.toggle('is-onboarding', welcome);
    if (name !== 'wait') { clearTimeout(lateTimer); lateTimer = null; late = false; }
    else lateTimer ||= setTimeout(() => { late = true; render(); }, PATIENCE);
    if (!name) return;

    const { title, text, action, other, capture, alert, minor } = STAGES[name]();
    const parts = [element(minor ? 'strong' : 'h1', '', title)];
    if (capture) parts.push(captureCard(capture));
    parts.push(element('p', '', text));
    if (alert) {
      const message = element('p', 'onboarding-alert', alert);
      message.setAttribute('role', 'alert');
      parts.push(message);
    }
    if (action) {
      const button = element('button', `btn ${minor ? 'btn-ghost btn-sm' : 'btn-primary'}`, action[0]);
      button.addEventListener('click', action[1]);
      parts.push(button);
    }
    if (other) {
      const button = element('button', 'btn-ghost-sm', other[0]);
      button.addEventListener('click', other[1]);
      parts.push(button);
    }
    const dismiss = element('button', 'btn-ghost-sm onboarding-dismiss', t('Hide this help'));
    dismiss.addEventListener('click', () => mark('dismissed'));
    root.replaceChildren(...parts, dismiss);
  }

  async function readRetention() {
    const settings = await API.getSettings();
    if (!settings) return;
    retention = settings.auto_purge === false ? 0 : settings.retention_days;
    render();
  }

  const facts = () => JSON.stringify([Boolean(status), status?.capture_enabled, status?.private_mode, status?.can_read, status?.total_captures > 0]);

  function update(next) {
    const before = facts();
    status = next || null;
    // Rebuilt only on a real change, so that polling never steals keyboard focus.
    if (before !== facts()) render();
    if (status && retention === null) readRetention();
    lookForProof();
  }

  /** A deleted capture is no longer shown as the proof. */
  function forget(id) {
    if (proof?.id !== id) return;
    proof = null;
    render();
  }

  // The Settings window reports the agent step through shared storage.
  window.addEventListener('storage', event => { if (event.key === KEY) render(); });

  return { update, mark, forget };
})();
