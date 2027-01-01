/**
 * Why the service could not start, from its exit code and its last lines (daemon/main.py, db.py, vault.py).
 * tests/test_startup_causes.py breaks a real memory in each of these ways and reads what is said.
 */
function startupCause(code, said = '') {
  if (code === 3) return 'port';
  if (/recovery-key\.txt does not open|recovery key has a typing mistake/.test(said)) return 'wrong-key';
  if (/encrypted memory cannot be opened|DatabaseError|disk image is malformed|Missing Reseen /.test(said)) return 'damaged';
  if (code === 78) return /memory\.key is (?:missing|damaged)/.test(said) ? 'lost-key' : 'locked';
  if (/database version \d+ is newer than supported/.test(said)) return 'newer';
  return 'unknown';
}

module.exports = { startupCause };
