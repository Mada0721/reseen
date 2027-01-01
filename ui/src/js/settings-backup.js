/**
 * Reseen — A copy of the memory that the person keeps, and its return
 * The main process asks for the file and restarts the service; this page says what happens.
 */
const Backup = (() => {
  const $ = id => document.getElementById(id);
  const say = (text, error = false) => {
    $('backup-status').textContent = text;
    $('backup-status').classList.toggle('error', error);
  };
  let known = null;        // the last answer of the service
  let looking = null;
  let invited = false;    // the return was asked for, and its button does not have the focus yet

  const failure = (code, back) => ({
    'wrong-key': back ? t('This recovery key or password does not open this file.') : t('Not saved. Check the current password.'),
    place: back ? t('This file cannot be read. Choose it again.') : t('Not saved. Choose a folder outside the Reseen folder.'),
    exists: t('Not saved. A file already has this name: choose another one.'),
    'not-empty': t('Nothing was brought back: there is already a memory here. A copy only returns to an empty Reseen.'),
    renewing: t('The new recovery key is not ready yet. Try again in a few minutes.'),
    busy: t('Reseen was busy with this memory. Try again in a moment.'),
    damaged: back ? t('This file is damaged, or is not a copy of a memory. Nothing was changed.')
      : t('The copy could not be read back, so it was not kept. Try another disk.'),
    newer: t('This copy was made by a newer version of Reseen. Update Reseen, then try again.'),
    'no-room': t('There is not enough room on the disk. Free some space, then try again.'),
    silent: t('Reseen is not responding.'),
  }[code] || t('It did not work. Nothing was changed. Try again.'));

  function show(state) {
    known = state;
    const working = ['saving', 'restoring'].includes(state.state);
    $('backup-sure-row').hidden = state.password;
    $('recovery-current').hidden = !state.password;   // also before the rest of the page is ready
    $('backup-opens').textContent = state.password ? t('Your password or your recovery key opens it.') : t('Only your recovery key opens it.');
    // An empty memory has nothing to save, and only an empty one can take a copy back.
    $('backup-row').hidden = state.can_restore;
    $('restore-row').hidden = !state.can_restore;
    if (!state.can_restore) $('restore-form').hidden = true;
    for (const id of ['btn-backup', 'btn-restore', 'btn-restore-go']) $(id).disabled = working;
    const bar = $('backup-progress');
    bar.hidden = !working;
    if (state.total) { bar.max = state.total; bar.value = state.done; } else bar.removeAttribute('value');
  }

  /** What was going on, also when Settings was closed meanwhile. */
  function tell(state) {
    const { state: step, result, error } = state;
    if (step === 'saving') say(t('Saving the copy. You can go on working.'));
    else if (step === 'saved') {
      const name = result.path.split(/[\\/]/).pop();
      const size = I18n.number((result.bytes / 1048576).toFixed(1));
      say(tn(result.counts.captures, 'Copy saved and checked: {name}, {n} capture, {size} MB.', 'Copy saved and checked: {name}, {n} captures, {size} MB.', { name, size }));
    } else if (step === 'restoring') say(t('Checking the copy and preparing your memory. Keep Reseen open.'));
    else if (step === 'ready') say(t('Reseen restarts with your memory.'));
    else if (step === 'failed') say(failure(error, state.can_restore), true);
    else if (state.at_start === 'not-empty') say(failure('not-empty'), true);
    else if (state.at_start === 'restored') say(t('Your memory is back.'));
  }

  async function look() {
    clearTimeout(looking);
    const state = await API.request('GET', '/api/backup');
    if (state) { show(state); tell(state); }
    if (known && invited) lead();
    // A busy service may not answer at first, and it leaves for a moment before the memory that came back is in place.
    if (state ? ['saving', 'restoring', 'ready'].includes(state.state) : !known || known.state === 'ready') looking = setTimeout(look, 700);
  }

  async function save() {
    const password = $('recovery-current');
    if (!known) { say(failure('silent'), true); return; }
    if (known.password && !password.value) {
      say(t('Type your current password above, then save the copy.'), true);
      password.focus();
      return;
    }
    if (!known.password && !$('backup-sure').checked) {
      say(t('Copy your recovery key first and keep it outside this computer. Without it, nobody can open the copy.'), true);
      $('backup-sure').focus();
      return;
    }
    say('');
    const answer = await window.omni.saveMemory(password.value);
    if (answer.canceled) return;
    if (answer.error) { say(failure(answer.error), true); return; }
    password.value = '';
    look();
  }

  async function choose() {
    const name = await window.omni.chooseMemory();
    if (!name) return;
    $('restore-form').hidden = false;
    say(t('Chosen file: {name}', { name }));
    $('restore-secret').focus();
  }

  async function restore(event) {
    event.preventDefault();
    const secret = $('restore-secret');
    if (!secret.value.trim()) { secret.focus(); return; }
    $('btn-restore-go').disabled = true;
    say(t('Opening the copy…'));
    const { error } = await window.omni.restoreMemory(secret.value.trim());
    $('btn-restore-go').disabled = false;
    if (error) { say(failure(error, true), true); secret.focus(); return; }
    secret.value = '';
    $('restore-form').hidden = true;
    look();
  }

  /** From the first minute, or after a damaged memory was put aside. */
  function invite() {
    invited = true;
    return look();
  }

  function lead() {
    invited = false;
    if (!known.can_restore) say(failure('not-empty'), true);
    const target = $(known.can_restore ? 'btn-restore' : 'btn-backup');
    target.scrollIntoView({ block: 'center' });
    target.focus();
  }

  $('btn-backup').addEventListener('click', save);
  $('btn-restore').addEventListener('click', choose);
  $('restore-form').addEventListener('submit', restore);
  // A password set or removed on this page changes what opens the copy.
  document.querySelector('.nav-item[data-section="security"]')?.addEventListener('click', look);
  if (window.location?.hash === '#restore') invite(); else look();
  return { look, invite };
})();
