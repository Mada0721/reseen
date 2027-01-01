const test = require('node:test');
const assert = require('node:assert/strict');
const { listener, parseProcesses, descends, portWatch } = require('../service-port');

const NETSTAT = `
Connexions actives

  Proto  Adresse locale         Adresse distante       État
  TCP    0.0.0.0:135            0.0.0.0:0              LISTENING       1200
  TCP    0.0.0.0:47891          0.0.0.0:0              LISTENING       666
  TCP    127.0.0.1:47891        0.0.0.0:0              LISTENING       300
  TCP    127.0.0.1:47891        127.0.0.1:50112        ESTABLISHED     300
  TCP    127.0.0.1:50112        127.0.0.1:47891        ESTABLISHED     900
  TCP    [::]:4789              [::]:0                 À L’ÉCOUTE      42
  UDP    0.0.0.0:47891          *:*                                    77
`.replace(/\n/g, '\r\n');
const PROCESSES = '100 1 5000 electron.exe\r\n200 100 6000 reseen-daemon.exe\r\n300 200 6100 reseen-daemon.exe\r\n'
  + '666 1 9000 other program.exe\r\n700 200 5500 older.exe\r\n4 0  System\r\n';

test('the owner of a port is read in any language, and the exact address wins', () => {
  assert.equal(listener(NETSTAT, 47891), 300);
  assert.equal(listener(NETSTAT, 4789), 42);
  assert.equal(listener(NETSTAT, 50112), 0);   // a connection is not a server
  assert.equal(listener('', 47891), 0);
});

test('a process belongs to the service only through living parents', () => {
  const processes = parseProcesses(PROCESSES);
  assert.equal(descends(processes, 300, 200), true);
  assert.equal(descends(processes, 200, 200), true);
  assert.equal(descends(processes, 666, 200), false);
  assert.equal(descends(processes, 700, 200), false);   // older than its so-called parent
  assert.equal(descends(processes, 999, 200), false);
  assert.equal(descends(parseProcesses('5 6 1 a\n6 5 1 b\n'), 5, 9), false);   // never loops
});

test('nobody, the service, its child, then another program', async () => {
  const asked = [];
  const run = output => async (program, args) => {
    asked.push(program.split('\\').pop());
    assert.match(program, /^[A-Z]:\\.*\\System32\\/i);   // never a program of the same name found elsewhere
    return args[0] === '-ano' ? output : PROCESSES;
  };
  let output = '';
  const starting = portWatch(47891, 200, (...call) => run(output)(...call));
  assert.deepEqual([await starting(), await starting()], [{ answer: 'none' }, { answer: 'none' }]);
  output = NETSTAT;
  assert.deepEqual(await starting(), { answer: 'ours' });
  assert.deepEqual(asked, ['netstat.exe', 'powershell.exe', 'netstat.exe', 'netstat.exe']);   // the slow list, once and early
  assert.deepEqual(await portWatch(47891, 300, run(NETSTAT))(), { answer: 'ours' });
  const foreign = NETSTAT.replace(/^.*127\.0\.0\.1:47891 {8}0.*$/m, '');
  assert.deepEqual(await portWatch(47891, 200, run(foreign))(), { answer: 'other', name: 'other program.exe' });
  await assert.rejects(portWatch(47891, 200, async (_program, args) => { if (args[0] === '-ano') return NETSTAT; throw new Error('refused'); })());
});
