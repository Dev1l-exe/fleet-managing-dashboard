# A New Homepage rollout tools

A New Homepage (`koccgpapcmnpikpnelhoiopakandghpc`) stores its bookmarks, theme,
and options in Chrome **Local Storage**, not in Chrome policy or
`chrome.storage`. These tools copy the captured settings into each station's
active Chrome profile over SSH.

The captured values live in `backend/data/newtab-settings.json`. That file is
runtime data and is **not committed** because it normally contains bookmarks
from a specific browser profile. Copy `newtab-settings.example.json` there and
fill in values from your own profile; `dump.js` prints the values stored in an
existing Local Storage LevelDB (close Chrome before copying or reading it).

The settings file contains:

| Key | Example |
| --- | --- |
| `Bookmarks` | JSON array of bookmark groups (the example is `[]`) |
| `ColorSheme` | `midnight` theme |
| `Setting` | `true` |
| `dragFuntion` | `false` |
| `groupFolding` | `false` |
| `hideLinkIcons` | `false` |
| `hideMenuIcons` | `true` |
| `hideTips` | `true` |
| `openLink` | `"_self"` |

## How it works

1. Reads `Local State` to find the active profile (`Default`, `Profile 2`,
   `Profile 4`, etc.).
2. Stops Chrome and waits for the Local Storage lock to clear.
3. Backs up the profile's `Local Storage\leveldb` folder to
   `C:\ProgramData\Fleet\newtab-backups\<PC>-<timestamp>`.
4. Downloads a copy, merges the nine extension keys with `classic-level`, and
   verifies them before uploading.
5. Replaces only the `leveldb` folder, not the rest of the profile.
6. Restarts Chrome through an interactive scheduled task so it appears in the
   logged-in desktop session, using the original command line when available
   (e.g. the Scratch kiosk shortcut).

## Commands

Run from `backend` with the backend virtual environment:

```powershell
# One station
.\.venv\Scripts\python.exe tools\newtab\apply_newtab.py --only 3

# Fleet, excluding Station 16 (the default)
.\.venv\Scripts\python.exe tools\newtab\apply_newtab.py --exclude 16 --concurrency 3

# Verify the nine keys in every active profile
.\.venv\Scripts\python.exe tools\newtab\verify_newtab.py --exclude 16 --concurrency 4

# Restart Chrome on stations where it was left closed
.\.venv\Scripts\python.exe tools\newtab\restore_chrome.py --only 5 7 8 11 13 18 21 23
```

Station 16 is excluded by default. Use `--include-16` only if that changes.

## Requirements

- Node.js with `classic-level` installed in this folder:

  ```powershell
  npm install
  ```

- The backend virtual environment, which provides `asyncssh`.

## Rollback

Each station keeps a full copy of the previous database:

```
C:\ProgramData\Fleet\newtab-backups\<PC>-<timestamp>\
```

To roll back one station, close Chrome, replace its profile's
`Local Storage\leveldb` with the backup contents, and reopen Chrome. The
`prep.json` in `C:\ProgramData\Fleet\newtab-work` records the profile path and
the original Chrome command line.

## Caveats

- Chrome must close for roughly 10–20 seconds per station.
- Only the active Chrome profile is seeded. Other profiles on the same PC are
  untouched.
- This is profile data, not policy. A Chrome profile reset wipes the homepage
  settings; rerun the apply tool after a reset.
- The source profile is standard Chromium storage. It was verified against
  Chrome 151 on the stations.
- The settings JSON is data, not code; back it up if the dashboard is rebuilt.
