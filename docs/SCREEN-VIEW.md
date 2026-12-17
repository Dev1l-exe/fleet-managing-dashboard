# Live Screen Viewing (view-only)

Watch a target's desktop in the dashboard in real time. The browser never talks
to the target directly, never sees the VNC password, and cannot type or click.

```
browser --ws--> dashboard --ssh direct-tcpip--> 127.0.0.1:5900 (UltraVNC)
```

## Why a proxy at all

UltraVNC authenticates with an 8-byte DES challenge. The dashboard completes
that authentication on the target using the **view-only** password stored in
its encrypted secrets store, then presents security type `None` to the browser.
Two things fall out of that:

* The VNC password is never sent to any LAN device.
* The target applies its own view-only policy to the dashboard connection.

## Three independent layers of read-only

1. **Target:** the dashboard authenticates with `passwd2` (the view-only
   password), so UltraVNC discards any input from that client.
2. **Proxy:** `ScreenManager` frames every client message and drops key,
   pointer, clipboard and desktop-resize messages. It never relays input, even
   if the target is later misconfigured.
3. **Client:** noVNC runs with `viewOnly: true`.

Each layer was tested on its own; see "Measured behaviour" below.

## Target configuration

UltraVNC 1.8.3.2, service mode, loopback-only local listener. It installs to
`C:\Program Files\uvnc\UltraVNC`; the service is registered as:

```
"C:\Program Files\uvnc\UltraVNC\winvnc.exe" -service
```

A service-mode UltraVNC reads its all-users configuration from:

```
C:\ProgramData\UltraVNC\ultravnc.ini
```

so editing the copy under `Program Files\uvnc\UltraVNC` has no effect on the
service. Keep both files in sync anyway: the tray GUI writes the install-dir copy.

```ini
[UltraVNC]
passwd=<control-password-value>      ; 18 hex chars from ini_password_value()
passwd2=<view-only-password-value>   ; 18 hex chars from ini_password_value()

[admin]
AllowLoopback=1
LoopbackOnly=1
AuthRequired=1
PortNumber=5900
AutoPortSelect=0
HTTPConnect=0
SocketConnect=1
MSLogonRequired=0
NewMSLogon=0
UseRegistry=0
InputsEnabled=1
LocalInputsDisabled=0
FileTransferEnabled=0
BlankMonitorEnabled=0
AllowShutdown=0
AllowProperties=0
AllowEditClients=0
DisableTrayIcon=0
CaptureAlphaBlending=0
RemoveWallpaper=0
RemoveAero=0
sendbuffer=4096

[poll]
TurboMode=1
PollFullScreen=1
PollForeground=0
PollUnderCursor=0
OnlyPollConsole=0
OnlyPollOnEvent=0
EnableHook=1
EnableDriver=0
EnableVirtual=0
```

`InputsEnabled=1` is deliberate: the control password must still work for an
admin using a normal VNC viewer. View-only for the dashboard comes from
`passwd2`, not from disabling input globally.

### Password values are 18 hex characters, not 16

The value next to `passwd=`/`passwd2=` is nine bytes:

```
8-byte DES hash of the password (same hash every VNC tool computes)
+ low byte of the sum of those eight bytes
```

UltraVNC 1.8 silently treats a 16-character value as "no valid password" and
then refuses every connection with:

> This server does not have a valid password enabled.

`backend/app/services/vnc_password.py` exposes `ini_password_value()` which
produces the correct 18-character form. Use it whenever writing the ini
programmatically (installer, rotation script).

### Hardening

* `LoopbackOnly=1` makes the listener bind `127.0.0.1` only (verified with
  `Get-NetTCPConnection`: `127.0.0.1:5900`, no `0.0.0.0`).
* Two firewall block rules still deny inbound 5900/5800 as a belt-and-braces
  measure: `Fleet screen view - block inbound VNC` and `... VNC web`.
