from __future__ import annotations

import ctypes
import json
import logging
import ssl
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import pystray
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "backend"
PYTHON_EXE = BACKEND_DIR / ".venv" / "Scripts" / "python.exe"
LOG_DIR = BACKEND_DIR / "data"
TRAY_LOG = LOG_DIR / "tray.log"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
POLL_SECONDS = 5
BACKEND_START_TIMEOUT = 25


def _read_env() -> dict[str, str]:
    values: dict[str, str] = {}
    path = BACKEND_DIR / ".env"
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


ENV = _read_env()
try:
    PORT = int(ENV.get("APP_PORT", "8080"))
except ValueError:
    PORT = 8080

TRUE_VALUES = {"1", "true", "yes", "on"}
TLS_ENABLED = ENV.get("TLS_ENABLED", "false").strip().lower() in TRUE_VALUES
TLS_DIR = LOG_DIR / "tls"


def _env_path(name: str, default: Path) -> Path:
    raw = ENV.get(name, "").strip()
    if not raw:
        return default
    path = Path(raw)
    return path if path.is_absolute() else (BACKEND_DIR / path)


CERT_FILE = _env_path("TLS_CERTFILE", TLS_DIR / "fleet-server.crt")
KEY_FILE = _env_path("TLS_KEYFILE", TLS_DIR / "fleet-server.key")
CA_FILE = _env_path("TLS_CAFILE", TLS_DIR / "fleet-ca.crt")


def _scheme() -> str:
    return "https" if TLS_ENABLED else "http"


BASE_URL = f"{_scheme()}://127.0.0.1:{PORT}"
HEALTH_URL = f"{BASE_URL}/api/health"
STATUS_URL = f"{BASE_URL}/api/local/status"

LOG_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    filename=str(TRAY_LOG),
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    encoding="utf-8",
)
log = logging.getLogger("fleet-tray")


@dataclass
class Snapshot:
    server: bool = False
    online: int = 0
    offline: int = 0
    total: int = 0
    detail: str = ""


STATE = Snapshot()
STATE_LOCK = threading.Lock()
BACKEND_LOCK = threading.Lock()
ACTION_LOCK = threading.Lock()
BACKEND_PROC: subprocess.Popen | None = None
BACKEND_LOGS: list = []
MUTEX_HANDLE = None

COLORS = {
    "online": (34, 197, 94, 255),
    "warning": (245, 158, 11, 255),
    "offline": (239, 68, 68, 255),
    "starting": (100, 116, 139, 255),
}


def _ssl_context() -> ssl.SSLContext | None:
    """Trust the local CA for the loopback health probe."""
    if not TLS_ENABLED:
        return None
    if CA_FILE.exists():
        return ssl.create_default_context(cafile=str(CA_FILE))
    # The certificate may have been issued elsewhere; the loopback probe should
    # not be the reason the tray reports the backend offline.
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def _http_json(url: str, timeout: float) -> dict:
    context = _ssl_context()
    with urllib.request.urlopen(url, timeout=timeout, context=context) as response:
        return json.loads(response.read().decode("utf-8"))


def health_ok() -> bool:
    try:
        _http_json(HEALTH_URL, 1.5)
        return True
    except Exception:
        return False


def fetch_status() -> tuple[int, int, int] | None:
    try:
        data = _http_json(STATUS_URL, 2.0)
        return int(data.get("online", 0)), int(data.get("offline", 0)), int(data.get("total", 0))
    except Exception:
        return None


def _listener_pid() -> int | None:
    try:
        result = subprocess.run(
            ["netstat", "-ano", "-p", "tcp"],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=CREATE_NO_WINDOW,
        )
    except Exception:
        return None
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[3].upper() != "LISTENING":
            continue
        if parts[1].rsplit(":", 1)[-1] == str(PORT):
            try:
                return int(parts[4])
            except ValueError:
                continue
    return None


def _close_logs() -> None:
    global BACKEND_LOGS
    for handle in BACKEND_LOGS:
        try:
            handle.close()
        except Exception:
            pass
    BACKEND_LOGS = []


def _kill_pid(pid: int) -> bool:
    try:
        result = subprocess.run(
            ["taskkill", "/PID", str(pid), "/F", "/T"],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=CREATE_NO_WINDOW,
        )
        if result.returncode != 0:
            log.error("taskkill failed for PID %s: %s", pid, (result.stderr or result.stdout).strip())
            return False
        return True
    except Exception:
        log.exception("Failed to stop PID %s", pid)
        return False


