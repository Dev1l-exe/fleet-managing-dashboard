"""Keep the embedded sshd watchdog and the self-elevating .bat in sync.

``docs/bootstrap-target.ps1`` embeds ``docs/sshd-watchdog.ps1`` between two marker
lines so the bootstrap stays self-contained (no downloads on a fresh station).
``docs/bootstrap-target.bat`` then embeds the whole bootstrap script after
``#:PS1_BEGIN``. Both embeddings are easy to forget, so run this after editing
either source:

    python docs/sync-bootstrap.py

The test suite fails when anything drifts, so this script must be rerun as part
of the edit. It is idempotent and only rewrites files whose content changed.
"""

from __future__ import annotations

import sys
from pathlib import Path

DOCS = Path(__file__).resolve().parent
WATCHDOG = DOCS / "sshd-watchdog.ps1"
BOOTSTRAP = DOCS / "bootstrap-target.ps1"
BATCH = DOCS / "bootstrap-target.bat"

WATCHDOG_BEGIN = "#:WATCHDOG_BEGIN"
WATCHDOG_END = "#:WATCHDOG_END"
BATCH_MARKER = "#:PS1_BEGIN"


def _read(path: Path) -> tuple[str, bool]:
    data = path.read_bytes()
    return data.decode("ascii"), b"\r\n" in data


def _write(path: Path, text: str, crlf: bool) -> None:
    normalized = text.replace("\r\n", "\n")
    if crlf:
        normalized = normalized.replace("\n", "\r\n")
    path.write_bytes(normalized.encode("ascii"))


def sync_watchdog() -> bool:
    watchdog_text, _ = _read(WATCHDOG)
    bootstrap_text, crlf = _read(BOOTSTRAP)

    start = bootstrap_text.find(WATCHDOG_BEGIN)
    end = bootstrap_text.find(WATCHDOG_END)
    if start < 0 or end < 0 or end < start:
        raise SystemExit(
            f"{BOOTSTRAP.name} must contain {WATCHDOG_BEGIN} and {WATCHDOG_END}"
        )

    line_end = bootstrap_text.find("\n", start)
    if line_end < 0:
        raise SystemExit(f"{WATCHDOG_BEGIN} must end its own line")

    body = watchdog_text.strip("\n")
    updated = (
        bootstrap_text[: line_end + 1]
        + body
        + "\n"
        + bootstrap_text[end:]
    )
    if updated != bootstrap_text:
        _write(BOOTSTRAP, updated, crlf)
        return True
    return False


def sync_batch() -> bool:
    bootstrap_text, _ = _read(BOOTSTRAP)
    batch_text, crlf = _read(BATCH)

    marker = batch_text.find(BATCH_MARKER)
    if marker < 0:
        raise SystemExit(f"{BATCH.name} must contain {BATCH_MARKER}")

    line_end = batch_text.find("\n", marker)
    if line_end < 0:
        raise SystemExit(f"{BATCH_MARKER} must end its own line")

    updated = (
        batch_text[: line_end + 1]
        + bootstrap_text.strip("\n")
        + "\n"
    )
    if updated != batch_text:
        _write(BATCH, updated, crlf)
        return True
    return False


def main() -> int:
    changed = []
    if sync_watchdog():
        changed.append(BOOTSTRAP.name)
    if sync_batch():
        changed.append(BATCH.name)
    if not changed:
        print("Already in sync.")
        return 0
    print("Updated: " + ", ".join(changed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
