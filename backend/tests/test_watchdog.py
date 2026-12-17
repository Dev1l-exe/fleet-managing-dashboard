"""The sshd watchdog and the bootstrap copy of it must agree, and the probe must
require a real SSH banner instead of a bare TCP handshake.

The failure being guarded against is real: Windows OpenSSH can accept TCP
connections while never sending a banner, which a TCP-only check reports as
healthy. Station 22 sat in exactly that state.
"""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

DOCS = Path(__file__).resolve().parents[2] / "docs"
WATCHDOG = DOCS / "sshd-watchdog.ps1"
BOOTSTRAP = DOCS / "bootstrap-target.ps1"

POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
requires_powershell = pytest.mark.skipif(POWERSHELL is None, reason="PowerShell is required")


def _embedded_watchdog() -> str:
    text = BOOTSTRAP.read_text(encoding="ascii")
    begin = text.index("#:WATCHDOG_BEGIN")
    end = text.index("#:WATCHDOG_END")
    body = text[text.index("\n", begin) + 1 : end]
    return body.strip("\n")


def test_bootstrap_embeds_the_current_watchdog():
    assert _embedded_watchdog() == WATCHDOG.read_text(encoding="ascii").strip("\n")


def test_watchdog_is_ascii():
    assert WATCHDOG.read_bytes().isascii()


@requires_powershell
def test_watchdog_parses():
    script = (
        "$errors = $null; "
        f"[System.Management.Automation.Language.Parser]::ParseFile('{WATCHDOG}', "
        "[ref]$null, [ref]$errors) | Out-Null; "
        "if ($errors.Count -gt 0) { $errors | ForEach-Object { Write-Output $_.Message }; exit 1 }"
    )
    result = subprocess.run(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@requires_powershell
def test_uploaded_watchdog_payload_parses_on_windows_powershell(tmp_path):
    """The dashboard uploads scripts with a UTF-8 preamble; a param block must
    still be the first statement or Windows PowerShell rejects the whole file."""
    from app.utils import shell

    payload = shell.build_payload(WATCHDOG.read_text(encoding="ascii"), "powershell")
    target = tmp_path / "payload.ps1"
    target.write_text(payload, encoding="utf-8")

    script = (
        "$errors = $null; "
        f"[System.Management.Automation.Language.Parser]::ParseFile('{target}', "
        "[ref]$null, [ref]$errors) | Out-Null; "
        "if ($errors.Count -gt 0) { $errors | ForEach-Object { Write-Output $_.Message }; exit 1 }"
    )
    result = subprocess.run(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


class _BannerServer:
    """Tiny TCP listener that either greets like sshd or stays silent."""

    def __init__(self, banner: str | None) -> None:
        self.banner = banner
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(5)
        self.port = self._sock.getsockname()[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self) -> "_BannerServer":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._sock.close()
        self._thread.join(timeout=5)

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            with conn:
                if self.banner is not None:
                    try:
                        conn.sendall(self.banner.encode("ascii"))
                    except OSError:
                        pass
                # Hold the connection so a silent server really times out.
                self._stop.wait(4)


def _run_check(state_dir: Path, port: int, *extra: str) -> subprocess.CompletedProcess:
    command = [
        POWERSHELL,
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(WATCHDOG),
        "-Check",
        "-StateDir",
        str(state_dir),
        "-Port",
        str(port),
        "-RequiredFailures",
        "2",
        "-NoRestart",
        "-ConnectTimeoutMs",
        "1000",
        "-BannerTimeoutMs",
        "1000",
        *extra,
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    return result


def _state(state_dir: Path) -> dict:
    return json.loads((state_dir / "sshd-watchdog.state").read_text(encoding="ascii"))


@requires_powershell
def test_silent_port_counts_as_failure_and_dry_run_never_restarts(tmp_path):
    state_dir = tmp_path / "state"
    with _BannerServer(None) as server:
        _run_check(state_dir, server.port)
        assert _state(state_dir)["Failures"] == 1
        _run_check(state_dir, server.port)

    state = _state(state_dir)
    assert state["Failures"] == 2
    assert "dry run" in state["LastResult"]
    assert state["Restarts"] == []
    log = (state_dir / "sshd-watchdog.log").read_text(encoding="ascii")
    assert "would restart sshd" in log


@requires_powershell
def test_banner_clears_the_failure_count(tmp_path):
    state_dir = tmp_path / "state"
    with _BannerServer(None) as server:
        _run_check(state_dir, server.port)
    assert _state(state_dir)["Failures"] == 1

    with _BannerServer("SSH-2.0-OpenSSH_for_Windows_9.5\r\n") as server:
        _run_check(state_dir, server.port)

    state = _state(state_dir)
    assert state["Failures"] == 0
    assert state["LastResult"] == "healthy"
    log = (state_dir / "sshd-watchdog.log").read_text(encoding="ascii")
    assert "answers again after 1 failed probe" in log


@requires_powershell
def test_closed_port_is_logged_not_fatal(tmp_path):
    state_dir = tmp_path / "state"
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    _run_check(state_dir, port)

    state = _state(state_dir)
    assert state["Failures"] == 1
    assert "restart" not in state["LastResult"].lower()