def _backend_down() -> bool:
    return _listener_pid() is None and not health_ok()


def _wait_backend_down(timeout: float = 8.0) -> bool:
    deadline = time.time() + timeout
    while True:
        if _backend_down():
            return True
        if time.time() >= deadline:
            return False
        time.sleep(0.25)


def stop_backend() -> bool:
    """Stop the backend. Returns True only when it is really gone."""
    global BACKEND_PROC
    ok = True
    with BACKEND_LOCK:
        if BACKEND_PROC is not None:
            pid = BACKEND_PROC.pid
            if BACKEND_PROC.poll() is None:
                log.info("Stopping managed backend PID %s", pid)
                BACKEND_PROC.terminate()
                try:
                    BACKEND_PROC.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    log.warning("Backend PID %s ignored terminate, killing it", pid)
                    BACKEND_PROC.kill()
                    try:
                        BACKEND_PROC.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        log.error("Backend PID %s did not exit after kill", pid)
                        ok = False
            BACKEND_PROC = None

        pid = _listener_pid()
        if pid is not None:
            log.info("Stopping backend listener on port %s (PID %s)", PORT, pid)
            if not _kill_pid(pid):
                ok = False

        if not _wait_backend_down():
            pid = _listener_pid()
            log.error(
                "Backend is still running after stop (port %s PID %s); "
                "it was probably started with higher privileges - "
                "close it from that shell and let the tray own it",
                PORT,
                pid if pid is not None else "unknown",
            )
            ok = False

        _close_logs()
        if ok:
            log.info("Backend stopped")
        return ok


def _backend_command() -> list[str]:
    command = [
        str(PYTHON_EXE if PYTHON_EXE.exists() else sys.executable),
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        "0.0.0.0",
        "--port",
        str(PORT),
    ]
    if TLS_ENABLED:
        command.extend(
            ["--ssl-certfile", str(CERT_FILE), "--ssl-keyfile", str(KEY_FILE)]
        )
    return command


def _tls_ready() -> bool:
    if not TLS_ENABLED:
        return True
    return CERT_FILE.is_file() and KEY_FILE.is_file()


def start_backend() -> bool:
    global BACKEND_PROC
    with BACKEND_LOCK:
        if health_ok():
            log.info("Backend already running on port %s", PORT)
            return True

        if not _tls_ready():
            log.error(
                "TLS is enabled but the certificate is missing (%s / %s)",
                CERT_FILE,
                KEY_FILE,
            )
            return False

        _close_logs()
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        out = open(LOG_DIR / "tray-server.out.log", "ab", buffering=0)
        err = open(LOG_DIR / "tray-server.err.log", "ab", buffering=0)
        BACKEND_LOGS.extend([out, err])
        command = _backend_command()
        log.info("Starting backend: %s", " ".join(command))
        try:
            BACKEND_PROC = subprocess.Popen(
                command,
                cwd=str(BACKEND_DIR),
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=err,
                creationflags=CREATE_NO_WINDOW,
            )
        except Exception:
            log.exception("Backend launch failed")
            _close_logs()
            return False

        deadline = time.time() + BACKEND_START_TIMEOUT
        while time.time() < deadline:
            if health_ok():
                log.info("Backend ready (PID %s)", BACKEND_PROC.pid)
                return True
            if BACKEND_PROC.poll() is not None:
                log.error("Backend exited early with code %s", BACKEND_PROC.returncode)
                return False
            time.sleep(0.5)
        log.error("Backend health check timed out")
        return False


def ensure_backend() -> bool:
    return True if health_ok() else start_backend()


def restart_backend() -> bool:
    if not stop_backend():
        log.error("Restart aborted: the running backend could not be stopped")
        return False
    time.sleep(1)
    if not start_backend():
        log.error("Restart failed: the backend did not start")
        return False
    log.info("Backend restarted")
    return True


def open_dashboard() -> None:
    if ensure_backend():
        webbrowser.open(f"{BASE_URL}/")
    else:
        log.error("Dashboard could not be opened because the backend failed to start")


