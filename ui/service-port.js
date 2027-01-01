/**
 * Who answers at the address of the service. The key of the application opens the whole memory:
 * it is sent only to the service this window started, or to a process that service started.
 */
const path = require('path');
const { execFile } = require('child_process');

const SYSTEM = path.join(process.env.SystemRoot || 'C:\\Windows', 'System32');
const NETSTAT = path.join(SYSTEM, 'netstat.exe');
const POWERSHELL = path.join(SYSTEM, 'WindowsPowerShell', 'v1.0', 'powershell.exe');
const PROCESSES = 'Get-CimInstance Win32_Process -Property ProcessId,ParentProcessId,CreationDate,Name | '
  + 'ForEach-Object { "$($_.ProcessId) $($_.ParentProcessId) $($_.CreationDate.Ticks) $($_.Name)" }';

const read = (program, args) => new Promise((resolve, reject) => {
  execFile(program, args, { windowsHide: true, timeout: 20000, maxBuffer: 1 << 24 },
    (error, output) => (error ? reject(error) : resolve(output)));
});

/** The process that receives what is sent to 127.0.0.1:port, or 0. An exact address wins over "any address". */
function listener(output, port) {
  const found = {};
  for (const [, address, at, pid] of output.matchAll(/^\s*TCP\s+(\S+):(\d+)\s+(?:0\.0\.0\.0|\[::\]):0\s.*?(\d+)\s*$/gm)) {
    if (Number(at) === port) found[address] = Number(pid);
  }
  return found['127.0.0.1'] || found['0.0.0.0'] || found['[::]'] || 0;
}

function parseProcesses(output) {
  const processes = new Map();
  for (const [, pid, parent, born, name] of output.matchAll(/^(\d+) (\d+) (\d+) (.*?)\r?$/gm)) {
    processes.set(Number(pid), { parent: Number(parent), born: BigInt(born), name });
  }
  return processes;
}

function descends(processes, pid, ancestor) {
  for (let steps = 0; steps < 10; steps += 1) {
    if (pid === ancestor) return true;
    const child = processes.get(pid);
    const parent = child && processes.get(child.parent);
    if (!parent || parent.born > child.born) return false;   // the number of a dead parent was given to another
    pid = child.parent;
  }
  return false;
}

/**
 * A question to repeat while the service starts: 'none' while nobody listens, 'ours', or 'other' with
 * the name of the program. Windows takes a second to list the processes: this is done while waiting.
 */
function portWatch(port, service, run = read) {
  const list = async () => parseProcesses(await run(POWERSHELL, ['-NoProfile', '-NonInteractive', '-Command', PROCESSES]));
  let prepared = null, preparedAt = 0;
  return async function whoAnswers() {
    const pid = listener(await run(NETSTAT, ['-ano']), port);
    if (!pid) {
      if (!prepared || Date.now() - preparedAt > 4000) {
        prepared = list().catch(() => new Map());
        preparedAt = Date.now();
      }
      return { answer: 'none' };
    }
    if (pid === service || prepared && descends(await prepared, pid, service)) return { answer: 'ours' };
    const processes = await list();
    return descends(processes, pid, service) ? { answer: 'ours' }
      : { answer: 'other', name: processes.get(pid)?.name || '' };
  };
}

module.exports = { listener, parseProcesses, descends, portWatch };
