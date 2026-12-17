# Fleet Dashboard

A local web dashboard and backend controller for managing, monitoring and running
commands over SSH across many Windows Pro machines. Built with FastAPI + asyncssh on the backend and React + TypeScript + Tailwind on
the frontend.

## Features

- **Host overview** — compact cards by default (name, status, edit), expandable individually
  or all at once for address, username, last-seen time, notes, tags and connection testing.
- **Tag filters** — filter the host overview by one or more tags; filtered selections can be
  added with **Select shown**.
- **Batch selection** — per-host checkboxes plus *Select all / Select active / Deselect all*.
- **Quick command drawer** — run a PowerShell or CMD payload across every selected host,
  in parallel or sequential mode, with configurable concurrency, timeout and retries.
- **Paste-only quick commands** — pinned buttons and a **More** menu paste ready-made
  commands (Popup, restart, shutdown, lock, diagnostics, cleanup) into the command box;
  nothing runs until you press **Run on selected**. Presets are editable and stored in the
  global settings. GUI apps (including `Wscript.Shell.Popup`) launched over SSH run in
  session 0; the Popup preset uses `msg *` instead.
- **Live terminals** — tabbed xterm.js terminals streaming stdout/stderr, exit codes and
  durations per node over WebSockets.
- **Screen viewing** — view-only, real-time remote desktop in the browser (UltraVNC on the
  station, SSH tunnel, noVNC), enforced view-only at the target, the proxy and the viewer.
  Every host card and inventory row shows the screen action; it stays disabled with the
  reason until that station is configured, so new machines never lose the button.
  See `docs/SCREEN-VIEW.md`.
- **Machine management** — add/edit modals with display name, notes, host/IP, port,
  username, password or SSH-key auth, shell override, tags and a **Test SSH connection**
  button before saving.
- **Connect this PC** — an expander on the login screen detects the browser's LAN address,
  serves the one-click Windows setup script, and the Inventory panel pre-fills the add-host
  form with that address after sign-in.
- **Domain locks** — full locks use a hosts-file entry; password locks route the
  domain through a Fleet filtering proxy that shows an approval page. Unlocks last
  until the browser closes (max 12 h). See `docs/password-lock.md`.
- **Settings** — global key path, timeouts, concurrency limits, default shell, exec flags,
  host-key policy, password-lock proxy, quick-command presets, and JSON inventory
  import/export.
- **Execution history** — every run persisted and re-openable; clear finished history while
  keeping active runs.
- **Security** — LAN login (Argon2 + signed HttpOnly session cookie), per-host credentials
  encrypted at rest (Fernet/AES), secrets never sent to the browser, and HTTPS by default
  via a local CA (`docs/SCREEN-VIEW.md` → TLS).

## Architecture

```
Browser (React/TS)  ──HTTP/WebSocket──▶  FastAPI (asyncssh)  ──SSH──▶  Windows targets
                                              │
                        JSON inventory + encrypted secrets + run logs
```

- **Script transport:** scripts are uploaded over SFTP to `C:\Windows\Temp\fleet-*.ps1|.bat`
  and executed with an explicit interpreter, then deleted. This avoids fragile command-line
  escaping for multi-line payloads.
- **Concurrency:** `asyncio.Semaphore` with per-node hard timeouts and optional retries.
- **Health:** SSH banner probes every 15 s (a bare TCP connect is not enough; Windows
  OpenSSH can accept connections while never answering), plus a scheduled watchdog on every
  station that restarts `sshd` when it stops responding.

## Project layout

```
fleet-managing-dashboard/
  backend/
    app/                   FastAPI app, stores, services, API routes
    data/                  runtime state, ignored by git (hosts, secrets, logs, CAs)
    proxy/                 mitmproxy add-on + isolated proxy venv
    tools/                 optional rollout and verification scripts
    tests/                 pytest suite
    requirements.txt
    .env.example
  frontend/
    src/                   React/TypeScript UI
    package.json
  docs/
    TARGET-SETUP.md
    SCREEN-VIEW.md         (UltraVNC relay, view-only enforcement, TLS)
    password-lock.md       (proxy, CA and approval-page rollout)
    bootstrap-target.bat   (self-elevating; embeds the .ps1)
    bootstrap-target.ps1
    sync-bootstrap.py      (refreshes the embedded copies)
    sshd-watchdog.ps1      (self-healing sshd task for each station)
  scripts/
    install-tray-task.ps1
    uninstall-tray-task.ps1
    setup-proxy-firewall.ps1
  tray/
    fleet_tray.py          tray icon, status counts, backend controls
    requirements.txt
  start.ps1
```

