const { app, BrowserWindow, Menu, ipcMain, shell, session, dialog } = require('electron');
const { spawn } = require('child_process');
const http = require('http');
const fs = require('fs');
const path = require('path');

const DEFAULT_URL = process.env.ALLIED_APP_URL || 'https://allied-frontend-six.vercel.app';
const DEFAULT_BACKEND_PORT = 8000;

// IT-managed machine-wide config (e.g. pushed via Group Policy / Intune) takes priority if present,
// otherwise falls back to per-user config in %APPDATA%\Allied Operations\config.json.
function machineConfigPath() {
  const programData = process.env.ProgramData || 'C:\\ProgramData';
  return path.join(programData, 'Allied Operations', 'config.json');
}

function userConfigPath() {
  return path.join(app.getPath('userData'), 'config.json');
}

function backendLogPath() {
  return path.join(app.getPath('userData'), 'backend.log');
}

function readJsonSafe(filePath) {
  try {
    if (fs.existsSync(filePath)) {
      return JSON.parse(fs.readFileSync(filePath, 'utf8'));
    }
  } catch {
    // ignore malformed config
  }
  return null;
}

function loadConfig() {
  const machine = readJsonSafe(machineConfigPath()) || {};
  const user = readJsonSafe(userConfigPath()) || {};
  const rawPort = Number(machine.backendPort ?? user.backendPort ?? DEFAULT_BACKEND_PORT);
  const backendPort = Number.isInteger(rawPort) && rawPort > 0 && rawPort < 65536 ? rawPort : DEFAULT_BACKEND_PORT;
  return {
    serverUrl: machine.serverUrl || user.serverUrl || DEFAULT_URL,
    allowLocalOfficeCert: Boolean(machine.allowLocalOfficeCert ?? user.allowLocalOfficeCert ?? false),
    autoStartLocalBackend: Boolean(machine.autoStartLocalBackend ?? user.autoStartLocalBackend ?? false),
    backendDir: String(machine.backendDir ?? user.backendDir ?? '').trim(),
    backendPort,
    managedByIT: Boolean(machine.serverUrl),
    bounds: user.bounds || { width: 1360, height: 860 },
  };
}

function saveUserConfig(patch) {
  const p = userConfigPath();
  const current = readJsonSafe(p) || {};
  const next = { ...current, ...patch };
  fs.mkdirSync(path.dirname(p), { recursive: true });
  fs.writeFileSync(p, JSON.stringify(next, null, 2), 'utf8');
  return next;
}

function isValidUrl(raw) {
  try {
    const u = new URL(String(raw || '').trim());
    return u.protocol === 'https:' || u.protocol === 'http:';
  } catch {
    return false;
  }
}

let mainWindow = null;
let settingsWindow = null;
let currentConfig = loadConfig();
let managedBackendProc = null;

function isSameOrigin(targetUrl, baseUrl) {
  try {
    const a = new URL(targetUrl);
    const b = new URL(baseUrl);
    return a.origin === b.origin;
  } catch {
    return false;
  }
}

// --- Optional local backend lifecycle (opt-in for single-PC / demo setups) ---

function isBackendHealthy(port) {
  return new Promise((resolve) => {
    const req = http.get(
      { host: '127.0.0.1', port, path: '/api/v1/health', timeout: 1500 },
      (res) => {
        res.resume();
        resolve(res.statusCode < 500);
      }
    );
    req.on('error', () => resolve(false));
    req.on('timeout', () => {
      req.destroy();
      resolve(false);
    });
  });
}

function resolvePythonExecutable(backendDir) {
  const candidates = [
    path.join(backendDir, '.venv', 'Scripts', 'python.exe'),
    path.join(backendDir, 'venv', 'Scripts', 'python.exe'),
  ];
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) return candidate;
  }
  return 'python';
}

