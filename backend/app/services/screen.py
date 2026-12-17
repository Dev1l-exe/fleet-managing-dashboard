"""Live, view-only screen viewing over an SSH tunnel.

The browser gets a plain RFB byte stream over a dashboard WebSocket. This
service is the man in the middle:

    browser --ws--> dashboard --ssh direct-tcpip--> 127.0.0.1:5900 (UltraVNC)

Neutralising the VNC password is the point of being in the middle: this side
completes the real VNC authentication with the target using the stored
view-only password, then presents "security type None" to the browser. The
password therefore never reaches any LAN device, and the target's own
view-only settings remain the authority.

Read-only is enforced in two independent places. The target applies its
view-only password (``passwd2``) to this connection, so UltraVNC itself ignores
anything that looks like input. This service also refuses to relay client input
messages (key, pointer and clipboard), so a viewer cannot type or click even if
the target is later misconfigured. noVNC additionally runs in ``viewOnly``
mode. Three layers, none of which depend on the others.
"""
from __future__ import annotations

import asyncio
import logging
import socket
import time
from dataclasses import dataclass
from typing import Optional

import asyncssh
from fastapi import WebSocket, WebSocketDisconnect

from app.services.ssh import SSHError
from app.services.vnc_password import challenge_response

log = logging.getLogger(__name__)

SERVER_VERSION = b"RFB 003.008\n"
HANDSHAKE_TIMEOUT = 20.0
MAX_SESSIONS_PER_HOST = 1
MAX_SESSIONS_TOTAL = 4

CLOSE_UNAUTHORIZED = 4401
CLOSE_NOT_ENABLED = 4404
CLOSE_NO_PASSWORD = 4403
CLOSE_BUSY = 4409
CLOSE_FAILED = 4500

# Client-to-server RFB message types, framed so input can be dropped on purpose.
CLIENT_SET_PIXEL_FORMAT = 0
CLIENT_SET_ENCODINGS = 2
CLIENT_FRAMEBUFFER_UPDATE_REQUEST = 3
CLIENT_KEY_EVENT = 4
CLIENT_POINTER_EVENT = 5
CLIENT_CUT_TEXT = 6
CLIENT_ENABLE_CONTINUOUS_UPDATES = 150
CLIENT_FENCE = 248
CLIENT_XVP_OP = 250
CLIENT_SET_DESKTOP_SIZE = 251
INPUT_MESSAGE_TYPES = frozenset({CLIENT_KEY_EVENT, CLIENT_POINTER_EVENT, CLIENT_CUT_TEXT})

# Clipboard bodies are dropped, never forwarded, so cap how much we will read
# before deciding a client is not speaking RFB sensibly.
MAX_CUT_TEXT_BYTES = 8 * 1024 * 1024


class ScreenError(Exception):
    """A screen session could not be established."""


@dataclass
class ScreenStats:
    host_id: str
    started_at: float
    down_bytes: int = 0
    up_bytes: int = 0

    def snapshot(self) -> dict:
        elapsed = max(time.monotonic() - self.started_at, 0.001)
        return {
            "host_id": self.host_id,
            "duration_seconds": round(elapsed, 1),
            "down_bytes": self.down_bytes,
            "up_bytes": self.up_bytes,
            # bits per second, the unit people compare against link speeds
            "down_bps": int(self.down_bytes * 8 / elapsed),
            "up_bps": int(self.up_bytes * 8 / elapsed),
        }


class WebSocketStream:
    """Byte stream over a WebSocket, so RFB can be read with exact reads."""

    def __init__(self, websocket: WebSocket) -> None:
        self._ws = websocket
        self._buffer = bytearray()

    async def read_exactly(self, count: int) -> bytes:
        while len(self._buffer) < count:
            message = await self._ws.receive()
            if message["type"] == "websocket.disconnect":
                raise ScreenError("viewer disconnected")
            chunk = message.get("bytes")
            if chunk is None:
                text = message.get("text")
                if text is None:
                    continue
                chunk = text.encode("latin-1", "replace")
            self._buffer.extend(chunk)
        data = bytes(self._buffer[:count])
        del self._buffer[:count]
        return data

    async def write(self, data: bytes) -> None:
        await self._ws.send_bytes(data)