* `C:\ProgramData\UltraVNC\ultravnc.ini` ACL is restricted to
  `NT AUTHORITY\SYSTEM` and `BUILTIN\Administrators`; `BUILTIN\Users` was
  removed. Inheritance is disabled.

### Restarting the service safely

`Restart-Service uvnc_service` can hang in `StopPending` and leave a stale
`winvnc.exe` holding port 5900, which makes the next server start silently fail
to bind. Use a hard restart:

```powershell
Stop-Service uvnc_service -Force
Start-Sleep 2
Get-Process winvnc -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Service uvnc_service
```

Then confirm `Get-NetTCPConnection -LocalPort 5900 -State Listen` shows
`127.0.0.1` and a fresh PID.

## Installing a new station

The installer is `UltraVNC_1832_x64_Setup.exe` (6.2 MB). Push it to the target
over SSH/SFTP rather than asking someone to click through setup; the dashboard's
SSH path already has admin rights.

1. **Silent install.** `/verysilent` installs the files but does **not** create
   the service, so register it explicitly afterwards:

   ```powershell
   Start-Process "C:\Windows\Temp\UltraVNC_1832_x64_Setup.exe" -Wait -ArgumentList `
     '/verysilent /norestart /nocancel /noicons /suppressmsgboxes /dir="C:\Program Files\uvnc\UltraVNC"'
   Start-Process "C:\Program Files\uvnc\UltraVNC\winvnc.exe" -Wait -ArgumentList '-install'
   ```

   `-install` registers `uvnc_service` with `-service`, Automatic start.
2. **Write the config** shown above to both `C:\ProgramData\UltraVNC\ultravnc.ini`
   and `C:\Program Files\uvnc\UltraVNC\ultravnc.ini`, using
   `ini_password_value()` for `passwd`/`passwd2`. Fresh random passwords per
   station.
3. **Harden** the ini ACL and add both firewall block rules.
4. **Hard restart** the service (see above), then check the listener is
   `127.0.0.1:5900` and that a raw connection returns `RFB 003.008`.
5. **Register it** with the dashboard:

   ```powershell
   PUT /api/hosts/{id}/screen
   {"enabled": true, "port": 5900, "view_only_password": "<the passwd2 clear text>"}
   ```

   The view-only password is stored in the encrypted secrets store as
   `{id}:screen`; the control password is stored separately as
   `{id}:screen-control` for an admin using a normal VNC viewer.
6. **Verify end to end** through the dashboard, not just on the target: open the
   host card → **View screen**. A browser session that reaches ServerInit proves
   TLS, the SSH tunnel, the view-only password and the proxy in one step.

This rollout was verified on a Windows 11 Pro test station on 2026-11-12
(1920×1080, service mode).

## Pilot measurements

Animated 1920×1080 scene, noVNC-style negotiation (32 bpp / depth 24, Tight,
quality and compression pseudo-encodings), 8 s per sample, measured with
`measure_screen.py`.

| Quality / compression | 1080p Mbps | 1080p fps | 720p Mbps | 720p fps |
| --------------------- | ---------- | --------- | --------- | -------- |
| 9 / 2                 | 75.8       | 10.0      | 57.9      | 19.6     |
| 7 / 2                 | 53.4       | 14.5      | 33.3      | 23.0     |
| 6 / 2 (noVNC default) | 41.0       | 18.5      | —         | —        |
| 5 / 2 (shipped)       | 41.3       | 17.9      | 23.3      | 23.6     |
| 3 / 2                 | 28.3       | 21.4      | 19.5      | 25.5     |
| 1 / 1                 | 27.8       | 23.4      | 18.0      | 26.6     |

Notes:

* A static desktop costs almost nothing; these figures are a worst case for
  a screen that changes everywhere at once.
* 720p is the single biggest lever: at q5/c2 it cuts bitrate by ~44 % and adds
  ~30 % frame rate versus 1080p. It is a property of the desktop resolution,
  not of the viewer, so it must be decided per station.
* 16-bit colour depth is not available on this hardware: `ChangeDisplaySettings`
  returns `-2` (`DISP_CHANGE_BADMODE`) on Windows 11 26200 with AMD Radeon
  integrated graphics, so colour-depth reduction is off the table.
* Target cost while streaming 1080p q5/c2: `winvnc.exe` ≈ 36 % of one core,
  system total ≈ 22–27 %.

Shipped client default: `qualityLevel: 5`, `compressionLevel: 2`, `viewOnly:
true`, `scaleViewport: true`, `resizeSession: false`. Viewport scaling is
client-side only and does not reduce bandwidth.

Beware: noVNC 1.7's `RFB` constructor accepts those options and then **resets
every one of them** at the end of the constructor, so they must be assigned as
properties after construction. Passing them in the options object compiles,
runs, and silently leaves the viewer at quality 6, unscaled, and not
`viewOnly`.

## Framing trap: extended clipboard

noVNC's `ClientCutText`, when the extended-clipboard pseudo-encoding
(`0xc0a1e5ce`) is offered, uses a **negative** length field (`-8` for an 8-byte
body: four flag bytes plus empty text). Reading that field as unsigned asks for
~4 GiB, so the proxy blocks forever in the middle of the clipboard message and
swallows every later client message — including each `FramebufferUpdateRequest`
after the first frame. The symptom is exactly a frozen viewer: the first frame
arrives, then the target is never asked for another one. `_read_client_message`
now treats the length as signed and caps the body at 8 MiB. The heartbeat log
makes this visible: `up_bytes` stops at about 134 bytes and `messages=` stays
at `3:1` while `down_bytes` trickles.

## Measured behaviour (view-only proof)

Method: capture a full frame, then compare two 2 s windows — one idle, one after
sending the exact messages a browser would send (Start-button click, Windows
key, keystrokes). A pixel diff above 1 % means input reached the console.

| Path | Credential | Target policy | Result |
| ---- | ---------- | ------------- | ------ |
| Dashboard proxy | view-only (`passwd2`) | `InputsEnabled=1` | **0.00 %**, 0 rects — blocked |
| Direct SSH tunnel | control (`passwd`) | `InputsEnabled=1` | **40.45 %** — input applied |
| Dashboard proxy, target temporarily granting control to the stored password | view-only | misconfigured | **0.00 %**, 0 rects — proxy filter blocked it |

The 40.45 % positive control proves the probe really injects input; the two
0.00 % runs prove both the target policy and the proxy filter work
independently.

## Browser check (LAN)

Open the dashboard from another machine on the LAN, open a host card, and press
**View screen**. The action is rendered on every host card and in every inventory
row; a station that has no screen configuration shows it disabled, with the
reason in the tooltip and a short line in the expanded card, so newly added
machines never appear to be missing the button. The overlay shows resolution,
fps, bitrate and uptime; Escape or **Close** ends the session. Only one viewer
per host and four viewers in total are allowed at once.

An idle desktop is legitimately a still image: VNC sends only changed pixels, so
the header switches from `n fps` to `idle` when nothing on the target changes.
That is not a frozen connection — find the target's mouse or wait for its clock
to tick and updates resume. Bitrate drops to near zero at the same time. After ten
seconds without a frame the footer also says so explicitly ("the remote desktop
may be locked or sitting idle").

## If the viewer looks frozen

Work through these in order; each one has a distinct symptom.

1. **The target's console is locked or blank.** UltraVNC runs as a service and
   mirrors the physical console, so a locked PC shows its lock screen and nothing
   else. Nobody can move windows on a locked PC, and no pixels change, so the
   viewer correctly reports `idle`. Have someone log in at that PC; view-only
   cannot type the password.
2. **The target's SSH is degraded.** Every screen session opens a fresh SSH
   connection, so a sick `sshd` freezes the viewer even though the dashboard is
   fine. Check it from the dashboard host:

   ```powershell
   $c = New-Object System.Net.Sockets.TcpClient
   $c.ConnectAsync('<target-ip>', 22).Wait(3000) | Out-Null
   $s = $c.GetStream(); $s.ReadTimeout = 3000
   $b = New-Object byte[] 64
   $s.Read($b, 0, 64)   # expect: SSH-2.0-OpenSSH_for_Windows_9.5, in well under 100 ms
   ```

   A healthy station answers the TCP connect in single-digit to tens of
   milliseconds with an immediate banner. If the connect takes ~1 s or more (SYN
   retransmits) and the banner never arrives, that PC needs
   `Restart-Service sshd` (admin) or a reboot. The viewer then fails with
   `connecting` and, in the backend log, `target did not answer in time`.
   Stations running the **Fleet SSHD Watchdog** (`docs/TARGET-SETUP.md` §2a)
   restart `sshd` on their own after two failed banner probes, which is usually
   faster than noticing by hand.
3. **The stream stalls after a first frame.** The backend logs a heartbeat every
   five seconds per session:

   ```
   screen <id>: 5s down=1251200 up=130 messages=0:1,2:1,3:1
   ```

   `messages=` counts client messages by RFB type (0 SetPixelFormat, 2
   SetEncodings, 3 FramebufferUpdateRequest). A healthy session looks like
   `up=1804 messages=0:1,2:1,3:132,6:1` — the request count climbs with the
   frame rate. If it stays at exactly `3:1` while `up=` sits near 130, stop
   looking at the target: the proxy is no longer reading client messages
   correctly (this is what the extended-clipboard length bug did). If both
   `down=` and `up=` fall to zero, the desktop is simply idle.

## TLS

The dashboard terminates TLS itself, on the same port, with no plaintext
listener. `TLS_ENABLED=true` in `backend/.env` makes three things true at once:

* uvicorn serves `https://` and `wss://` (certificate and key path default to
  `backend/data/tls/fleet-server.{crt,key}`),
