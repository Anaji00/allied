# Allied Operations — Windows Desktop Installer (.exe & .msi)

A lightweight, self-contained Windows desktop app wrapper for **Allied Operations**.  
It opens the live Allied Operations web app inside a dedicated, signed-looking desktop window with Start Menu & Desktop shortcuts, remembers window size/position, supports Voice Memos (microphone) and printing, and lets IT control the server URL centrally via Group Policy or Microsoft Intune.

---

## Installers Built

Running `npm run build:win` creates both installers in `desktop/dist/`:

| File | Best For | How to Install |
|---|---|---|
| `Allied-Operations-Setup-1.0.0.exe` | Individual staff PCs | Double-click and follow the wizard (no admin rights required for per-user install, or select all users). |
| `Allied-Operations-Setup-1.0.0.msi` | Allied IT / Group Policy (GPO) / Microsoft Intune | Deploy silently across all company PCs. |

---

## IT Silent Rollout (Group Policy / Intune)

### Silent Install
```powershell
msiexec /i "Allied-Operations-Setup-1.0.0.msi" /qn /norestart
```

### Silent Uninstall
```powershell
msiexec /x "Allied-Operations-Setup-1.0.0.msi" /qn /norestart
```

### Central Server URL Configuration (No Rebuild Needed)
When IT wants to point every PC to a different server (for example, an internal office server like `https://allied-ops.office.local`, a Tailscale address, or a cloud domain), drop a single JSON file on each machine via GPO or Intune:

**File path:** `C:\ProgramData\Allied Operations\config.json`

```json
{
  "serverUrl": "https://allied-frontend-six.vercel.app",
  "allowLocalOfficeCert": false
}
```

- **Priority order:** `C:\ProgramData\Allied Operations\config.json` (IT-managed, read-only for standard users) overrides the per-user `%APPDATA%\Allied Operations\config.json`, which overrides the built-in default URL.
- **Local office HTTPS:** If Allied hosts the app on an internal LAN server with a self-signed or internal Caddy certificate, set `"allowLocalOfficeCert": true`.
- **Per-user override:** Staff can also change the server address anytime from **File → Server & Startup Settings…** (unless IT has locked it via `ProgramData`).
- **Optional local backend auto-start (demo / single-PC only):** Off by default so Allied staff PCs always connect to the shared server. For solo demos or testing on a developer PC, enable **Auto-start local backend** in **File → Server & Startup Settings…** and pick the backend folder (e.g. `C:\Users\najia\allied3`). When enabled, the app starts `uvicorn` automatically on launch (if port `8000` is not already up), logs to `%APPDATA%\Allied Operations\backend.log`, and stops it cleanly on exit.

---

## Building From Source

Requires **Node.js 20+**.

```powershell
cd desktop
npm install
npm run build:win
```

Output installers appear in `desktop/dist/`.

### Development Preview
```powershell
cd desktop
npm start
```

---

## Security Notes
- Electron runs with `contextIsolation: true`, `nodeIntegration: false`, and `sandbox: true`.
- Microphone access (for Voice Memos) is granted **only** to the configured Allied Operations origin.
- External links (`mailto:`, `tel:`, and non-Allied websites) open in the user's default Windows app/browser.
- No company data is stored inside the installer or desktop wrapper; all authentication and data remain on the Allied Operations server.