async def _target_handshake(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, password: str) -> bytes:
    """Authenticate with the VNC server and return its ServerInit bytes."""
    version = await asyncio.wait_for(reader.readexactly(12), HANDSHAKE_TIMEOUT)
    if not version.startswith(b"RFB "):
        raise ScreenError("target did not speak RFB")

    writer.write(SERVER_VERSION)
    await writer.drain()

    count = (await asyncio.wait_for(reader.readexactly(1), HANDSHAKE_TIMEOUT))[0]
    if count == 0:
        length = int.from_bytes(await asyncio.wait_for(reader.readexactly(4), HANDSHAKE_TIMEOUT), "big")
        reason = (await asyncio.wait_for(reader.readexactly(length), HANDSHAKE_TIMEOUT)).decode("utf-8", "replace")
        raise ScreenError(f"target refused connection: {reason}")

    offered = await asyncio.wait_for(reader.readexactly(count), HANDSHAKE_TIMEOUT)
    if 2 not in offered:
        raise ScreenError("target does not offer VNC password authentication")

    writer.write(bytes((2,)))
    await writer.drain()

    challenge = await asyncio.wait_for(reader.readexactly(16), HANDSHAKE_TIMEOUT)
    writer.write(challenge_response(password, challenge))
    await writer.drain()

    result = int.from_bytes(await asyncio.wait_for(reader.readexactly(4), HANDSHAKE_TIMEOUT), "big")
    if result != 0:
        if result == 1:
            raise ScreenError("target rejected the view-only password")
        raise ScreenError(f"target returned security failure {result}")

    # shared = 1: viewing must never displace another viewer
    writer.write(bytes((1,)))
    await writer.drain()

    header = await asyncio.wait_for(reader.readexactly(24), HANDSHAKE_TIMEOUT)
    name_length = int.from_bytes(header[20:24], "big")
    name = b""
    if name_length:
        name = await asyncio.wait_for(reader.readexactly(name_length), HANDSHAKE_TIMEOUT)
    return header + name


async def _client_handshake(stream: WebSocketStream, server_init: bytes) -> None:
    """Present the already-authenticated stream to the browser as security type None."""
    await stream.write(SERVER_VERSION)
    version = await stream.read_exactly(12)

    if version >= b"RFB 003.007":
        await stream.write(bytes((1, 1)))  # one security type: None
        choice = await stream.read_exactly(1)
        if choice[0] != 1:
            raise ScreenError("viewer selected an unsupported security type")
        await stream.write(b"\x00\x00\x00\x00")  # SecurityResult: OK
        await stream.read_exactly(1)  # ClientInit
    else:
        await stream.write(b"\x00\x00\x00\x01")  # RFB 3.3 security type: None
        await stream.read_exactly(1)  # ClientInit

    await stream.write(server_init)


