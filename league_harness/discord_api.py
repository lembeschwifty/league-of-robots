"""The two ways a Discord bot talks to Discord, with the standard library only
(ADR-023): `Api` for requests, `Gateway` for the connection that makes a bot
show as online and brings in messages.

A bot token works like a password. It is never part of an error or a printout.
"""

import base64
import email.utils
import hashlib
import json
import os
import socket
import ssl
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

API = "https://discord.com/api/v10"
GATEWAY = "wss://gateway.discord.gg/?v=10&encoding=json"
AGENT = "DiscordBot (league-harness, 1.0)"
MAX_WAIT_SECONDS = 120.0
GUILDS, GUILD_MESSAGES, MESSAGE_CONTENT = 1 << 0, 1 << 9, 1 << 15
# Close codes after which trying again cannot help, and what to do instead.
FATAL = {
    4004: "Discord does not accept its token; make a new one with Reset Token",
    4010: "Discord refused the connection (invalid shard)",
    4011: "Discord refused the connection (sharding required)",
    4012: "Discord no longer supports this version of its API",
    4013: "Discord refused the connection (invalid intents)",
    4014: "Message Content Intent is off; turn it on on the bot's Bot page",
}


class ApiError(Exception):
    """Discord refused or could not be reached. `status` is 0 if unreachable."""

    def __init__(self, reason: str, status: int = 0, code: int = 0):
        super().__init__(reason)
        self.status, self.code = status, code


class NotActive(Exception):
    """This copy may not act now, because another one may be active."""


class Api:
    """Requests as one bot. `guard` is asked before every request that changes
    something, so that a copy that lost its turn stays quiet."""

    def __init__(self, token: str, guard: Callable[[], bool] = lambda: True):
        self._token, self._guard = token, guard

    def get(self, path: str, **query: Any) -> Any:
        return self.call("GET", path, query=query)[0]

    def call(self, method: str, path: str, body: dict[str, Any] | None = None,
             query: dict[str, Any] | None = None, tries: int = 4,
             timeout: float = 15, guarded: bool = True) -> tuple[Any, float]:
        """Returns Discord's answer and Discord's own time of it."""
        url = API + path + ("?" + urllib.parse.urlencode(query) if query else "")
        data = json.dumps(body).encode("utf-8") if body is not None else None
        for attempt in range(1, tries + 1):
            if guarded and method != "GET" and not self._guard():
                raise NotActive()
            req = urllib.request.Request(url, data=data, method=method, headers={
                "Authorization": f"Bot {self._token}", "User-Agent": AGENT,
                "Content-Type": "application/json"})
            if data is None and method != "GET":
                req.add_header("Content-Length", "0")
            wait = min(30.0, 2.0 ** attempt)
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    raw = resp.read()
                    return (json.loads(raw) if raw else None,
                            _server_time(resp.headers.get("Date")))
            except urllib.error.HTTPError as e:
                status, code, wait_for = e.code, 0, e.headers.get("Retry-After")
                try:
                    code = int(json.load(e).get("code") or 0)
                except (OSError, ValueError, TypeError, AttributeError):
                    pass
                error = ApiError(f"HTTP {status}", status, code)
                if status == 429:
                    try:
                        wait = float(wait_for or 1) + 0.1
                    except ValueError:
                        wait = 1.0
                    if wait > MAX_WAIT_SECONDS:
                        raise error from None
                elif status < 500:
                    raise error from None
            except (OSError, ValueError) as e:
                error = ApiError(f"Discord could not be reached ({type(e).__name__})")
            if attempt == tries:
                raise error
            time.sleep(wait)
        raise ApiError("no attempt was made")

    def post(self, channel: str, text: str, reply_to: str = "",
             mention: str = "", quiet: bool = False) -> dict[str, Any]:
        """Post one message. Only the person in `mention` can be notified."""
        body: dict[str, Any] = {
            "content": text[:2000],
            "allowed_mentions": {"parse": [], "users": [mention] if mention else [],
                                 "replied_user": False},
            "flags": (1 << 2) | ((1 << 12) if quiet else 0),
            # A retry after a lost answer must not post a second time.
            "nonce": os.urandom(12).hex(), "enforce_nonce": True}
        if reply_to:
            body["message_reference"] = {"message_id": reply_to,
                                         "fail_if_not_exists": False}
        return self.call("POST", f"/channels/{channel}/messages", body)[0]

    def pin(self, channel: str, message: str) -> None:
        self.call("PUT", f"/channels/{channel}/messages/pins/{message}")

    def pins(self, channel: str) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        query: dict[str, Any] = {"limit": 50}
        while True:
            page = self.get(f"/channels/{channel}/messages/pins", **query)
            items = page.get("items") or []
            found += [i["message"] for i in items]
            if not items or not page.get("has_more"):
                return found
            query["before"] = items[-1]["pinned_at"]


