import asyncio

import pytest

from app.serializers import host_public
from app.services.screen import (
    MAX_SESSIONS_TOTAL,
    ScreenError,
    ScreenManager,
    _read_client_message,
    _target_handshake,
)
from app.services.vnc_password import challenge_response


def manager() -> ScreenManager:
    return ScreenManager(ssh=None, inventory=None, secrets=None)


async def test_only_one_viewer_per_host() -> None:
    screen = manager()
    await screen._reserve("h1")
    with pytest.raises(ScreenError, match="another viewer"):
        await screen._reserve("h1")


async def test_global_session_cap() -> None:
    screen = manager()
    for index in range(MAX_SESSIONS_TOTAL):
        await screen._reserve(f"h{index}")
    with pytest.raises(ScreenError, match="too many"):
        await screen._reserve("overflow")


async def test_release_frees_the_slot() -> None:
    screen = manager()
    stats = await screen._reserve("h1")
    await screen._release("h1", stats)
    await screen._reserve("h1")


async def test_manager_reports_stats_for_active_session() -> None:
    screen = manager()
    stats = await screen._reserve("h1")
    stats.down_bytes = 125_000
    snapshot = screen.stats("h1")
    assert snapshot is not None
    assert snapshot["down_bytes"] == 125_000
    assert snapshot["down_bps"] >= 0
    assert screen.stats("missing") is None


def test_serializer_never_exposes_the_stored_password() -> None:
    rec = {
        "id": "h1",
        "display_name": "Test Station",
        "host": "198.51.100.28",
        "username": "operator",
        "auth": {"type": "password", "secret_ref": "h1:password"},
        "screen": {"enabled": True, "port": 5900, "password_ref": "h1:screen"},
    }

    class FakeSecrets:
        def has(self, reference: str) -> bool:
            return reference in {"h1:password", "h1:screen"}

    public = host_public(rec, FakeSecrets())
    assert public["screen"] == {"enabled": True, "port": 5900, "has_password": True}
    assert "password_ref" not in public["screen"]
    assert "h1:screen" not in str(public)


def test_serializer_reports_missing_screen_password() -> None:
    rec = {"id": "h1", "host": "10.0.0.1", "username": "a", "screen": {"enabled": True}}

    class EmptySecrets:
        def has(self, reference: str) -> bool:
            return False

    public = host_public(rec, EmptySecrets())
    assert public["screen"]["enabled"] is True
    assert public["screen"]["has_password"] is False


async def test_target_handshake_authenticates_against_a_fake_server() -> None:
    password = "SamplePw"
    server_init = (1920).to_bytes(2, "big") + (1080).to_bytes(2, "big") + bytes(16) + (4).to_bytes(4, "big") + b"fake"
    recorded: dict = {}

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            writer.write(b"RFB 003.008\n")
            await writer.drain()
            recorded["client_version"] = await reader.readexactly(12)

            writer.write(bytes((1, 2)))  # exactly one security type: VNC auth
            await writer.drain()
            recorded["choice"] = await reader.readexactly(1)

            challenge = bytes(range(16))
            writer.write(challenge)
            await writer.drain()
            recorded["response"] = await reader.readexactly(16)

            writer.write(b"\x00\x00\x00\x00")
            await writer.drain()
            recorded["client_init"] = await reader.readexactly(1)
            writer.write(server_init)
            await writer.drain()
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        try:
            received = await _target_handshake(reader, writer, password)
        finally:
            writer.close()
    finally:
        server.close()
        await server.wait_closed()

    assert recorded["client_version"].startswith(b"RFB 003.008")
    assert recorded["choice"] == b"\x02"
    assert recorded["response"] == challenge_response(password, bytes(range(16)))
    assert recorded["client_init"] == b"\x01"  # shared
    assert received == server_init
    assert int.from_bytes(received[0:2], "big") == 1920


async def test_target_handshake_rejects_wrong_password() -> None:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            writer.write(b"RFB 003.008\n")
            await writer.drain()
            await reader.readexactly(12)
            writer.write(bytes((1, 2)))
            await writer.drain()
            await reader.readexactly(1)
            writer.write(bytes(range(16)))
            await writer.drain()
            await reader.readexactly(16)
            writer.write(b"\x00\x00\x00\x01")  # SecurityResult: failed
            await writer.drain()
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        try:
            with pytest.raises(ScreenError, match="rejected"):
                await _target_handshake(reader, writer, "wrong")
        finally:
            writer.close()
    finally:
        server.close()
        await server.wait_closed()


