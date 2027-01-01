/** Password at the start, and programs that want to read the memory. */
(async () => {
  const $ = id => document.getElementById(id);
  const t = I18n.t;
  const state = await window.omni.promptState();
  if (!state) return;

  if (state.kind === 'password') {
    $('password').hidden = false;
    $('password-error').hidden = !state.wrong;
    $('password-input').focus();
    $('password').addEventListener('submit', event => {
      event.preventDefault();
      if ($('password-input').value) window.omni.promptAnswer($('password-input').value);
    });
    $('password-quit').addEventListener('click', () => window.omni.promptAnswer(''));
    return;
  }

  const { name, path, key, once, grant_id: grant } = state.question;
  $('program').hidden = false;
  $('program-title').textContent = grant ? t('{name} wants to read your memory', { name })
    : t('{name} wants to add pages to your memory', { name });
  $('program-text').textContent = grant ? t('It uses the key “{key}”. This program was never allowed with it.', { key })
    : t('It uses the key of the browser extension, and can also ask whether you saw a page.');
  if (once) $('program-text').textContent += ` ${t('Your answer is only for this time.')}`;   // a shell names no one
  $('program-path').textContent = path;
  $('program-refuse').addEventListener('click', () => window.omni.promptAnswer(false));
  $('program-allow').addEventListener('click', () => window.omni.promptAnswer(true));
  $('program-refuse').focus();
  // A click meant for the window below must not allow anything.
  setTimeout(() => { $('program-allow').disabled = false; }, 1200);
})();