def _server_time(date: str | None) -> float:
    try:
        return email.utils.parsedate_to_datetime(date or "").timestamp()
    except ValueError:
        return time.time()


class Closed(Exception):
    def __init__(self, code: int = 0):
        super().__init__(f"closed ({code})")
        self.code = code


class WebSocket:
    """A small WebSocket client: what the gateway needs and no more."""

    def __init__(self, url: str, timeout: float = 20):
        parts = urllib.parse.urlsplit(url)
        secure = parts.scheme == "wss"
        host = parts.hostname or ""
        self._sock: Any = socket.create_connection(
            (host, parts.port or (443 if secure else 80)), timeout)
        try:
            if secure:
                self._sock = ssl.create_default_context().wrap_socket(
                    self._sock, server_hostname=host)
            key = base64.b64encode(os.urandom(16)).decode()
            self._sock.sendall(
                (f"GET {parts.path or '/'}?{parts.query} HTTP/1.1\r\n"
                 f"Host: {parts.netloc}\r\nUpgrade: websocket\r\n"
                 f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                 f"Sec-WebSocket-Version: 13\r\nUser-Agent: {AGENT}\r\n\r\n").encode())
            self._buffer, self._parts = b"", b""
            while b"\r\n\r\n" not in self._buffer:
                self._more()
            head, self._buffer = self._buffer.split(b"\r\n\r\n", 1)
            accept = base64.b64encode(hashlib.sha1(
                (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
            if b" 101 " not in head.split(b"\r\n")[0] + b" " or accept not in head:
                raise Closed()
        except BaseException:
            self._sock.close()
            raise

    def _more(self) -> None:
        data = self._sock.recv(65536)
        if not data:
            raise Closed()
        self._buffer += data

    def _frame(self) -> tuple[int, bool, bytes] | None:
        """The next whole frame in the buffer, if it is there yet."""
        buf = self._buffer
        if len(buf) < 2:
            return None
        size, at = buf[1] & 127, 2
        if size > 125:
            width = 2 if size == 126 else 8
            if len(buf) < 2 + width:
                return None
            size, at = int.from_bytes(buf[2:2 + width], "big"), 2 + width
        if len(buf) < at + size:
            return None
        self._buffer = buf[at + size:]
        return buf[0] & 15, bool(buf[0] & 128), buf[at:at + size]

    def receive(self, timeout: float) -> str | None:
        """The next message, or None if none came in time."""
        until = time.monotonic() + timeout
        while True:
            frame = self._frame()
            if frame is None:
                left = until - time.monotonic()
                if left <= 0:
                    return None
                self._sock.settimeout(left)
                try:
                    self._more()
                except TimeoutError:
                    return None
                continue
            kind, last, data = frame
            if kind == 8:
                raise Closed(struct.unpack("!H", data[:2])[0] if len(data) > 1 else 0)
            if kind == 9:
                self._send(10, data)
            elif kind in (0, 1, 2):
                self._parts += data
                if last:
                    whole, self._parts = self._parts, b""
                    return whole.decode("utf-8")

    def send(self, text: str) -> None:
        self._send(1, text.encode("utf-8"))

    def _send(self, kind: int, data: bytes) -> None:
        size = len(data)
        head = bytes([128 | kind])
        if size < 126:
            head += bytes([128 | size])
        elif size < 65536:
            head += bytes([128 | 126]) + struct.pack("!H", size)
        else:
            head += bytes([128 | 127]) + struct.pack("!Q", size)
        mask = os.urandom(4)
        self._sock.settimeout(20)
        self._sock.sendall(head + mask + bytes(
            b ^ mask[i % 4] for i, b in enumerate(data)))

    def close(self) -> None:
        try:
            self._send(8, struct.pack("!H", 1000))
        except OSError:
            pass
        self._sock.close()


class Gateway(threading.Thread):
    """Keeps one bot online, shown as idle. `on_message` gets each message and
    `on_ready` is called after every (re)connection, when messages may have
    been missed."""

    GOOD_SESSION = 600.0  # seconds; a shorter one lengthens the next pause
    PAUSE = 5.0

    def __init__(self, name: str, token: str, intents: int = GUILDS,
                 on_message: Callable[[dict[str, Any]], None] | None = None,
                 on_ready: Callable[[], None] | None = None):
        super().__init__(name=f"gateway-{name}", daemon=True)
        self._token, self._intents = token, intents
        self._on_message, self._on_ready = on_message, on_ready
        self._halt = threading.Event()
        self.ready = threading.Event()
        self.problem = ""  # set when the bot cannot come online

    def stop(self) -> None:
        self._halt.set()

    def run(self) -> None:
        pause = self.PAUSE
        while not self._halt.is_set():
            began = time.monotonic()
            try:
                self._session()
            except Closed as e:
                if e.code in FATAL:
                    self.problem = FATAL[e.code]
                    return
            except (OSError, ValueError, KeyError, TypeError):
                pass
            finally:
                self.ready.clear()
            # Discord allows 1,000 new connections a day and resets the token
            # of a bot that goes over, so quick failures wait longer and longer.
            if time.monotonic() - began >= self.GOOD_SESSION:
                pause = self.PAUSE
            self._halt.wait(pause)
            pause = min(300.0, pause * 2)

    def _session(self) -> None:
        ws = WebSocket(GATEWAY)
        try:
            hello = json.loads(ws.receive(20) or "{}")
            every = hello["d"]["heartbeat_interval"] / 1000
            ws.send(json.dumps({"op": 2, "d": {
                "token": self._token, "intents": self._intents,
                "properties": {"os": os.name, "browser": "league-harness",
                               "device": "league-harness"},
                "presence": {"status": "idle", "activities": [], "since": None,
                             "afk": False}}}))
            seq, answered, beat = None, True, time.monotonic() + every * 0.5
            while not self._halt.is_set():
                left = beat - time.monotonic()
                if left <= 0:
                    if not answered:
                        return  # the line is dead: connect again
                    ws.send(json.dumps({"op": 1, "d": seq}))
                    answered, beat = False, time.monotonic() + every
                    continue
                raw = ws.receive(min(left, 1.0))
                if raw is None:
                    continue
                event = json.loads(raw)
                op = event.get("op")
                if event.get("s") is not None:
                    seq = event["s"]
                if op == 11:
                    answered = True
                elif op == 1:
                    ws.send(json.dumps({"op": 1, "d": seq}))
                elif op in (7, 9):
                    return
                elif op == 0 and event.get("t") == "READY":
                    self.ready.set()
                    if self._on_ready:
                        self._on_ready()
                elif op == 0 and event.get("t") == "MESSAGE_CREATE" and self._on_message:
                    self._on_message(event["d"])
        finally:
            ws.close()