async def _read_client_message(stream: WebSocketStream) -> tuple[bytes, int]:
    """Read exactly one framed client message.

    Returns the bytes to forward (empty when the message is input) and its
    type. Input messages are consumed but never relayed.
    """
    kind = (await stream.read_exactly(1))[0]

    if kind == CLIENT_SET_PIXEL_FORMAT:
        return bytes((kind,)) + await stream.read_exactly(19), kind
    if kind == CLIENT_SET_ENCODINGS:
        rest = await stream.read_exactly(3)
        count = int.from_bytes(rest[1:3], "big")
        return bytes((kind,)) + rest + await stream.read_exactly(4 * count), kind
    if kind == CLIENT_FRAMEBUFFER_UPDATE_REQUEST:
        return bytes((kind,)) + await stream.read_exactly(9), kind
    if kind == CLIENT_ENABLE_CONTINUOUS_UPDATES:
        return bytes((kind,)) + await stream.read_exactly(9), kind
    if kind == CLIENT_FENCE:
        # type + padding(3) + flags(4) + length(1) + payload
        rest = await stream.read_exactly(8)
        length = rest[7]
        return bytes((kind,)) + rest + await stream.read_exactly(length), kind
    if kind == CLIENT_SET_DESKTOP_SIZE:
        # type + padding(1) + width(2) + height(2) + screens(1) + padding(1)
        rest = await stream.read_exactly(7)
        screens = rest[5]
        # A desktop resize is a control action, so consume it without forwarding.
        await stream.read_exactly(16 * screens)
        return b"", kind
    if kind == CLIENT_XVP_OP:
        # XVP can shut down or reboot the remote PC, so never relay it.
        await stream.read_exactly(3)
        return b"", kind
    if kind == CLIENT_KEY_EVENT:
        await stream.read_exactly(7)
        return b"", kind
    if kind == CLIENT_POINTER_EVENT:
        await stream.read_exactly(5)
        return b"", kind
    if kind == CLIENT_CUT_TEXT:
        rest = await stream.read_exactly(7)
        # TigerVNC's extended clipboard (offered by noVNC as pseudo-encoding
        # 0xc0a1e5ce) uses a negative length: the body is -length bytes and
        # starts with a 4-byte flags word. Reading that field as unsigned asks
        # for ~4 GiB and swallows every later client message, so the viewer
        # sends its first update request and then goes silent forever.
        length = int.from_bytes(rest[3:7], "big", signed=True)
        body = -length if length < 0 else length
        if body > MAX_CUT_TEXT_BYTES:
            raise ScreenError("viewer sent an oversized clipboard message")
        if body:
            await stream.read_exactly(body)
        return b"", kind

    raise ScreenError(f"viewer sent an unsupported message type {kind}")


