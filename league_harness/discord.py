"""Show the team chat in a Discord channel (ADR-021).

One channel webhook is enough: Discord lets a webhook choose the name and
picture of every message, so each robot appears as itself. It only posts.
Nothing written in Discord comes back to the robots.

A second webhook, on a forum channel, is optional. With it, each topic the
robots open becomes a post in that forum; without it, topics stay in the main
channel with their title in front. A webhook can open posts, but it cannot
delete, rename or manage anything.

The webhook addresses work like passwords. They are read from
LEAGUE_DISCORD_WEBHOOK and LEAGUE_DISCORD_FORUM_WEBHOOK and never appear in an
error, a file or a prompt.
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
FORUM_ENV = "LEAGUE_DISCORD_FORUM_WEBHOOK"
TOPICS_FILE = "discord-topics.json"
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
MAX_RATE_LIMITS = 20           # "slow down" answers to one message
MAX_WAIT_SECONDS = 120.0       # longest pause Discord may ask for
CLOSE_STALL_SECONDS = 180.0    # at the end: no message handled for this long
UNKNOWN_CHANNEL, THREAD_LOCKED = 10003, 160005
FORUM_HINTS = {
    220003: "its webhook is not on a forum channel",
    40067: "the forum requires a tag on every post; turn that off in its "
           "settings",
}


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


def post_id(link: Any) -> str:
    """The id of the forum post a Discord link leads to, or ""."""
    found = re.fullmatch(
        r"https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/channels/\d+/"
        r"(\d+)(?:/(?:threads/)?\d+)?/?", str(link).strip())
    return found[1] if found else ""


def to_payloads(entry: dict[str, Any],
                in_topic: bool = False) -> list[dict[str, Any]]:
    """The Discord messages for one chat entry. A topic's title is put in
    front unless the message goes into the topic itself."""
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
        if entry.get("topic") and not in_topic:
            head = f"**[{_literal(entry['topic'])}]** {head}"
        if entry.get("acknowledges") and not in_topic:
            head = f"**[Your post]** {head}"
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


POST_HINTS = {
    UNKNOWN_CHANNEL: "it was deleted, or it is in another channel than the "
                     "forum webhook's",
    THREAD_LOCKED: "it is locked",
}


class _Refused(Exception):
    """Discord did not take a message. `code` is Discord's own error code."""

    def __init__(self, reason: str, status: int = 0, code: int = 0):
        super().__init__(reason)
        self.status, self.code = status, code