class FakeStream:
    """Minimal stand-in for WebSocketStream, fed from a byte string."""

    def __init__(self, data: bytes) -> None:
        self._data = data
        self._pos = 0

    async def read_exactly(self, count: int) -> bytes:
        chunk = self._data[self._pos:self._pos + count]
        if len(chunk) != count:
            raise AssertionError(f"stream wanted {count} bytes, {len(chunk)} left")
        self._pos += count
        return chunk


async def test_update_request_is_forwarded() -> None:
    message = bytes((3, 0)) + bytes(8)
    forwarded, kind = await _read_client_message(FakeStream(message))
    assert kind == 3
    assert forwarded == message


async def test_set_encodings_is_forwarded_with_its_list() -> None:
    payload = bytes((2, 0, 0, 2)) + (7).to_bytes(4, "big", signed=True) + (-224).to_bytes(4, "big", signed=True)
    forwarded, kind = await _read_client_message(FakeStream(payload))
    assert kind == 2
    assert forwarded == payload


async def test_set_pixel_format_is_forwarded() -> None:
    payload = bytes((0,)) + bytes(19)
    forwarded, kind = await _read_client_message(FakeStream(payload))
    assert kind == 0
    assert forwarded == payload


async def test_key_event_is_dropped() -> None:
    payload = bytes((4, 1, 0, 0)) + (0xFFEB).to_bytes(4, "big")
    forwarded, kind = await _read_client_message(FakeStream(payload + b"unread"))
    assert kind == 4
    assert forwarded == b""


async def test_pointer_event_is_dropped() -> None:
    payload = bytes((5, 1)) + (20).to_bytes(2, "big") + (1068).to_bytes(2, "big")
    forwarded, kind = await _read_client_message(FakeStream(payload + b"unread"))
    assert kind == 5
    assert forwarded == b""


async def test_client_cut_text_is_dropped() -> None:
    payload = bytes((6, 0, 0, 0)) + (5).to_bytes(4, "big") + b"hello"
    forwarded, kind = await _read_client_message(FakeStream(payload + b"unread"))
    assert kind == 6
    assert forwarded == b""


async def test_extended_clipboard_cut_text_does_not_eat_the_next_message() -> None:
    # Byte-for-byte what noVNC 1.7 sends after connecting: a negative length of
    # -8 means an 8-byte body (flags + empty text), not a 4 GiB body.
    cut_text = bytes.fromhex("06000000" "fffffff8" "1f000001" "00000000")
    request = bytes((3, 1)) + bytes(8)
    stream = FakeStream(cut_text + request)

    forwarded, kind = await _read_client_message(stream)
    assert kind == 6
    assert forwarded == b""

    forwarded, kind = await _read_client_message(stream)
    assert kind == 3
    assert forwarded == request


async def test_oversized_cut_text_is_rejected() -> None:
    payload = bytes((6, 0, 0, 0)) + (0x7FFFFFFF).to_bytes(4, "big", signed=True)
    with pytest.raises(ScreenError, match="oversized"):
        await _read_client_message(FakeStream(payload))


async def test_desktop_resize_is_dropped() -> None:
    # type + padding + width + height + screens + padding + one 16-byte screen
    payload = (
        bytes((251, 0))
        + (1920).to_bytes(2, "big")
        + (1080).to_bytes(2, "big")
        + bytes((1, 0))
        + bytes(16)
    )
    forwarded, kind = await _read_client_message(FakeStream(payload + b"unread"))
    assert kind == 251
    assert forwarded == b""


async def test_xvp_operation_is_dropped() -> None:
    payload = bytes((250, 0, 1, 2))
    forwarded, kind = await _read_client_message(FakeStream(payload + b"unread"))
    assert kind == 250
    assert forwarded == b""


async def test_fence_is_forwarded_without_eating_the_next_message() -> None:
    fence = bytes((248, 0, 0, 0)) + (0).to_bytes(4, "big") + bytes((3,)) + b"abc"
    request = bytes((3, 1)) + bytes(8)
    stream = FakeStream(fence + request)

    forwarded, kind = await _read_client_message(stream)
    assert kind == 248
    assert forwarded == fence

    forwarded, kind = await _read_client_message(stream)
    assert kind == 3
    assert forwarded == request


async def test_unsupported_client_message_is_rejected() -> None:
    with pytest.raises(ScreenError, match="unsupported"):
        await _read_client_message(FakeStream(bytes((99,))))