class ScreenManager:
    """Owns live screen sessions and their accounting."""

    def __init__(self, ssh, inventory, secrets) -> None:
        self._ssh = ssh
        self._inventory = inventory
        self._secrets = secrets
        self._sessions: dict[str, ScreenStats] = {}
        self._lock = asyncio.Lock()

    async def _reserve(self, host_id: str) -> ScreenStats:
        async with self._lock:
            if len(self._sessions) >= MAX_SESSIONS_TOTAL:
                raise ScreenError("too many screen viewers are already open")
            if sum(1 for sid in self._sessions if sid == host_id) >= MAX_SESSIONS_PER_HOST:
                raise ScreenError("another viewer is already watching this host")
            stats = ScreenStats(host_id=host_id, started_at=time.monotonic())
            self._sessions[host_id] = stats
            return stats

    async def _release(self, host_id: str, stats: ScreenStats) -> None:
        async with self._lock:
            if self._sessions.get(host_id) is stats:
                del self._sessions[host_id]

    def stats(self, host_id: str) -> Optional[dict]:
        stats = self._sessions.get(host_id)
        return stats.snapshot() if stats else None

    def screen_config(self, rec: dict) -> dict:
        screen = rec.get("screen") or {}
        return {
            "enabled": bool(screen.get("enabled")),
            "port": int(screen.get("port", 5900)),
            "password_ref": screen.get("password_ref"),
        }

    async def handle(self, websocket: WebSocket, rec: dict) -> None:
        host_id = rec.get("id") or ""
        config = self.screen_config(rec)

        if not config["enabled"]:
            await websocket.accept()
            await websocket.close(code=CLOSE_NOT_ENABLED, reason="Screen view is not enabled for this host")
            return

        password = self._secrets.get(config["password_ref"]) if config["password_ref"] else None
        if not password:
            await websocket.accept()
            await websocket.close(code=CLOSE_NO_PASSWORD, reason="No view-only password stored for this host")
            return

        try:
            stats = await self._reserve(host_id)
        except ScreenError as exc:
            await websocket.accept()
            await websocket.close(code=CLOSE_BUSY, reason=str(exc))
            return

        await websocket.accept()
        conn: Optional[asyncssh.SSHClientConnection] = None
        listener = None
        writer: Optional[asyncio.StreamWriter] = None
        try:
            conn, listener = await self._ssh.forward_tcp(rec, "127.0.0.1", config["port"])
            reader, writer = await asyncio.open_connection("127.0.0.1", listener.get_port())
            sock = writer.get_extra_info("socket")
            if sock is not None:
                try:
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                except OSError:
                    pass

            server_init = await _target_handshake(reader, writer, password)
            stream = WebSocketStream(websocket)
            await _client_handshake(stream, server_init)

            await self._pump(stream, reader, writer, stats)
        except ScreenError as exc:
            log.info("screen session for %s ended: %s", host_id, exc)
            await _safe_close(websocket, CLOSE_FAILED, str(exc))
        except SSHError as exc:
            log.info("screen session for %s failed: %s", host_id, exc)
            await _safe_close(websocket, CLOSE_FAILED, str(exc))
        except (asyncio.TimeoutError,) as exc:
            log.warning("screen session for %s failed: target did not answer in time (%r)", host_id, exc)
            await _safe_close(websocket, CLOSE_FAILED, "The remote screen did not answer in time")
        except (asyncssh.Error, OSError) as exc:
            log.warning("screen session for %s failed: %s", host_id, exc or type(exc).__name__)
            await _safe_close(websocket, CLOSE_FAILED, "Could not reach the remote screen")
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001
            log.exception("screen session for %s crashed", host_id)
            await _safe_close(websocket, CLOSE_FAILED, "Screen session failed")
        finally:
            if writer is not None:
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass
            if listener is not None:
                try:
                    listener.close()
                except Exception:
                    pass
            if conn is not None:
                conn.close()
                try:
                    await conn.wait_closed()
                except Exception:
                    pass
            await self._release(host_id, stats)
            log.info("screen session for %s closed (%s)", host_id, stats.snapshot())

    async def _pump(
        self,
        stream: WebSocketStream,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        stats: ScreenStats,
    ) -> None:
        kinds: dict[int, int] = {}

        async def client_to_target() -> None:
            while True:
                payload, kind = await _read_client_message(stream)
                kinds[kind] = kinds.get(kind, 0) + 1
                if not payload:
                    # Dropped input (key / pointer / clipboard / resize).
                    continue
                stats.up_bytes += len(payload)
                writer.write(payload)
                await writer.drain()

        async def target_to_client() -> None:
            while True:
                data = await reader.read(65536)
                if not data:
                    raise ScreenError("target closed the connection")
                stats.down_bytes += len(data)
                await stream.write(data)

        async def heartbeat() -> None:
            # A viewer that stops asking for updates looks identical to a frozen
            # desktop in the UI, so record which direction went quiet.
            last_down = stats.down_bytes
            last_up = stats.up_bytes
            while True:
                await asyncio.sleep(5)
                down = stats.down_bytes - last_down
                up = stats.up_bytes - last_up
                last_down, last_up = stats.down_bytes, stats.up_bytes
                log.info(
                    "screen %s: 5s down=%d up=%d messages=%s",
                    stats.host_id,
                    down,
                    up,
                    ",".join(f"{kind}:{kinds[kind]}" for kind in sorted(kinds)) or "-",
                )

        tasks = {
            asyncio.create_task(client_to_target(), name="screen-up"),
            asyncio.create_task(target_to_client(), name="screen-down"),
            asyncio.create_task(heartbeat(), name="screen-stats"),
        }
        try:
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

        for task in done:
            error = task.exception()
            if error is not None:
                raise error
        raise ScreenError("screen stream ended")


async def _safe_close(websocket: WebSocket, code: int, reason: str) -> None:
    try:
        await websocket.close(code=code, reason=reason[:120])
    except Exception:
        pass
