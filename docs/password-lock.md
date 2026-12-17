# Password locks (filtering proxy)

Full locks stop a domain with a `0.0.0.0` hosts-file entry. Password locks do not
touch the hosts file: the station is routed through a small filtering proxy on the
dashboard, which shows a Fleet approval page. A correct unlock lasts until the
browser session ends (and is capped by `PROXY_GRANT_HOURS`, default 12 h).
Closing the last browser window normally requires the password again (see
**Browser session policy** below for the unmanaged-device limitation).

Students are local administrators. This is a guardrail, not an account-level
restriction; a determined student can remove the CA, the PAC policy or bypass the
proxy. It exists to make casual access inconvenient and visible.

## How it works

```
Chrome/Edge/Firefox ──PAC──▶ only password-locked names ──▶ mitmproxy :8081
                                                              │
                                                              ├─ no cookie → approval page
                                                              └─ cookie     → upstream site
```

- **PAC** on `http://<dashboard>:8082/fleet.pac` returns `PROXY ...; DIRECT` only
  for password-locked names. Everything else goes direct.
- **CA**: the dashboard generates `backend/data/proxy/fleet-ca.crt`; stations
  install it into `LocalMachine\Root`, and mitmproxy mints per-site certificates.
- **Approval page**: shows only the editable message from **Settings → Password
  lock proxy → Password page message** and the password field. The add-on refreshes
  the message with the locked-domain list.
- **Unlock password**: stored as an Argon2 hash in the encrypted secrets store
  (`blocks:unlock-password`), separate from the dashboard login.
- **Grant**: a session cookie scoped to the locked apex domain, signed by the
  dashboard. There is no `Max-Age`/`Expires`, so closing the last browser window
  ends it; the 12 h cap is a hard upper bound.
- **Browser session policy**: applying the station policy sets browser
  `BackgroundModeEnabled=0` (plus Edge `StartupBoostEnabled=0`), attempts to
  set `RestoreOnStartup=5` for Chrome/Edge, and locks Firefox
  startup/session-restore preferences off. On these unmanaged WORKGROUP
  stations Chrome reports `BackgroundModeEnabled=0` as `OK` and exits when its
  last window closes; with Chrome's default “Open the New Tab page” startup the
  session cookie is cleared and not sent after reopening. Chrome and Edge
  classify `RestoreOnStartup` as a sensitive policy and ignore it on PCs that
  are not domain/Azure AD joined or enrolled in Chrome Enterprise Core, so
  `chrome://policy` shows `Error, Ignored` for it even though
  `BackgroundModeEnabled=0` is `OK`. It is only enforced on managed devices.
  Firefox policies do not require domain join, but Firefox was not installed on
  the stations checked. A student who manually enables “Continue where you left
  off” can therefore keep the session cookie across a browser restart until the
  12 h grant cap; enforcing the startup setting requires domain/Azure AD join
  or Chrome Enterprise Core enrollment. This is the same guardrail caveat as
  above: students are local administrators and can change or bypass browser
  settings.
- **Fail-open**: the PAC ends with `DIRECT`, and non-locked TLS connections are
  tunnelled without interception. If the proxy is offline, stations fall back to
  direct access.

## One-time dashboard setup

1. Install the proxy environment (from the repository root):

   ```powershell
   cd backend\proxy
   ..\.venv\Scripts\python.exe -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

2. Allow stations to reach the proxy (elevated PowerShell on the dashboard,
   from the repository root):

   ```powershell
   .\scripts\setup-proxy-firewall.ps1
   ```

   The script allows `LocalSubnet` by default; pass `-RemoteAddress` to narrow
   or change the allowed range, for example `-RemoteAddress 192.0.2.0/24`.

3. Restart the backend (tray → **Restart dashboard**). The backend spawns
   `mitmdump` and the PAC server automatically. Check **Settings → Password lock
   proxy**: proxy healthy, CA ready.

4. Set the **unlock password** in Settings. Password locks cannot be added before
   this exists.

## Rolling out to stations

**Settings → Password lock proxy → Station policy**:

1. Pick one test station, press **Apply policy**, and watch the output console.
2. On that station, verify the PAC and CA, then add a test password lock and open
   it in Chrome/Edge/Firefox.
3. Once the approval page and unlock work, choose **All enabled stations** and
   apply the policy.

The policy script installs the CA, sets machine-wide PAC policy for Chrome, Edge
and Firefox, disables DoH/QUIC, disables browser background mode and Edge
startup boost, sets startup/session-restore policy (enforced by managed
Chrome/Edge and by Firefox; ignored on unmanaged Chrome/Edge as described
above), and records a marker in `C:\ProgramData\Fleet\proxy-setup.json`.
**Remove policy** reverses those changes and removes the CA. Re-apply the policy
to stations that were set up before the browser-session policies were added,
then restart the browser there so it loads the new policies.

To apply manually to one station, run **Apply policy** with that station selected.
The same scripts are available at:

- `GET /api/proxy/setup-script`
- `GET /api/proxy/uninstall-script`
- `POST /api/proxy/rollout` with `{"host_ids": ["..."], "remove": false}`

## Verifying

On a station (after the policy run):

```powershell
Invoke-WebRequest http://<dashboard-host>:8082/fleet.pac -UseBasicParsing | Select-Object -Expand Content
Get-ChildItem Cert:\LocalMachine\Root | Where-Object Thumbprint -eq "<CA thumbprint>"
```

Browser policy pages:

- Chrome: `chrome://policy`
- Edge: `edge://policy`
- Firefox: `about:policies`

