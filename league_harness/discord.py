"""Show the team chat in a Discord channel (ADR-021).

One channel webhook is enough: Discord lets a webhook choose the name and
picture of every message, so each robot appears as itself. It only posts.
Nothing written in Discord comes back to the robots.

Forum channels are optional, each with its own webhook. A mission names the one
forum its topics belong to, and each topic becomes a post there. Whatever has no
forum, or cannot be placed in it for certain, goes to the main channel, never to
another forum. The forum "artifacts" is the archive: only the harness posts
there, one post per project, each step's work labelled with its category. A webhook can
open posts, but it cannot delete, rename or manage anything.

The webhook addresses work like passwords. They are read from
LEAGUE_DISCORD_WEBHOOK and, for a forum named "research",
LEAGUE_DISCORD_FORUM_WEBHOOK_RESEARCH, and never appear in an error, a file or a
prompt.
"""

import hashlib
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
import uuid
from typing import Any

from .archive import find_secret
from .chat import ARCHIVE, DEFAULT_FORUMS

WEBHOOK_ENV = "LEAGUE_DISCORD_WEBHOOK"
FORUM_ENV = "LEAGUE_DISCORD_FORUM_WEBHOOK"
TOPICS_FILE = "discord-topics.json"
ARCHIVE_FILE = "discord-archive.json"
FILE_LIMIT = 10 * 1024 * 1024  # bytes; Discord takes at least this much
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
NOTIFY_EVENTS = frozenset({"sign-off", "complete", "blocked", "stopped",
                           "needs-owner"})
# These mention the owner by name, once per question.
MENTION_EVENTS = frozenset({"sign-off", "blocked", "stopped", "needs-owner"})
OWNER_ENV = "LEAGUE_DISCORD_OWNER_ID"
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


def forum_env(name: str) -> str:
    """The variable that holds a forum's webhook address."""
    return f"{FORUM_ENV}_{name.upper().replace('-', '_')}"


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
            head = f"**[Forum {entry['acknowledges']}]** {head}"
        text = head + _literal(entry["text"])
        if entry.get("held_for"):
            text = (f"-# A message was held back, because it belongs in the "
                    f"forum {entry['held_for']}. It is in chat.jsonl.")
    else:
        base["username"] = HARNESS_NAME
        text = entry["text"]
        if entry["event"] not in NOTIFY_EVENTS:
            base["flags"] |= SUPPRESS_NOTIFICATIONS
            text = f"-# {' '.join(text.split())}"  # small grey line
        else:
            text = f"**{text}**"
            owner = os.environ.get(OWNER_ENV, "").strip()
            if entry["event"] in MENTION_EVENTS and re.fullmatch(r"\d{15,22}", owner):
                text = f"<@{owner}> {text}"
                base["allowed_mentions"] = {"parse": [], "users": [owner]}
    return [{**base, "content": part} for part in _split(text, MESSAGE_LIMIT)]


POST_HINTS = {
    UNKNOWN_CHANNEL: "it was deleted, or it is in another channel than the "
                     "forum webhook's",
    THREAD_LOCKED: "it is locked",
}


