"""mitmproxy add-on for the Fleet password-lock approval page.

Only domains flagged as ``lock_mode == "password"`` are intercepted.  Every
other TLS connection is passed through untouched (``ignore_connection``), and
plain HTTP requests for unknown hosts are forwarded normally.  The PAC served
by the dashboard sends only password-locked names to this proxy.

Access is granted with a session cookie signed by the dashboard.  The cookie
is scoped to the locked apex domain and expires when the browser closes (or
after the configured grant window, whichever comes first).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import ipaddress
import os
import threading
import time
import urllib.parse
from http.cookies import SimpleCookie
from pathlib import Path

import httpx
from mitmproxy import http, tls

COOKIE_NAME = "fleet_unlock"
REFRESH_SECONDS = 20
DEFAULT_MESSAGE = (
    "This station is using the Fleet approval proxy. Enter the unlock password to "
    "continue to this site."
)

API_BASE = os.environ.get("FLEET_API_BASE", "https://127.0.0.1:8080").rstrip("/")
TOKEN_FILE = Path(
    os.environ.get("FLEET_API_TOKEN_FILE", str(Path(__file__).with_name("api-token")))
)
PAC_URL = os.environ.get("FLEET_PAC_URL", "")
GRANT_HOURS = max(1, int(os.environ.get("FLEET_GRANT_HOURS", "12") or "12"))


def _parse_networks(value: str) -> list[ipaddress._BaseNetwork]:
    networks: list[ipaddress._BaseNetwork] = []
    for item in (value or "").split(","):
        item = item.strip()
        if not item:
            continue
        try:
            networks.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            print(f"fleet-proxy ignoring invalid network {item!r}", flush=True)
    return networks


ALLOWED_NETWORKS = _parse_networks(os.environ.get("FLEET_ALLOWED_NETWORKS", ""))


def _escape(value: object) -> str:
    return html.escape(str(value or ""), quote=True)


class FleetLock:
    """Keeps the domain list fresh and serves the password challenge."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._names: dict[str, str] = {}
        self._message = DEFAULT_MESSAGE
        self._last_refresh = 0.0
        self._token = ""
        self._token_mtime = 0.0
        self._error = ""
        self._client = httpx.Client(verify=False, timeout=3.5, trust_env=False)

    # ------------------------------------------------------------- lifecycle

    def load(self, loader) -> None:
        self._load_token(force=True)
        self.refresh(force=True)
        print(
            "fleet-proxy addon ready "
            f"api={API_BASE} pac={PAC_URL or '-'} "
            f"networks={len(ALLOWED_NETWORKS)} grant_hours={GRANT_HOURS}",
            flush=True,
        )

    def done(self) -> None:
        try:
            self._client.close()
        except Exception:
            pass

    # ---------------------------------------------------------------- config

    def _load_token(self, force: bool = False) -> str:
        try:
            mtime = TOKEN_FILE.stat().st_mtime
        except OSError:
            mtime = 0.0
        with self._lock:
            if not force and self._token and mtime == self._token_mtime:
                return self._token
            try:
                value = TOKEN_FILE.read_text("utf-8").strip()
            except OSError:
                value = ""
            self._token = value
            self._token_mtime = mtime
            return value

    @property
    def token(self) -> str:
        with self._lock:
            return self._token

    def refresh(self, force: bool = False) -> None:
        now = time.monotonic()
        with self._lock:
            if not force and now - self._last_refresh < REFRESH_SECONDS:
                return
        token = self._load_token()
        if not token:
            return
        try:
            response = self._client.get(
                f"{API_BASE}/api/internal/proxy/domains",
                headers={"x-fleet-proxy-token": token},
            )
            if response.status_code != 200:
                self._error = f"domains HTTP {response.status_code}"
                return
            data = response.json()
            names: dict[str, str] = {}
            for block in data.get("domains") or []:
                apex = str(block.get("domain") or "").strip().lower().rstrip(".")
                if not apex:
                    continue
                for name in block.get("names") or [apex]:
                    name = str(name).strip().lower().rstrip(".")
                    if name:
                        names[name] = apex
            message = str(data.get("message") or "").strip() or DEFAULT_MESSAGE
            with self._lock:
                self._names = names
                self._message = message
                self._last_refresh = now
                self._error = ""
            print(f"fleet-proxy loaded {len(names)} locked name(s)", flush=True)
        except Exception as exc:  # API unavailable: keep the previous list
            self._error = str(exc)
            print(f"fleet-proxy domain refresh failed: {exc}", flush=True)

    def apex_for(self, host: str) -> str | None:
        wanted = (host or "").strip().lower().rstrip(".")
        with self._lock:
            return self._names.get(wanted)

    def has_names(self) -> bool:
        with self._lock:
            return bool(self._names)

    def page_message(self) -> str:
        with self._lock:
            return self._message or DEFAULT_MESSAGE

    def allowed(self, client_ip: str) -> bool:
        if not ALLOWED_NETWORKS:
            return True
        try:
            address = ipaddress.ip_address(client_ip)
        except ValueError:
            return False
        return any(address in network for network in ALLOWED_NETWORKS)

    def verify(self, apex: str, client_ip: str, password: str) -> dict:
        token = self._load_token()
        response = self._client.post(
            f"{API_BASE}/api/internal/proxy/verify",
            headers={"x-fleet-proxy-token": token},
            json={"domain": apex, "client_ip": client_ip, "password": password},
        )
        if response.status_code != 200:
            return {"ok": False, "error": f"Unlock service returned HTTP {response.status_code}"}
        data = response.json()
        return data if isinstance(data, dict) else {"ok": False, "error": "Invalid unlock response"}

    # ---------------------------------------------------------------- tokens

    def grant_for(self, flow: http.HTTPFlow, apex: str) -> bool:
        header = flow.request.headers.get("cookie", "")
        if not header:
            return False
        jar = SimpleCookie()
        try:
            jar.load(header)
        except Exception:
            return False
        morsel = jar.get(COOKIE_NAME)
        if morsel is None:
            return False
        return self._verify_token(morsel.value, apex)

    def _verify_token(self, token: str, apex: str) -> bool:
        token = (token or "").strip()
        secret = self.token
        if not token or not secret:
            return False
        try:
            padded = token + "=" * (-len(token) % 4)
            decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
            apex_value, expires_value, signature = decoded.rsplit("|", 2)
            expires_at = int(expires_value)
        except Exception:
            return False
        if apex_value != apex or expires_at < time.time():
            return False
        expected = hmac.new(
            secret.encode("utf-8"),
            f"{apex_value}|{expires_value}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(signature, expected)

    # -------------------------------------------------------------- intercept

    def tls_clienthello(self, data: tls.ClientHelloData) -> None:
        """Do not MITM domains that are not password-locked."""
        self.refresh()
        host = (data.client_hello.sni or "").strip().lower().rstrip(".")
        if not host or self.apex_for(host) is None:
            data.ignore_connection = True

    def http_connect(self, flow: http.HTTPFlow) -> None:
        self.refresh()
        client_ip = self._client_ip(flow)
        if not self.allowed(client_ip):
            flow.response = http.Response.make(
                403,
                b"Fleet proxy access is limited to the fleet network.\n",
                {"Content-Type": "text/plain; charset=utf-8"},
            )

    def request(self, flow: http.HTTPFlow) -> None:
        if flow.request.method == "CONNECT":
            return
        self.refresh()
        client_ip = self._client_ip(flow)
        if not self.allowed(client_ip):
            flow.response = http.Response.make(
                403,
                b"Fleet proxy access is limited to the fleet network.\n",
                {"Content-Type": "text/plain; charset=utf-8"},
            )
            return

        host = (flow.request.pretty_host or "").strip().lower().rstrip(".")
        apex = self.apex_for(host)
        if apex is None:
            # Not a locked host.  TLS is tunnelled in tls_clienthello; plain
            # HTTP is simply forwarded without inspection.
            return

        if flow.request.path.split("?", 1)[0] == "/__fleet_unlock":
            self._handle_unlock(flow, apex, client_ip)
            return

        if self.grant_for(flow, apex):
            return

        next_path = flow.request.path if flow.request.path.startswith("/") else "/"
        self._serve_page(flow, apex, client_ip, next_path=next_path)

    # ---------------------------------------------------------------- unlock

    def _handle_unlock(self, flow: http.HTTPFlow, apex: str, client_ip: str) -> None:
        form = urllib.parse.parse_qs(flow.request.get_text(strict=False) or "", keep_blank_values=True)
        next_path = (form.get("next") or ["/"])[0]
        if not next_path.startswith("/") or next_path.startswith("//"):
            next_path = "/"
        if flow.request.method != "POST":
            self._serve_page(flow, apex, client_ip, next_path=next_path)
            return

        password = (form.get("password") or [""])[0][:128]
        try:
            result = self.verify(apex, client_ip, password)
        except Exception as exc:
            print(f"fleet-proxy verify failed: {exc}", flush=True)
            self._serve_page(
                flow,
                apex,
                client_ip,
                error="The unlock service is unavailable. Try again in a moment.",
                next_path=next_path,
                status=502,
            )
            return

        if not result.get("ok"):
            error = str(result.get("error") or "Incorrect password")
            self._serve_page(
                flow,
                apex,
                client_ip,
                error=error,
                next_path=next_path,
                status=401,
            )
            return

        token = str(result.get("token") or "")
        expires_at = result.get("expires_at")
        cookie = (
            f"{COOKIE_NAME}={token}; Path=/; Domain={apex}; "
            "HttpOnly; SameSite=Lax"
        )
        if flow.request.scheme == "https":
            cookie += "; Secure"
        headers = {
            "Set-Cookie": cookie,
            "Location": next_path or "/",
            "Cache-Control": "no-store",
        }
        flow.response = http.Response.make(303, b"", headers)
        print(
            f"fleet-proxy unlock allowed domain={apex} client={client_ip} "
            f"expires={expires_at}",
            flush=True,
        )

    @staticmethod
    def _client_ip(flow: http.HTTPFlow) -> str:
        peername = getattr(flow.client_conn, "peername", None)
        if isinstance(peername, tuple) and peername:
            return str(peername[0])
        return ""

    # ------------------------------------------------------------------ page

    def _serve_page(
        self,
        flow: http.HTTPFlow,
        apex: str,
        client_ip: str,
        *,
        error: str = "",
        next_path: str = "/",
        status: int = 200,
    ) -> None:
        message = _escape(self.page_message())
        next_value = _escape(next_path or "/")
        error_html = (
            f'<p class="error" role="alert">{_escape(error)}</p>' if error else ""
        )
        body = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Password required</title>
<style>
  :root {{ color-scheme: dark; }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; min-height: 100vh; display: grid; place-items: center;
    padding: 24px; background: #080b12; color: #e5edf8;
    font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
  }}
  .card {{
    width: min(460px, 100%); border: 1px solid #263449; border-radius: 18px;
    background: rgba(13, 19, 30, .94); box-shadow: 0 24px 70px rgba(0,0,0,.55);
    padding: 28px;
  }}
  .message {{
    margin: 0; color: #e5edf8; font-size: 16px; line-height: 1.55;
    white-space: pre-wrap; overflow-wrap: anywhere;
  }}
  input[type=password] {{
    width: 100%; margin-top: 18px; padding: 12px 13px; border-radius: 10px;
    border: 1px solid #33465f; background: #0a111c; color: #f1f7ff;
    font-size: 15px; outline: none;
  }}
  input[type=password]:focus {{ border-color: #38bdf8; box-shadow: 0 0 0 3px #0ea5e933; }}
  .error {{ margin: 12px 0 0; padding: 10px 12px; border-radius: 9px; background: #3f1720;
    border: 1px solid #7f1d2d; color: #fda4af; font-size: 13px; }}
</style>
</head>
<body>
  <main class="card">
    <p class="message">{message}</p>
    <form method="post" action="/__fleet_unlock" autocomplete="off">
      <input type="hidden" name="next" value="{next_value}">
      <input name="password" type="password" aria-label="Password"
        autocomplete="current-password" autofocus required maxlength="128">
      {error_html}
    </form>
  </main>
</body>
</html>
"""
        flow.response = http.Response.make(
            status,
            body.encode("utf-8"),
            {
                "Content-Type": "text/html; charset=utf-8",
                "Cache-Control": "no-store, no-cache, must-revalidate",
                "Pragma": "no-cache",
                "X-Frame-Options": "DENY",
                "Referrer-Policy": "no-referrer",
            },
        )


addons = [FleetLock()]
