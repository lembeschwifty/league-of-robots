"""Show the team chat in a Discord channel (ADR-021).

One channel webhook is enough: Discord lets a webhook choose the name and
picture of every message, so each robot appears as itself. It only posts.
Nothing written in Discord comes back to the robots.

The webhook address works like a password. It is read from
LEAGUE_DISCORD_WEBHOOK and never appears in an error, a file or a prompt.
"""

import json
import os
import queue
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

WEBHOOK_ENV = "LEAGUE_DISCORD_WEBHOOK"
MESSAGE_LIMIT = 2000
AVATARS = ("https://raw.githubusercontent.com/lembeschwifty/league-of-robots/"
           "main/docs/assets/robots/{role}.png")
AVATAR_ROLES = frozenset({
    "architect", "implementer", "tester", "reviewer", "security", "ux", "qa",
    "uat", "devops", "techwriter", "supervisor", "council"})
HARNESS_NAME = "League of Robots"
SUPPRESS_EMBEDS = 1 << 2
SUPPRESS_NOTIFICATIONS = 1 << 12
# Only these statuses may ring the owner's phone.
NOTIFY_EVENTS = frozenset({"sign-off", "complete", "blocked", "stopped"})
MAX_ATTEMPTS = 5
CLOSE_TIMEOUT_SECONDS = 60


class DiscordError(Exception):
    """The webhook cannot be used; the message never contains its address."""


def _split(text: str, limit: int) -> list[str]:
    """Cut a long message at a line or word end, never above the limit."""
    parts = []
    while len(text) > limit:
        cut = max(text.rfind("\n", 1, limit), text.rfind(" ", 1, limit))
        cut = cut if cut > limit // 2 else limit
        parts.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    return parts + [text]


def _literal(text: str) -> str:
    """Keep paths and names readable: outside `code`, Discord would swallow
    the backslash of D:\\ and underline __init__."""
    parts = re.split(r"(```.*?```|`[^`\n]+`)", text, flags=re.S)
    return "".join(p if i % 2 else p.replace("\\", "\\\\").replace("__", r"\_\_")
                   for i, p in enumerate(parts))


def _username(name: str) -> str:
    """Discord refuses names with these words, and names over 80 characters."""
    name = re.sub(r"discord|clyde", "robot", name, flags=re.I).strip()
    return name[:80] or HARNESS_NAME


def to_payloads(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """The Discord messages for one chat entry."""
    if entry.get("event") == "replying":
        return []  # the answer follows; announcing each one doubles the chat
    base: dict[str, Any] = {
        # A robot's text can never ping @everyone or a person.
        "allowed_mentions": {"parse": []},
        "flags": SUPPRESS_EMBEDS}
    if entry["kind"] == "message":
        base["username"] = _username(entry["name"])
        if entry["role"] in AVATAR_ROLES:
            base["avatar_url"] = AVATARS.format(role=entry["role"])
        head = f"**@{entry['to_name']}** " if entry.get("to_name") else ""
        text = head + _literal(entry["text"])
    else:
        base["username"] = HARNESS_NAME
        text = entry["text"]
        if entry["event"] not in NOTIFY_EVENTS:
            base["flags"] |= SUPPRESS_NOTIFICATIONS
            text = f"-# {' '.join(text.split())}"  # small grey line
        else:
            text = f"**{text}**"
    return [{**base, "content": part} for part in _split(text, MESSAGE_LIMIT)]


class DiscordChat:
    """Posts chat entries in order, in the background. Trouble with Discord
    never stops or slows a mission: the chat is also saved in the run folder."""

    def __init__(self, url: str):
        parts = urllib.parse.urlsplit(url.strip())
        host = parts.hostname or ""
        if (parts.scheme != "https"
                or not re.fullmatch(r"(?:(?:ptb|canary)\.)?discord(?:app)?\.com", host)
                or not re.fullmatch(r"/api/(?:v\d+/)?webhooks/\d+/[\w-]+/?", parts.path)):
            raise DiscordError(
                f"{WEBHOOK_ENV} is not a Discord webhook address. Copy it in "
                "Discord under Edit Channel > Integrations > Webhooks.")
        self._url = url.strip()
        self._queue: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self.problem = ""

    def check(self) -> str:
        """Ask Discord for the webhook before the mission costs anything.
        Posts nothing. Returns the webhook's name."""
        try:
            with self._open("GET", None) as resp:
                return str(json.load(resp).get("name") or "webhook")
        except urllib.error.HTTPError as e:
            reason = ("Discord does not know this webhook; it may have been "
                      "deleted" if e.code in (401, 404) else f"HTTP {e.code}")
        except (OSError, ValueError) as e:
            reason = f"Discord could not be reached ({type(e).__name__})"
        raise DiscordError(f"Cannot use {WEBHOOK_ENV}: {reason}.")

    def _open(self, method: str, payload: dict[str, Any] | None):
        data = json.dumps(payload).encode("utf-8") if payload else None
        req = urllib.request.Request(self._url, data=data, method=method, headers={
            "Content-Type": "application/json",
            # Discord's front door refuses Python's own default agent name.
            "User-Agent": "league-harness/1.0"})
        return urllib.request.urlopen(req, timeout=20)

    def __call__(self, entry: dict[str, Any]) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._work, daemon=True)
            self._thread.start()
        for payload in to_payloads(entry):
            self._queue.put(payload)

    def _work(self) -> None:
        while (payload := self._queue.get()) is not None:
            if not self.problem:
                self._post(payload)

    def _post(self, payload: dict[str, Any]) -> None:
        reason = ""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                self._open("POST", payload).close()
                return
            except urllib.error.HTTPError as e:
                reason = f"HTTP {e.code}"
                if e.code == 429:
                    time.sleep(self._retry_after(e))
                    continue
                if e.code == 400:  # this one message; the next may be fine
                    print("discord: one message was refused and left out",
                          file=sys.stderr)
                    return
                if e.code < 500:
                    break  # the webhook is gone: Discord asks not to retry
            except OSError as e:
                reason = type(e).__name__
            time.sleep(min(30, 2 ** attempt))
        self.problem = reason
        print(f"discord: posting stopped ({reason}). The mission goes on, and "
              "the chat is still saved in the run folder.", file=sys.stderr)

    @staticmethod
    def _retry_after(error: urllib.error.HTTPError) -> float:
        try:
            seconds = float(error.headers.get("Retry-After") or 1)
        except ValueError:
            seconds = 1.0
        return min(60.0, max(0.0, seconds)) + 0.1

    def close(self, timeout: float = CLOSE_TIMEOUT_SECONDS) -> None:
        """Wait until everything is posted, but not forever."""
        if self._thread is None:
            return
        self._queue.put(None)
        self._thread.join(timeout)
        if self._thread.is_alive():
            print("discord: the last messages were not posted in time",
                  file=sys.stderr)


def from_environment() -> DiscordChat | None:
    url = os.environ.get(WEBHOOK_ENV, "").strip()
    return DiscordChat(url) if url else None