def _form(payload: bytes, files: dict[str, bytes]) -> tuple[bytes, str]:
    """A message with files, as Discord wants it: multipart/form-data."""
    mark = uuid.uuid4().hex
    parts = [("name=\"payload_json\"", "application/json", payload)]
    for n, (name, data) in enumerate(files.items()):
        safe = re.sub(r"[^\w.-]", "_", name)
        parts.append((f'name="files[{n}]"; filename="{safe}"',
                      "application/octet-stream", data))
    body = b"".join(
        f"--{mark}\r\nContent-Disposition: form-data; {head}\r\n"
        f"Content-Type: {kind}\r\n\r\n".encode("utf-8") + data + b"\r\n"
        for head, kind, data in parts)
    return (body + f"--{mark}--\r\n".encode("utf-8"),
            f"multipart/form-data; boundary={mark}")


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

    def check(self) -> tuple[str, str]:
        """Ask Discord for the webhook. Posts nothing. Returns its name and
        the id of the channel it posts in."""
        try:
            with self._open("GET", None, {}) as resp:
                hook = json.load(resp)
                return (str(hook.get("name") or "webhook"),
                        str(hook.get("channel_id")))
        except urllib.error.HTTPError as e:
            reason = ("Discord does not know this webhook; it may have been "
                      "deleted" if e.code in (401, 404) else f"HTTP {e.code}")
        except (OSError, ValueError) as e:
            reason = f"Discord could not be reached ({type(e).__name__})"
        raise DiscordError(f"Cannot use {self.env}: {reason}.")

    def _open(self, method: str, payload: dict[str, Any] | None,
              query: dict[str, str], files: dict[str, bytes] | None = None):
        parts = urllib.parse.urlsplit(self.url)
        params = {**dict(urllib.parse.parse_qsl(parts.query)), **query}
        url = parts._replace(query=urllib.parse.urlencode(params)).geturl()
        data = json.dumps(payload).encode("utf-8") if payload else None
        kind = "application/json"
        if files:
            data, kind = _form(data or b"{}", files)
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Content-Type": kind,
            # Discord's front door refuses Python's own default agent name.
            "User-Agent": "league-harness/1.0"})
        return urllib.request.urlopen(req, timeout=120 if files else 20)

    def post(self, payload: dict[str, Any],
             files: dict[str, bytes] | None = None, **query: str) -> dict[str, Any]:
        """Post one message, waiting and retrying as Discord asks. Returns the
        message Discord made of it, or raises _Refused."""
        failures = limits = 0
        while True:
            try:
                with self._open("POST", payload, {"wait": "true", **query},
                                files) as resp:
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

    def __init__(self, url: str, forum_urls: dict[str, str] | None = None,
                 run_dir: str = "", mission: str = ""):
        self._main = _Webhook(url, WEBHOOK_ENV)
        self._forums = {name: _Webhook(address, forum_env(name))
                        for name, address in (forum_urls or {}).items()}
        self._mission = mission
        self._topics_path = os.path.join(run_dir, TOPICS_FILE) if run_dir else ""
        self._archive_path = os.path.join(run_dir, ARCHIVE_FILE) if run_dir else ""
        self._archived = self._load(self._archive_path)  # post and versions
        self._topics = self._load_topics()  # "forum/topic" -> id of its post
        self._queue: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._handled = 0
        self.problem = ""

    def check(self) -> str:
        """Check the webhooks before the mission costs anything. Posts
        nothing. Returns the main webhook's name."""
        name, main = self._main.check()
        used = {main: WEBHOOK_ENV}
        for hook in self._forums.values():
            channel = hook.check()[1]
            if channel in used:
                raise DiscordError(f"{hook.env} and {used[channel]} post in the "
                                   "same channel. Each forum needs a webhook "
                                   "made in that forum.")
            used[channel] = hook.env
        return name

    def __call__(self, entry: dict[str, Any]) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._work, daemon=True)
            self._thread.start()
        self._queue.put(entry)

    @property
    def has_archive(self) -> bool:
        return ARCHIVE in self._forums

    def archive(self, item: dict[str, Any]) -> None:
        """Put one step's work, an item from `archive.py`, in the archive forum.
        Without that forum nothing is posted."""
        if ARCHIVE in self._forums and item["files"]:
            self(item)

    def _work(self) -> None:
        while (entry := self._queue.get()) is not None:
            if entry.get("event") == "start":
                self._topics = {}  # a new mission opens its own topics
                self._save_topics()
            if entry.get("event") == "archive":
                self._archive(entry)
            elif not self.problem:
                self._deliver(entry)
            self._handled += 1

    def _deliver(self, entry: dict[str, Any]) -> None:
        name = entry.get("acknowledges", "")
        owner_post = post_id(entry.get("post"))
        if owner_post and name in self._forums:
            try:
                for payload in to_payloads(entry, in_topic=True):
                    self._forums[name].post(payload, thread_id=owner_post)
                return
            except _Refused as e:
                self._say(f"an acknowledgement could not go under your post in "
                          f"{name}: {POST_HINTS.get(e.code, str(e))}. It is in "
                          "the main channel.")
                if e.code == UNKNOWN_CHANNEL:
                    # The webhook may be another forum's: better none than wrong.
                    self._drop_forum(name)
        topic = entry.get("topic", "")
        forum = entry.get("forum", "")
        if topic and forum in self._forums:
            inside = to_payloads(entry, in_topic=True)
            sent = 0
            while sent < len(inside) and self._post_in_topic(forum, topic, inside[sent]):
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

    def _post_in_topic(self, forum: str, topic: str,
                       payload: dict[str, Any]) -> bool:
        """Post in the topic's forum post, opening it first if needed. On
        False the message belongs in the main channel, so nothing is lost."""
        hook = self._forums.get(forum)
        if not hook:
            return False
        key = f"{forum}/{topic}"
        try:
            if key in self._topics:
                try:
                    hook.post(payload, thread_id=self._topics[key])
                    return True
                except _Refused as e:
                    if e.code not in (UNKNOWN_CHANNEL, THREAD_LOCKED):
                        raise
                    del self._topics[key]  # the owner closed it: open another
            title = f"{topic} ({self._mission})" if self._mission else topic
            made = hook.post({**payload, "thread_name": title[:100]})
        except _Refused as e:
            if e.status == 400 and key in self._topics:
                return False  # only this message
            hint = FORUM_HINTS.get(e.code, str(e))
            self._say(f"topics cannot be opened in {forum}: {hint}.")
            self._drop_forum(forum)
            return False
        made_id = str(made.get("channel_id") or "")
        link = ""
        if made_id.isdigit():
            self._topics[key] = made_id
            self._save_topics()
            link = f": <#{made_id}>"
        self._post({"username": HARNESS_NAME, "allowed_mentions": {"parse": []},
                    "flags": SUPPRESS_EMBEDS | SUPPRESS_NOTIFICATIONS,
                    "content": f"-# New topic in {forum}, {_literal(topic)}{link}"})
        return True

    def _archive(self, item: dict[str, Any]) -> None:
        """One post per project, one message per version of a step's work. A later
        run of the project goes on in its post and skips what is there."""
        hook = self._forums.get(ARCHIVE)
        if not hook:
            return
        saved = self._archived
        post = str(saved.get("post") or "")
        done = saved.get("versions") if isinstance(saved.get("versions"), dict) else {}
        project, stage, files = item["project"], item["stage"], item["files"]
        digest = hashlib.sha256(repr(sorted(files.items())).encode()).hexdigest()
        last = done.get(stage) or {"version": 0}
        if post and last.get("digest") == digest:
            return
        version = last["version"] + 1
        text = f"**{item['category']}**: {_literal(item['title'])}, version {version}"
        if version > 1:
            text += f", replaces version {version - 1}"
        if not item["passed"]:
            text += "\nNot passed: this version goes back for a fix."
        if item["secret"]:
            text += (f"\nThe files are held back, because they seem to hold "
                     f"{item['secret']}. They are in the run folder.")
            files = {}
        large = [n for n, data in files.items() if len(data) > FILE_LIMIT]
        if large:
            text += ("\nToo large for Discord, only in the run folder: "
                     + _literal(", ".join(large)))
        base = {"username": HARNESS_NAME, "allowed_mentions": {"parse": []},
                "flags": SUPPRESS_EMBEDS | SUPPRESS_NOTIFICATIONS}
        try:
            opened = not post
            if opened:
                about = "" if find_secret(item["about"]) else item["about"]
                made = hook.post({
                    **base, "thread_name": project[:100],
                    "content": _split(_literal(about) or "Artifacts",
                                      MESSAGE_LIMIT)[0]})
                post = str(made.get("channel_id") or "")
                if not post:
                    raise _Refused("no post was made")
                self._keep_archive(post, done)
            hook.post({**base, "content": text},
                      {n: d for n, d in files.items() if n not in large},
                      thread_id=post)
        except _Refused as e:
            if e.code == UNKNOWN_CHANNEL and saved.get("post"):
                # Deleted by the owner: go on in a new post.
                self._keep_archive("", done)
                self._archive(item)
                return
            hint = FORUM_HINTS.get(e.code) or POST_HINTS.get(e.code) or str(e)
            self._say(f"{item['title']} could not be archived: {hint}. It is "
                      "still in the run folder.")
            if e.status in (401, 404) or e.code in FORUM_HINTS:
                self._forums.pop(ARCHIVE)
            return
        done[stage] = {"digest": digest, "version": version}
        self._keep_archive(post, done)
        if opened:
            self._post({**base, "content": f"-# The artifacts of "
                        f"{_literal(project)} are archived here: <#{post}>"})

    def _keep_archive(self, post: str, versions: dict[str, Any]) -> None:
        self._archived = {"post": post, "versions": versions}
        self._save(self._archive_path, self._archived)

    def _drop_forum(self, name: str) -> None:
        if self._forums.pop(name, None):
            self._say(f"nothing more goes to {name} in this run; its topics "
                      "stay in the main channel.")

    def _load_topics(self) -> dict[str, str]:
        return {str(k): str(v) for k, v in self._load(self._topics_path).items()
                if str(v).isdigit()}

    def _save_topics(self) -> None:
        self._save(self._topics_path, self._topics)

    @staticmethod
    def _load(path: str) -> dict[str, Any]:
        try:
            with open(path, encoding="utf-8") as f:
                saved = json.load(f)
        except (OSError, ValueError):
            return {}
        return saved if isinstance(saved, dict) else {}

    @staticmethod
    def _save(path: str, data: dict[str, Any]) -> None:
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
        except OSError:
            pass  # only a later run would miss it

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


def from_environment(run_dir: str = "", mission: dict[str, Any] | None = None
                     ) -> DiscordChat | None:
    """The channels for a mission, or None without a main channel."""
    mission = mission or {}
    url = os.environ.get(WEBHOOK_ENV, "").strip()
    if not url:
        return None
    forums = {}
    for name in (*mission.get("chat_forums", DEFAULT_FORUMS), ARCHIVE):
        address = os.environ.get(forum_env(name), "").strip()
        if address:
            forums[name] = address
        elif name == mission.get("chat_forum"):
            raise DiscordError(f"This mission's topics belong in the forum "
                               f"{name!r}. Set {forum_env(name)} to the address "
                               "of a webhook made in that forum.")
    return DiscordChat(url, forums, run_dir, mission.get("name", ""))