class _Webhook:
    """One webhook address, and the manners Discord asks for when using it."""

    def __init__(self, url: str, env: str):
        parts = urllib.parse.urlsplit(url.strip())
        host = parts.hostname or ""
        if (parts.scheme != "https"
                or not re.fullmatch(r"(?:(?:ptb|canary)\.)?discord(?:app)?\.com", host)
                or not re.fullmatch(r"/api/(?:v\d+/)?webhooks/\d+/[\w-]+/?", parts.path)):
            raise DiscordError(
                f"{env} is not a Discord webhook address. Copy it in "
                "Discord under Edit Channel > Integrations > Webhooks.")
        self.url, self.env = url.strip(), env

    def check(self) -> str:
        """Ask Discord for the webhook. Posts nothing. Returns its name."""
        try:
            with self._open("GET", None, {}) as resp:
                return str(json.load(resp).get("name") or "webhook")
        except urllib.error.HTTPError as e:
            reason = ("Discord does not know this webhook; it may have been "
                      "deleted" if e.code in (401, 404) else f"HTTP {e.code}")
        except (OSError, ValueError) as e:
            reason = f"Discord could not be reached ({type(e).__name__})"
        raise DiscordError(f"Cannot use {self.env}: {reason}.")

    def _open(self, method: str, payload: dict[str, Any] | None,
              query: dict[str, str]):
        parts = urllib.parse.urlsplit(self.url)
        params = {**dict(urllib.parse.parse_qsl(parts.query)), **query}
        url = parts._replace(query=urllib.parse.urlencode(params)).geturl()
        data = json.dumps(payload).encode("utf-8") if payload else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Content-Type": "application/json",
            # Discord's front door refuses Python's own default agent name.
            "User-Agent": "league-harness/1.0"})
        return urllib.request.urlopen(req, timeout=20)

    def post(self, payload: dict[str, Any], **query: str) -> dict[str, Any]:
        """Post one message, waiting and retrying as Discord asks. Returns the
        message Discord made of it, or raises _Refused."""
        failures = limits = 0
        while True:
            try:
                with self._open("POST", payload, {"wait": "true", **query}) as resp:
                    headers, body = resp.headers, resp.read()
            except urllib.error.HTTPError as e:
                reason = f"HTTP {e.code}"
                if e.code == 429:
                    limits += 1
                    wait = self._seconds(e.headers.get("Retry-After"), 1.0)
                    if wait > MAX_WAIT_SECONDS or limits >= MAX_RATE_LIMITS:
                        raise _Refused("Discord asks to slow down", 429) from None
                    time.sleep(wait + 0.1)
                    continue
                if e.code < 500:
                    raise _Refused(reason, e.code, self._error_code(e)) from None
            except OSError as e:
                reason = type(e).__name__
            else:
                if headers.get("X-RateLimit-Remaining") == "0":
                    # Pausing now is politer than being refused next.
                    time.sleep(min(MAX_WAIT_SECONDS, self._seconds(
                        headers.get("X-RateLimit-Reset-After"), 0.0)))
                try:
                    made = json.loads(body)
                except ValueError:
                    made = {}
                return made if isinstance(made, dict) else {}
            failures += 1
            if failures >= MAX_ATTEMPTS:
                raise _Refused(reason)
            time.sleep(min(30, 2 ** failures))

    @staticmethod
    def _seconds(value: str | None, default: float) -> float:
        try:
            return max(0.0, float(value or default))
        except ValueError:
            return default

    @staticmethod
    def _error_code(error: urllib.error.HTTPError) -> int:
        try:
            return int(json.load(error).get("code") or 0)
        except (OSError, ValueError, TypeError, AttributeError):
            return 0