* the session cookie is marked `Secure`, so plain HTTP cannot authenticate,
* the tray's loopback health probe validates against the local CA
  (`backend/data/tls/fleet-ca.crt`).

Only **viewing devices** need the CA. The stations are targets reached over
SSH and UltraVNC and never validate the dashboard certificate.

Regenerate the CA and leaf certificate with:

```powershell
cd backend
.\.venv\Scripts\python.exe -m app.scripts.make_certs
```

The command prints the CA SHA-256 fingerprint and the commands to trust it. It
is idempotent; add `--force` to overwrite, which is required whenever the
dashboard host's LAN address changes (the address is baked into the certificate
as a SAN). Trust the CA on a Windows viewing device with an elevated shell:

```powershell
certutil -addstore -f Root "fleet-ca.crt"
```

The leaf certificate is valid for 397 days (the browser ceiling for a
locally-trusted root); the CA is valid for ten years. Renew by re-running with
`--force` and re-trusting if the CA itself changed. Setting
`TLS_ENABLED=false` returns the dashboard to plain HTTP and is the escape hatch
if a certificate ever stops working.

A viewing device can fetch the CA without copying files by hand:
`https://<dashboard-host>:8080/api/onboarding/fleet-ca.crt` (accept the warning
once, then install the downloaded certificate).

## Known limits

* Until the CA is trusted on a viewing device, the browser shows a certificate
  warning; the dashboard still works after accepting it, but the address bar
  cannot verify the site.
* A target that is not changing sends no frames. A viewer therefore looks like a
  screenshot until something moves; the header reads `idle` in that state.
* The UltraVNC service can take ~10 s to restart; expect a brief "Could not
  reach the remote screen" if a viewer connects during that window.
* `mslogon.log` in `C:\ProgramData\UltraVNC` records each connection
  (helpful when proving who connected, useless for content).