Add a test **Password lock** for a harmless domain in **Domain blocks**, then open
it. You should see the Fleet approval page with the station IP. A wrong password
is logged and rate-limited; a correct password sets the session cookie and
redirects to the original path.

PAC changes are not instant in every browser. A newly added password lock can take
a few minutes (or a browser restart) before the PAC re-fetches. Existing grants and
full locks are unaffected.

## Removing

- Remove individual password locks from **Domain blocks**.
- Remove the station policy from **Settings** (per station or all).
- The proxy stops when the backend stops; logs are in
  `backend/data/proxy/proxy.log`, grants/attempts in
  `backend/data/proxy/audit.jsonl`.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `PROXY_ENABLED` | `true` | Start mitmproxy and the PAC server |
| `PROXY_PORT` | `8081` | Proxy listener on the dashboard |
| `PROXY_PAC_PORT` | `8082` | Plain HTTP PAC listener |
| `PROXY_PUBLIC_HOST` | `192.0.2.10` (placeholder) | Address stations use for proxy/PAC |
| `PROXY_API_BASE` | `https://127.0.0.1:8080` | Backend API used by the add-on |
| `PROXY_ALLOWED_NETWORKS` | `192.0.2.0/24` (placeholder) | Clients allowed to use the proxy |
| `PROXY_GRANT_HOURS` | `12` | Maximum lifetime of an unlock grant |
| `PROXY_CA_NAME` | `Fleet Dashboard Proxy CA` | CA subject name |

## Troubleshooting

- **Proxy status not healthy**: check `backend/data/proxy/proxy.log`; confirm
  `backend/proxy/.venv/Scripts/mitmdump.exe` exists and ports 8081/8082 are free.
- **Station cannot fetch the PAC**: firewall rule missing, or station not on the
  allowed subnet. Test with `Invoke-WebRequest`.
- **Approval page certificate warning**: the CA was not installed on that station.
  Re-apply the policy and check the thumbprint.
- **Unlock page says service unavailable**: the dashboard API is down or the
  proxy token file is missing; restart the backend.
- **A site fails after unlocking**: it may use certificate pinning or HTTP/3; the
  policy disables QUIC, but some desktop apps pin certificates. Use a full lock
  for those.
- **Unlock survives closing a browser window**: re-apply **Settings → Password
  lock proxy → Station policy** to the station. Confirm Chrome (and Edge, where
  installed) policy shows `BackgroundModeEnabled=0` and Edge also
  `StartupBoostEnabled=0`; the browser process must exit when its last window
  closes, and any other open browser windows/processes must also be closed so
  the old session ends. On these unmanaged/WORKGROUP stations `RestoreOnStartup`
  is ignored by Chrome/Edge (shown as `Error, Ignored` / “policy is blocked”),
  which is expected. With Chrome’s default “Open the New Tab page” startup, the
  session cookie is cleared when the process exits. If Chrome/Edge is set to
  “Continue where you left off”, Chromium restores session cookies on restart,
  so the unlock survives reopening until the grant cap; switch startup back to
  the New Tab page, or join/enroll the device to enforce the policy.
- **Session restores after a crash or force-close**: Chromium can restore session
  cookies once after an unclean exit (crash, power loss, or a tool that kills
  Chrome). Closing the last window cleanly clears the unlock (with default
  startup and background mode disabled). If needed, clear the site cookie or
  restart with a fresh profile.