function stopManagedBackend() {
  if (!managedBackendProc || managedBackendProc.killed) {
    managedBackendProc = null;
    return;
  }
  const pid = managedBackendProc.pid;
  managedBackendProc = null;
  if (!pid) return;
  try {
    if (process.platform === 'win32') {
      spawn('taskkill', ['/pid', String(pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' });
    } else {
      process.kill(pid, 'SIGTERM');
    }
  } catch {
    // ignore if already exited
  }
}

async function ensureLocalBackend(cfg) {
  if (!cfg.autoStartLocalBackend || !cfg.backendDir) return { started: false, reason: 'disabled' };
  if (!fs.existsSync(cfg.backendDir)) return { started: false, reason: 'missing_dir' };

  if (await isBackendHealthy(cfg.backendPort)) {
    return { started: false, reason: 'already_running' };
  }

  // Show a friendly starting screen while uvicorn boots up.
  if (mainWindow && !mainWindow.isDestroyed()) {
    await mainWindow.loadFile(path.join(__dirname, 'starting.html'));
  }

  const py = resolvePythonExecutable(cfg.backendDir);
  const logFile = backendLogPath();
  fs.mkdirSync(path.dirname(logFile), { recursive: true });
  const logStream = fs.createWriteStream(logFile, { flags: 'a' });
  logStream.write(`\n--- [${new Date().toISOString()}] Starting local backend (${py}) on port ${cfg.backendPort} ---\n`);

  const proc = spawn(
    py,
    ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(cfg.backendPort)],
    {
      cwd: cfg.backendDir,
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    }
  );
  managedBackendProc = proc;

  if (proc.stdout) proc.stdout.pipe(logStream);
  if (proc.stderr) proc.stderr.pipe(logStream);

  proc.on('exit', (code) => {
    logStream.write(`--- [${new Date().toISOString()}] Local backend exited (code ${code}) ---\n`);
    logStream.end();
    if (managedBackendProc === proc) managedBackendProc = null;
  });

  // Wait up to 20 seconds for /api/v1/health to respond.
  const deadline = Date.now() + 20000;
  while (Date.now() < deadline) {
    if (!managedBackendProc) break;
    if (await isBackendHealthy(cfg.backendPort)) {
      return { started: true, reason: 'healthy' };
    }
    await new Promise((r) => setTimeout(r, 500));
  }
  return { started: Boolean(managedBackendProc), reason: 'timeout' };
}

function openSettings() {
  if (settingsWindow && !settingsWindow.isDestroyed()) {
    settingsWindow.focus();
    return;
  }
  settingsWindow = new BrowserWindow({
    width: 500,
    height: 540,
    resizable: false,
    minimizable: false,
    maximizable: false,
    parent: mainWindow || undefined,
    modal: Boolean(mainWindow),
    title: 'Allied Operations — Server & Startup Settings',
    icon: path.join(__dirname, 'assets', 'icon.ico'),
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  settingsWindow.setMenuBarVisibility(false);
  settingsWindow.loadFile(path.join(__dirname, 'settings.html'));
  settingsWindow.on('closed', () => {
    settingsWindow = null;
  });
}

function buildMenu() {
  const template = [
    {
      label: 'File',
      submenu: [
        { label: 'Server & Startup Settings…', click: () => openSettings() },
        {
          label: 'Restart Local Backend',
          click: async () => {
            stopManagedBackend();
            await loadAppUrl();
          },
        },
        { type: 'separator' },
        {
          label: 'Print',
          accelerator: 'CmdOrCtrl+P',
          click: () => mainWindow && mainWindow.webContents.print(),
        },
        { type: 'separator' },
        { role: 'quit', label: 'Exit' },
      ],
    },
    {
      label: 'Edit',
      submenu: [
        { role: 'undo' },
        { role: 'redo' },
        { type: 'separator' },
        { role: 'cut' },
        { role: 'copy' },
        { role: 'paste' },
        { role: 'selectAll' },
      ],
    },
    {
      label: 'View',
      submenu: [
        {
          label: 'Back',
          accelerator: 'Alt+Left',
          click: () => mainWindow && mainWindow.webContents.navigationHistory.canGoBack() && mainWindow.webContents.navigationHistory.goBack(),
        },
        {
          label: 'Forward',
          accelerator: 'Alt+Right',
          click: () => mainWindow && mainWindow.webContents.navigationHistory.canGoForward() && mainWindow.webContents.navigationHistory.goForward(),
        },
        { type: 'separator' },
        { role: 'reload', label: 'Refresh' },
        { role: 'forceReload', label: 'Hard Refresh' },
        { type: 'separator' },
        { role: 'zoomIn' },
        { role: 'zoomOut' },
        { role: 'resetZoom' },
        { role: 'togglefullscreen' },
      ],
    },
    {
      label: 'Help',
      submenu: [
        {
          label: 'Open Backend Log Folder',
          click: () => shell.openPath(app.getPath('userData')),
        },
        {
          label: 'About Allied Operations',
          click: () => {
            const backendInfo = currentConfig.autoStartLocalBackend
              ? `\nLocal backend auto-start: ON (port ${currentConfig.backendPort})`
              : '\nLocal backend auto-start: OFF (shared server mode)';
            dialog.showMessageBox(mainWindow, {
              type: 'info',
              title: 'About Allied Operations',
              message: `Allied Operations Desktop v${app.getVersion()}`,
              detail: `Connected server:\n${currentConfig.serverUrl}${backendInfo}\n\nAllied Welding Systems`,
            });
          },
        },
      ],
    },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

async function loadAppUrl() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  currentConfig = loadConfig();
  await ensureLocalBackend(currentConfig);
  if (!mainWindow || mainWindow.isDestroyed()) return;
  mainWindow.loadURL(currentConfig.serverUrl).catch(() => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.loadFile(path.join(__dirname, 'offline.html'));
    }
  });
}

function createWindow() {
  currentConfig = loadConfig();
  const { width, height, maximized } = currentConfig.bounds || {};
  mainWindow = new BrowserWindow({
    width: width || 1360,
    height: height || 860,
    minWidth: 960,
    minHeight: 640,
    title: 'Allied Operations',
    icon: path.join(__dirname, 'assets', 'icon.ico'),
    backgroundColor: '#f8fafc',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  if (maximized) mainWindow.maximize();

  // Allow microphone for Voice Memos & dictation on Allied's configured server origin only.
  session.defaultSession.setPermissionRequestHandler((webContents, permission, callback) => {
    const url = webContents.getURL();
    if ((permission === 'media' || permission === 'clipboard-read' || permission === 'clipboard-sanitized-write') && isSameOrigin(url, currentConfig.serverUrl)) {
      return callback(true);
    }
    return callback(false);
  });

  // Open external links (mailto:, tel:, outside websites) in the user's default Windows app.
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith('mailto:') || url.startsWith('tel:') || !isSameOrigin(url, currentConfig.serverUrl)) {
      shell.openExternal(url);
      return { action: 'deny' };
    }
    return { action: 'allow' };
  });

  mainWindow.webContents.on('will-navigate', (event, url) => {
    if (url.startsWith('mailto:') || url.startsWith('tel:')) {
      event.preventDefault();
      shell.openExternal(url);
    }
  });

  mainWindow.webContents.on('did-fail-load', (_event, errorCode, _desc, validatedURL, isMainFrame) => {
    if (isMainFrame && errorCode !== -3 && !validatedURL.startsWith('file://')) {
      mainWindow.loadFile(path.join(__dirname, 'offline.html'));
    }
  });

  mainWindow.on('close', () => {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    const isMax = mainWindow.isMaximized();
    const b = isMax ? mainWindow.getNormalBounds() : mainWindow.getBounds();
    saveUserConfig({ bounds: { width: b.width, height: b.height, maximized: isMax } });
  });

  mainWindow.on('closed', () => {
    mainWindow = null;
  });

  buildMenu();
  loadAppUrl();
}

// Optional: trust self-signed local office Caddy certificate ONLY when explicitly enabled in config.json.
app.on('certificate-error', (event, _webContents, url, _error, _certificate, callback) => {
  if (currentConfig.allowLocalOfficeCert && isSameOrigin(url, currentConfig.serverUrl)) {
    event.preventDefault();
    callback(true);
    return;
  }
  callback(false);
});

ipcMain.handle('allied:get-config', () => loadConfig());
ipcMain.handle('allied:pick-folder', async (_e, defaultPath) => {
  const res = await dialog.showOpenDialog(settingsWindow || mainWindow, {
    title: 'Select Allied Backend Folder',
    defaultPath: defaultPath && fs.existsSync(defaultPath) ? defaultPath : undefined,
    properties: ['openDirectory'],
  });
  if (res.canceled || !res.filePaths.length) return null;
  return res.filePaths[0];
});
ipcMain.handle('allied:save-config', async (_e, { serverUrl, allowLocalOfficeCert, autoStartLocalBackend, backendDir, backendPort }) => {
  const clean = String(serverUrl || '').trim().replace(/\/+$/, '');
  if (!isValidUrl(clean)) {
    throw new Error('Please enter a valid address starting with https:// or http://');
  }
  const cleanDir = String(backendDir || '').trim();
  const parsedPort = Number(backendPort || DEFAULT_BACKEND_PORT);
  if (autoStartLocalBackend) {
    if (!cleanDir || !fs.existsSync(cleanDir)) {
      throw new Error('Please select a valid local backend folder (e.g. C:\\Users\\najia\\allied3).');
    }
    if (!Number.isInteger(parsedPort) || parsedPort < 1 || parsedPort > 65535) {
      throw new Error('Backend port must be a number between 1 and 65535.');
    }
  }
  saveUserConfig({
    serverUrl: clean,
    allowLocalOfficeCert: Boolean(allowLocalOfficeCert),
    autoStartLocalBackend: Boolean(autoStartLocalBackend),
    backendDir: cleanDir,
    backendPort: parsedPort || DEFAULT_BACKEND_PORT,
  });
  currentConfig = loadConfig();
  if (!currentConfig.autoStartLocalBackend) {
    stopManagedBackend();
  }
  if (settingsWindow && !settingsWindow.isDestroyed()) settingsWindow.close();
  await loadAppUrl();
  return currentConfig;
});
ipcMain.handle('allied:retry', async () => {
  await loadAppUrl();
  return true;
});
ipcMain.handle('allied:open-settings', () => {
  openSettings();
  return true;
});

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });
  app.on('before-quit', () => {
    stopManagedBackend();
  });
  app.whenReady().then(createWindow);
  app.on('window-all-closed', () => {
    stopManagedBackend();
    if (process.platform !== 'darwin') app.quit();
  });
}