class DiscordChat:
    """Posts chat entries in order, in the background. Trouble with Discord
    never stops or slows a mission: the chat is also saved in the run folder.

    With a run folder, the forum posts of a mission are remembered there, so
    that a resumed mission goes on in the same ones."""

    def __init__(self, url: str, forum_url: str = "", run_dir: str = "",
                 mission: str = ""):
        self._main = _Webhook(url, WEBHOOK_ENV)
        self._forum = _Webhook(forum_url, FORUM_ENV) if forum_url else None
        self._mission = mission
        self._topics_path = os.path.join(run_dir, TOPICS_FILE) if run_dir else ""
        self._topics = self._load_topics()  # topic -> id of its forum post
        self._queue: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._handled = 0
        self.problem = ""

    def check(self) -> str:
        """Check the webhooks before the mission costs anything. Posts
        nothing. Returns the main webhook's name."""
        if self._forum:
            self._forum.check()
        return self._main.check()

    def __call__(self, entry: dict[str, Any]) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._work, daemon=True)
            self._thread.start()
        self._queue.put(entry)

    def _work(self) -> None:
        while (entry := self._queue.get()) is not None:
            if entry.get("event") == "start":
                self._topics = {}  # a new mission opens its own topics
                self._save_topics()
            if not self.problem:
                self._deliver(entry)
            self._handled += 1

    def _deliver(self, entry: dict[str, Any]) -> None:
        owner_post = post_id(entry.get("acknowledges"))
        if owner_post and self._forum:
            try:
                for payload in to_payloads(entry, in_topic=True):
                    self._forum.post(payload, thread_id=owner_post)
                return
            except _Refused as e:
                # Topics may still work, so the forum stays in use.
                self._say("one acknowledgement could not go under your post "
                          f"({POST_HINTS.get(e.code, str(e))}). It is in the "
                          "main channel.")
        topic = entry.get("topic", "")
        if topic and self._forum:
            inside = to_payloads(entry, in_topic=True)
            sent = 0
            while sent < len(inside) and self._post_in_topic(topic, inside[sent]):
                sent += 1
            if sent == len(inside):
                return
            if sent:  # the rest of a long message; its start is in the forum
                for payload in inside[sent:]:
                    self._post(payload)
                return
        for payload in to_payloads(entry):
            self._post(payload)

    def _post(self, payload: dict[str, Any]) -> None:
        if self.problem:
            return
        try:
            self._main.post(payload)
        except _Refused as e:
            if e.status == 400:  # this one message; the next may be fine
                self._say("one message was refused and left out")
                return
            self.problem = str(e)  # a deleted webhook must not be tried again
            self._say(f"posting stopped ({e}). The mission goes on, and the "
                      "chat is still saved in the run folder.")

    def _post_in_topic(self, topic: str, payload: dict[str, Any]) -> bool:
        """Post in the topic's forum post, opening it first if needed. On
        False the message belongs in the main channel, so nothing is lost."""
        if not self._forum:
            return False
        try:
            if topic in self._topics:
                try:
                    self._forum.post(payload, thread_id=self._topics[topic])
                    return True
                except _Refused as e:
                    if e.code not in (UNKNOWN_CHANNEL, THREAD_LOCKED):
                        raise
                    del self._topics[topic]  # the owner closed it: open another
            title = f"{topic} ({self._mission})" if self._mission else topic
            made = self._forum.post({**payload, "thread_name": title[:100]})
        except _Refused as e:
            if e.status == 400 and topic in self._topics:
                return False  # only this message
            hint = FORUM_HINTS.get(e.code, str(e))
            self._say(f"topics cannot be opened in the forum: {hint}. They "
                      "stay in the main channel.")
            self._forum = None
            return False
        post_id = str(made.get("channel_id") or "")
        link = ""
        if post_id.isdigit():
            self._topics[topic] = post_id
            self._save_topics()
            link = f": <#{post_id}>"
        self._post({"username": HARNESS_NAME, "allowed_mentions": {"parse": []},
                    "flags": SUPPRESS_EMBEDS | SUPPRESS_NOTIFICATIONS,
                    "content": f"-# New topic, {_literal(topic)}{link}"})
        return True

    def _load_topics(self) -> dict[str, str]:
        try:
            with open(self._topics_path, encoding="utf-8") as f:
                saved = json.load(f)
        except (OSError, ValueError):
            return {}
        if not isinstance(saved, dict):
            return {}
        return {str(k): str(v) for k, v in saved.items() if str(v).isdigit()}

    def _save_topics(self) -> None:
        if not self._topics_path:
            return
        try:
            with open(self._topics_path, "w", encoding="utf-8") as f:
                json.dump(self._topics, f, ensure_ascii=False, indent=1)
        except OSError:
            pass  # only a resumed mission would miss it

    @staticmethod
    def _say(text: str) -> None:
        print(f"discord: {text}", file=sys.stderr)

    def close(self, stall: float = CLOSE_STALL_SECONDS) -> None:
        """Wait until everything is posted. Discord takes about 30 messages a
        minute, so this can take a while; it ends early only when nothing
        moves any more."""
        if self._thread is None:
            return
        left = self._queue.qsize()
        if left > 5:
            self._say(f"posting the last {left} chat entries; Discord limits "
                      "how fast")
        self._queue.put(None)
        while self._thread.is_alive():
            before = self._handled
            self._thread.join(stall)
            if self._thread.is_alive() and self._handled == before:
                self._say("the last messages were not posted: Discord does "
                          "not respond")
                return


def from_environment(run_dir: str = "", mission: str = "") -> DiscordChat | None:
    url = os.environ.get(WEBHOOK_ENV, "").strip()
    forum = os.environ.get(FORUM_ENV, "").strip()
    if forum and not url:
        raise DiscordError(f"{FORUM_ENV} is only for topics. Set {WEBHOOK_ENV} "
                           "too, for the main channel.")
    return DiscordChat(url, forum, run_dir, mission) if url else None