## Optional fleet tools

The dashboard runs without these scripts. They automate optional Windows and
browser rollouts over SSH, using the same inventory and encrypted credentials
from the dashboard host.

- `backend/tools/chrome_policy/apply_lock.py` and `verify_lock.py` — apply and
  verify the Chrome policy baseline (approved extensions, guest/profile/developer
  restrictions, and retired Block Site extensions). See `--help` for station
  selection and dry-run options.
- `backend/tools/proxy/apply_policy.py` — apply the password-lock proxy policy to
  stations directly without touching Chrome lock values.
- `backend/tools/newtab/` — seed A New Homepage bookmarks and theme into Chrome
  profiles. Requires Node.js, `npm install` in that folder, and your own
  `backend/data/newtab-settings.json` (see `newtab-settings.example.json` and the
  tool's README).

## Quick start

### 1. Backend

Python 3.12 must be available (this repo was set up with
`winget install -e --id Python.Python.3.12`).

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# create configuration (a .env is generated during setup with random secrets)
Copy-Item .env.example .env
# then edit .env: set MASTER_KEY, SESSION_SECRET, ADMIN_PASSWORD
```

> `backend/data/` holds machine-specific runtime state (inventory, encrypted
> secrets, SSH known hosts, logs, proxy CA/token, TLS keys, policy backups).
> It is created on first run, ignored by git, and should be backed up securely
> separately from the repository. Set `PROXY_PUBLIC_HOST` and
> `PROXY_ALLOWED_NETWORKS` in `.env` for your LAN; the defaults are
> documentation-range placeholders.

Generate strong values:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
# optional Argon2 hash for ADMIN_PASSWORD_HASH
python -m app.scripts.hash_password "your-password"
```

### 2. Frontend (build once so the backend can serve it)

```powershell
cd frontend
npm install
npm run build
```

### 3. Run

```powershell
# from the repo root
.\start.ps1
# or manually:
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8080
```

Open `https://<dashboard-host>:8080` and sign in with `ADMIN_USERNAME` / `ADMIN_PASSWORD`.

> The dashboard terminates TLS itself. Set `TLS_ENABLED=true` in `backend/.env` (the tray
> passes the certificate to uvicorn), generate the certificate once, and trust the local CA
> on every device that opens the dashboard. Only viewing devices need the CA — the managed
> stations are reached over SSH and never validate the dashboard certificate. See
> **TLS** below. With `TLS_ENABLED=false` the dashboard falls back to plain HTTP, which is
> only safe on an isolated network: credentials travel in clear text.

### 4. TLS (once)

```powershell
cd backend
.\.venv\Scripts\python.exe -m app.scripts.make_certs
# trust the CA on each viewing device (elevated, on that device):
certutil -addstore -f Root "fleet-ca.crt"
```

`make_certs` writes `data/tls/fleet-ca.{crt,key}` and `data/tls/fleet-server.{crt,key}`.
The server certificate covers `localhost`, `fleet.local`, the machine hostname, `127.0.0.1`,
`::1` and the current LAN IP, and is valid for one year. Re-run with `--force` after an IP
change, and re-trust if the CA changed. Then add to `backend/.env`:

```
TLS_ENABLED=true
```

For phones and tablets it is usually easier to download the CA from the dashboard itself:
open `https://<dashboard-host>:8080/api/onboarding/fleet-ca.crt` (accept the warning once),
then install the downloaded certificate. On iOS also enable it under **Settings → General →
About → Certificate Trust Settings**.

The tray refuses to start the backend if TLS is enabled but the certificate is missing, so a
half-configured host fails loudly instead of silently serving HTTP.

### Autostart tray icon

```powershell
# from the repo root
.\scripts\install-tray-task.ps1
```

This registers **Fleet Dashboard Tray** to start at logon, starts the backend when needed,
and shows online/offline PC counts when you hover the tray icon. Right-click the icon for
**Open dashboard**, **Restart dashboard**, **Shutdown dashboard**, and **Exit tray**.
Remove the task with `.\scripts\uninstall-tray-task.ps1`.

> The tray icon appears after the Windows desktop session logs on. Windows cannot display
> tray icons before login.

### Development mode (hot reload)

```powershell
# terminal 1
cd backend; .\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8080

# terminal 2
cd frontend; npm run dev
```

Vite serves on `http://localhost:5173` and proxies `/api` and `/ws` to the backend.

## First-run workflow

1. On the laptop itself, open the dashboard and expand **Connect this PC** on the login
   screen; download and run `bootstrap-target.bat` (it elevates itself; enables OpenSSH,
   firewall, the PowerShell default shell, and the **Fleet SSHD Watchdog** scheduled task).
   By default it also pins the current IP as static; pass `-KeepDhcp` to leave networking
   alone. Details: `docs/TARGET-SETUP.md`.
2. Sign in, open **Inventory**, click **Connect this PC**, then **Add this PC** — the address
   is pre-filled; enter the Windows username/password, **Test SSH connection**, save.
3. For other laptops, use **Add PC** manually or run the script + key install from the guide.
4. Use **Select active** and the command drawer to run a harmless command across the fleet.
5. Keep addresses stable: the script pins the current IP as static by default; if you used
   `-KeepDhcp`, record the printed MAC addresses as **DHCP reservations** on your router.

### Quick commands

The drawer's quick bar is paste-only. Click a pinned button (or **More**) to insert that
preset at the cursor; the preset's shell is selected and a placeholder such as
`TYPE YOUR MESSAGE` is selected for overtyping. Review the text, then press
**Run on selected** — the palette never executes anything by itself.

**Edit** opens the preset editor: add, reorder, pin, rename, change the shell, mark
destructive presets, or reset to defaults. Presets are saved in the backend settings
(`hosts.json`), so every browser using the dashboard sees the same set.

Notes:

- **Popup** uses `msg * /time:60`, which reaches the logged-on desktop even though SSH
  commands run in session 0. `Wscript.Shell.Popup` is invisible there.
- **Lock** and **Log off** register a temporary scheduled task with an interactive logon
  so they act on the logged-on session.
- **Close tab** uses the same interactive task to send `Ctrl+W` to the frontmost window,
  but only when that window belongs to a known browser (`chrome`, `msedge`, `firefox`,
  `brave`, `opera`, `vivaldi`, `iexplore`, `arc`). Otherwise it does nothing. It starts
  PowerShell through a hidden `wscript` shim, so no console window appears, and its helper
  files in `C:\ProgramData\FleetDashboard` delete themselves.
- **XP error storm** shows 16 fake Windows XP-style error dialogs at random positions above
  other windows, then closes them all after the timer. After pasting, overtype the highlighted
  `15` (seconds); it uses the same hidden launcher as **Close tab**, so no console appears.
- **Restart** and **Shutdown** wait 60 seconds; **Abort shutdown** cancels them.

## Configuration (.env)

| Variable | Default | Purpose |
|---|---|---|
| `APP_HOST` / `APP_PORT` | `127.0.0.1` / `8080` | Bind address (use `0.0.0.0` for LAN) |
| `MASTER_KEY` | — | Derives the key that encrypts stored secrets (**keep stable**) |
| `SESSION_SECRET` | — | Signs the login cookie |
| `ADMIN_USERNAME` | `admin` | Dashboard login |
| `ADMIN_PASSWORD` | — | Dashboard login password |
| `ADMIN_PASSWORD_HASH` | empty | Optional Argon2 hash; takes precedence |
| `DEFAULT_TIMEOUT_SECONDS` | `120` | Per-node execution timeout |
| `DEFAULT_CONCURRENCY` | `8` | Default parallel workers |
| `MAX_CONCURRENCY` | `32` | Upper bound users can select |
| `HEALTH_INTERVAL_SECONDS` | `15` | TCP reachability probe interval |
| `DEFAULT_SHELL` | `powershell` | `powershell` or `cmd` |
| `EXEC_FLAGS` | `-NoProfile -ExecutionPolicy Bypass` | PowerShell flags |
| `HOST_KEY_POLICY` | `pin` | `pin` (TOFU), `strict`, or `accept` |
| `TLS_ENABLED` | `false` | Serve HTTPS/`wss://` and mark the session cookie `Secure` |
| `TLS_CERTFILE` / `TLS_KEYFILE` | `data/tls/fleet-server.{crt,key}` | Override the certificate paths |
| `TLS_CAFILE` | `data/tls/fleet-ca.crt` | CA the tray uses for its loopback health probe |
| `PROXY_ENABLED` | `true` | Start the password-lock proxy and PAC server |
| `PROXY_PORT` / `PROXY_PAC_PORT` | `8081` / `8082` | Proxy and PAC listeners |
| `PROXY_PUBLIC_HOST` | `192.0.2.10` (placeholder) | Address stations use for proxy/PAC — set this to your dashboard's LAN IP |
| `PROXY_API_BASE` | `https://127.0.0.1:8080` | Backend API used by the proxy add-on |
| `PROXY_ALLOWED_NETWORKS` | `192.0.2.0/24` (placeholder) | Clients allowed to use the proxy — set this to your station subnet |
| `PROXY_GRANT_HOURS` | `12` | Maximum unlock lifetime |

> Changing `MASTER_KEY` makes existing stored secrets unreadable — re-enter passwords.

## API overview

```
POST /api/auth/login | /api/auth/logout        GET /api/auth/me
GET /api/onboarding/client-info                GET /api/onboarding/bootstrap.bat
GET /api/onboarding/bootstrap.ps1              (manual/advanced PowerShell run)
GET /api/onboarding/fleet-ca.crt               (TLS trust download)
GET /api/onboarding/this-pc                    (auth; includes existing_host match)
GET/POST /api/hosts        GET/PUT/DELETE /api/hosts/{id}
POST /api/hosts/{id}/test  POST /api/hosts/test
GET/PUT /api/settings
GET /api/inventory/export  POST /api/inventory/import
POST /api/exec             GET/DELETE /api/runs  GET /api/runs/{id}  POST /api/runs/{id}/cancel
GET /api/proxy/status      GET /api/proxy/ca    GET/PUT /api/proxy/unlock-password
POST /api/proxy/rollout    GET /api/proxy/audit
GET /api/health
WS  /ws
```

WebSocket events: `host:status`, `node:status`, `node:stdout`, `node:stderr`,
`node:exit`, `run:complete`.

## Testing

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -q
```

Tests cover shell transport, secret encryption, inventory CRUD, domain blocks and
proxy policy, screen/VNC handling, TLS, the tray and watchdog, and the execution
engine (concurrency, retries, failure classification, cancellation) using fakes —
no live hosts required.

## Security notes

- Inventory passwords/passphrases are encrypted with AES (Fernet) using a key derived from
  `MASTER_KEY`. The plaintext never leaves the server.
- Use a dedicated SSH key and prefer key auth over passwords where possible.
- Administrator SSH sessions on Windows are elevated: anyone with dashboard access can run
  privileged commands on every registered laptop. Keep the dashboard on a trusted LAN and
  keep `TLS_ENABLED=true`. Only viewing devices need the local CA.
- The `Fleet SSHD Watchdog` runs as SYSTEM and can restart `sshd`; it never reboots the
  machine and backs off after repeated restarts. Remove it with
  `sshd-watchdog.ps1 -Uninstall`.
- `HOST_KEY_POLICY=accept` disables host verification — only for isolated labs.
- Password locks are a **guardrail**, not an account restriction. Students are local
  administrators and can remove the PAC, CA or proxy policy; the approval page is meant
  to make casual bypass inconvenient and auditable.
- `data/secrets.enc.json`, `.env`, `data/hosts.json` and the proxy CA/token in
  `data/proxy/` should be backed up securely and never committed to source control.

## License

MIT — see [LICENSE](LICENSE).
