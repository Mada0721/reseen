/**
 * Reseen — Preload Script
 * Exposes safe IPC bridge to the renderer process.
 */
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('omni', {
  // Synchronous, so that a window is never shown in the wrong language or theme.
  getAppearance: () => ipcRenderer.sendSync('get-appearance'),

  // API proxy
  api: async (method, path, body) => {
    return ipcRenderer.invoke('api-request', { method, path, body });
  },

  // UI controls
  restartApp:    () => ipcRenderer.send('restart-app'),
  lookBehind:    () => ipcRenderer.send('look-behind'),
  chooseFolder:  () => ipcRenderer.invoke('choose-folder'),
  openSettings:  section => ipcRenderer.send('open-settings', section),
  openLanguageSettings: () => ipcRenderer.send('open-language-settings'),
  openUrl:    (url) => ipcRenderer.invoke('open-url', url),
  originalFile: (id, act, page) => ipcRenderer.invoke('original-file', id, act, page),
  getApiBase:    () => ipcRenderer.invoke('get-api-base'),
  getExtensionToken: () => ipcRenderer.invoke('get-extension-token'),
  listAgents: () => ipcRenderer.invoke('list-agents'),
  agentConfiguration: (id, token) => ipcRenderer.invoke('agent-configuration', id, token),
  connectAgent: (id, token) => ipcRenderer.invoke('connect-agent', id, token),

  promptState: () => ipcRenderer.invoke('prompt-state'),
  promptAnswer: answer => ipcRenderer.invoke('prompt-answer', answer),

  shortcutState: () => ipcRenderer.invoke('shortcut-state'),
  extraShortcuts: wanted => ipcRenderer.invoke('extra-shortcuts', wanted),

  // Startup (Windows login item)
  getStartupEnabled: () => ipcRenderer.invoke('get-startup-enabled'),

  // Daemon control
  restartDaemon: () => ipcRenderer.invoke('restart-daemon'),
  saveMemory: password => ipcRenderer.invoke('save-memory', password),
  chooseMemory: () => ipcRenderer.invoke('choose-memory'),
  restoreMemory: secret => ipcRenderer.invoke('restore-memory', secret),
  saveOpenMemory: project => ipcRenderer.invoke('save-open-memory', project),
  bringOpenMemory: () => ipcRenderer.invoke('bring-open-memory'),
  openDaemonLog: () => ipcRenderer.invoke('open-daemon-log'),

  // Generic send (for sharing and settings)
  send: (channel, ...args) => {
    const allowed = [
      'share-capture', 'open-overlay-with-detail',
      'toggle-startup', 'hide-bar', 'resize-bar',
    ];
    if (allowed.includes(channel)) ipcRenderer.send(channel, ...args);
  },

  // Events from main process → renderer
  on: (channel, callback) => {
    const validChannels = [
      'focus-search',
      'private-mode-changed',
      'switch-tab',
      'open-detail',
      'status-update',
      'show-section',
      'share-capture',
      'appearance-changed',
      'open-memory-progress',
    ];
    if (validChannels.includes(channel)) {
      ipcRenderer.on(channel, (event, ...args) => callback(...args));
    }
  },
});