def _state_label(item=None) -> str:
    with STATE_LOCK:
        snapshot = Snapshot(STATE.server, STATE.online, STATE.offline, STATE.total, STATE.detail)
    if not snapshot.server:
        return "Server offline"
    if snapshot.detail:
        return snapshot.detail
    return f"Online: {snapshot.online}  Offline: {snapshot.offline}"


def _tooltip() -> str:
    with STATE_LOCK:
        snapshot = Snapshot(STATE.server, STATE.online, STATE.offline, STATE.total, STATE.detail)
    if not snapshot.server:
        return "Fleet Dashboard - server offline"
    if snapshot.detail:
        return f"Fleet Dashboard - {snapshot.detail}"
    return (
        f"Fleet Dashboard - Online: {snapshot.online}, "
        f"Offline: {snapshot.offline}, Total: {snapshot.total}"
    )


def _make_icon(color: tuple[int, int, int, int]) -> Image.Image:
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((6, 10, 58, 44), radius=6, fill=(15, 23, 42, 255), outline=color, width=3)
    draw.rounded_rectangle((12, 16, 52, 36), radius=3, fill=(30, 41, 59, 255))
    draw.ellipse((39, 24, 51, 36), fill=color)
    draw.rectangle((28, 44, 36, 50), fill=color)
    draw.rounded_rectangle((18, 50, 46, 56), radius=2, fill=color)
    return image


def _monitor(icon: pystray.Icon) -> None:
    last_key = None
    while True:
        server = health_ok()
        online = offline = total = 0
        detail = ""
        if server:
            counts = fetch_status()
            if counts is None:
                detail = "status unavailable"
                color = "warning"
            else:
                online, offline, total = counts
                color = "online" if offline == 0 else "warning"
        else:
            color = "offline"

        with STATE_LOCK:
            STATE.server = server
            STATE.online = online
            STATE.offline = offline
            STATE.total = total
            STATE.detail = detail

        key = (color, server, online, offline, total, detail)
        if key != last_key:
            try:
                icon.icon = _make_icon(COLORS[color])
                icon.title = _tooltip()
                icon.update_menu()
                log.info(
                    "Status server=%s online=%s offline=%s total=%s detail=%s",
                    server,
                    online,
                    offline,
                    total,
                    detail or "-",
                )
            except Exception:
                log.exception("Failed to update tray icon")
            last_key = key
        time.sleep(POLL_SECONDS)


def _action(callback: Callable[[], object]) -> Callable:
    def handler(icon, item):
        def run() -> None:
            with ACTION_LOCK:
                try:
                    result = callback()
                except Exception:
                    log.exception("Tray action failed")
                    result = False
                if result is False:
                    try:
                        icon.notify(f"The action failed. Details: {TRAY_LOG}", "Fleet Dashboard")
                    except Exception:
                        log.exception("Could not show tray notification")

        threading.Thread(target=run, daemon=True).start()

    return handler


def _exit(icon: pystray.Icon) -> None:
    with ACTION_LOCK:
        stop_backend()
    icon.stop()


def _exit_handler(icon, item) -> None:
    threading.Thread(target=_exit, args=(icon,), daemon=True).start()


def _single_instance() -> bool:
    global MUTEX_HANDLE
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    MUTEX_HANDLE = kernel32.CreateMutexW(None, False, "Local\\FleetDashboardTray")
    return kernel32.GetLastError() != 183


def main() -> None:
    if not _single_instance():
        log.info("Another tray instance is already running")
        return

    icon = pystray.Icon(
        "fleet-dashboard",
        _make_icon(COLORS["starting"]),
        "Fleet Dashboard - starting",
        pystray.Menu(
            pystray.MenuItem(_state_label, None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Open dashboard", _action(open_dashboard), default=True),
            pystray.MenuItem("Restart dashboard", _action(restart_backend)),
            pystray.MenuItem("Shutdown dashboard", _action(stop_backend)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Exit tray", _exit_handler),
        ),
    )

    def startup_backend() -> None:
        with ACTION_LOCK:
            ensure_backend()

    def setup(tray_icon: pystray.Icon) -> None:
        tray_icon.visible = True
        threading.Thread(target=_monitor, args=(tray_icon,), daemon=True).start()
        threading.Thread(target=startup_backend, daemon=True).start()

    log.info("Tray starting")
    icon.run(setup=setup)


if __name__ == "__main__":
    main()
