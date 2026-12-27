"""One HTTP/1.1 request to a local model server, over a Unix socket or a loopback address.

There is no connection reuse, no redirect, no proxy, no name lookup and no compression. The response is framed strictly:
anything that two readers could understand in two ways is a failure of the backend. Every byte count has a limit.
"""

from __future__ import annotations

import asyncio
import errno
import re
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any

from ...core.cancel import Cancelled, CancelToken, guarded
from ..errors import InferenceError

_MAX_HEAD = 16 * 1024
_PIECE = 64 * 1024
_STATUS = re.compile(rb"HTTP/1\.([01]) ([1-5][0-9]{2})(?: [\t\x20-\x7e\x80-\xff]*)?")
_FIELD = re.compile(rb"([!#$%&'*+.^_`|~0-9A-Za-z-]+):[ \t]*([\t\x20-\x7e\x80-\xff]*?)[ \t]*")
_CHUNK = re.compile(rb"([0-9A-Fa-f]{1,12})(?:[ \t]*;[\t\x20-\x7e\x80-\xff]*)?")
_LENGTH = re.compile(rb"[0-9]{1,15}")
_ABSENT = {errno.ECONNREFUSED, errno.ENOENT}


def _broken(detail: str) -> InferenceError:
    return InferenceError("backend_error", detail)


class Response:
    """status, and the body through piece() or read()."""

    def __init__(self, reader: asyncio.StreamReader) -> None:
        self._reader = reader
        self.status = 0
        self._version = b"1"
        self._fields: dict[bytes, list[bytes]] = {}
        self._kind: str | None = None
        self._left = 0
        self._after_chunk = False

    async def _line(self) -> bytes:
        try:
            return (await self._reader.readuntil(b"\r\n"))[:-2]
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            raise _broken("bad http framing") from None

    async def read_head(self) -> None:
        """An interim 1xx answer is passed over. A server that wants to switch protocols is refused."""
        for _ in range(8):
            m = _STATUS.fullmatch(await self._line())
            if m is None:
                raise _broken("bad http response")
            self._version, self.status, self._fields = m[1], int(m[2]), {}
            await self._read_fields()
            if self.status >= 200:
                return
            if self.status == 101:
                break
        raise _broken("bad http response")

    async def _read_fields(self) -> None:
        size = 0
        while line := await self._line():
            size += len(line) + 2
            m = _FIELD.fullmatch(line)
            if m is None or size > _MAX_HEAD:
                raise _broken("bad http header")
            self._fields.setdefault(m[1].lower(), []).append(m[2])

    def _framing(self) -> tuple[str, int]:
        coding, length = self._fields.get(b"transfer-encoding"), self._fields.get(b"content-length")
        if self.status in (204, 304):
            return "length", 0
        if coding is not None:
            # With both, or on HTTP/1.0, two readers could see two different bodies.
            if length is not None or self._version == b"0" or [c.lower() for c in coding] != [b"chunked"]:
                raise _broken("bad http framing")
            return "chunked", 0
        if length is not None:
            if len(length) != 1 or not _LENGTH.fullmatch(length[0]):
                raise _broken("bad http framing")
            return "length", int(length[0])
        return "close", 0

    async def piece(self) -> bytes:
        """The next part of the body, or nothing at its end. A body that ends too early is an error."""
        if self._kind is None:
            self._kind, self._left = self._framing()
        if self._kind == "close":
            return await self._reader.read(_PIECE)
        if self._kind == "chunked" and not self._left:
            await self._next_chunk()
        if not self._left:
            return b""
        data = await self._reader.read(min(self._left, _PIECE))
        if not data:
            raise _broken("stream broke")
        self._left -= len(data)
        return data

    async def _next_chunk(self) -> None:
        if self._after_chunk and await self._line():
            raise _broken("bad http framing")
        m = _CHUNK.fullmatch(await self._line())
        if m is None:
            raise _broken("bad http framing")
        self._left, self._after_chunk = int(m[1], 16), True
        if not self._left:
            await self._read_fields()  # trailers mean nothing here
            self._kind = "length"

    async def read(self, cap: int) -> bytes:
        parts, n = [], 0
        while data := await self.piece():
            n += len(data)
            if n > cap:
                raise InferenceError("malformed_output", "response too large")
            parts.append(data)
        return b"".join(parts)


async def _open(target: dict[str, Any]) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    if "socketPath" in target:
        return await asyncio.open_unix_connection(target["socketPath"], limit=_MAX_HEAD)
    reader, writer = await asyncio.open_connection(target["host"], target["port"], limit=_MAX_HEAD)
    peer = writer.get_extra_info("peername")
    if not peer or peer[0] != target["host"]:
        writer.transport.abort()
        raise InferenceError("remote_denied", "peer is not the endpoint")
    return reader, writer


def _host(target: dict[str, Any]) -> str:
    if "socketPath" in target:
        return "localhost"
    return f"[{target['host']}]:{target['port']}" if ":" in target["host"] else f"{target['host']}:{target['port']}"


async def _exchange[T](target: dict[str, Any], method: str, path: str, body: bytes | None, on_response: Callable[[Response], Awaitable[T]]) -> T:
    head = [f"{method} {path} HTTP/1.1", f"host: {_host(target)}", "connection: close", "accept: application/json, text/event-stream"]
    if body is not None:
        head += ["content-type: application/json", f"content-length: {len(body)}"]
    reader, writer = await _open(target)
    try:
        writer.write("\r\n".join([*head, "", ""]).encode("ascii") + (body or b""))
        response = Response(reader)
        await response.read_head()
        return await on_response(response)
    finally:
        # A model server stops working for a closed connection, so nothing is flushed or kept.
        writer.transport.abort()
        with suppress(Exception):
            await writer.wait_closed()


async def request[T](
    target: dict[str, Any], *, method: str = "GET", path: str, body: bytes | None = None, signal: CancelToken | None = None,
    on_response: Callable[[Response], Awaitable[T]],
) -> T:
    """A cancelled token closes the connection before this returns."""
    if signal is not None and signal.cancelled:
        raise InferenceError("cancelled")
    try:
        return await guarded(_exchange(target, method, path, body, on_response), signal)
    except Cancelled:
        raise InferenceError("cancelled") from None
    except InferenceError:
        raise
    except OSError as e:
        absent = e.errno in _ABSENT
        raise InferenceError("backend_unavailable" if absent else "backend_error", errno.errorcode.get(e.errno or 0, "connection failed")) from None
