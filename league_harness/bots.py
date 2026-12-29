"""The League's own Discord bots, one per robot (ADR-022).

One program holds all bots online, shown as idle. It makes no model calls. Each
bot introduces itself in the attendance channel from its own account and pins
that; then it acknowledges the owner's post in every forum. Bender listens for
the owner: a reply that starts with "veto" is recorded and pinned.

Two copies can exist, one on the owner's computer ("local") and one hosted, but
only one is ever active (`Lease`). Discord itself is the shared record: who
introduced itself, who acknowledged what and which vetoes stand is read back
from the messages there, so nothing is lost when the other copy takes over.
"""

import base64
import json
import os
import queue
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .discord import OWNER_ENV, post_id
from .discord_api import (GUILD_MESSAGES, GUILDS, MESSAGE_CONTENT, Api, ApiError,
                          Gateway, NotActive)
from .roster import ROSTER, Member

LEAD = "BENDER"  # the one bot that reads messages and keeps the records
TOKEN_ENV = "LEAGUE_DISCORD_BOT_"
CHANNELS_ENV = "LEAGUE_DISCORD_CHANNELS"
COPIES = {"local": "the owner's computer", "hosted": "the hosted service"}
BEAT_SECONDS = 30.0
HOLD_SECONDS = 90.0    # without a confirmed beat, a copy goes quiet after this
STALE_SECONDS = 180.0  # and the other copy takes over after this
CATCH_UP_SECONDS = 300.0
RECHECK_SECONDS = 60.0  # while the owner is still setting things up
EPOCH_MS = 1420070400000  # Discord ids count milliseconds from here
PICTURES = Path(__file__).resolve().parents[1] / "docs" / "assets" / "robots"
MARK = re.compile(r"bot-status:(local|hosted):(\w+):(\w+)")
VETO = re.compile(r"veto(?:ed)?\b[\s:,.–—-]*(.*)", re.I | re.S)
LIFT = re.compile(r"(?:lift|withdraw|undo)\s+(?:the\s+|my\s+)?veto\b", re.I)
ADMINISTRATOR, MANAGE_CHANNELS = 1 << 3, 1 << 4
NEEDED = {1 << 10: "View Channels", 1 << 11: "Send Messages",
          1 << 16: "Read Message History", 1 << 38: "Send Messages in Threads",
          1 << 51: "Pin Messages"}
CONTENT_FLAGS = (1 << 18) | (1 << 19)


class BotsError(Exception):
    """The setup needs something from the owner; the text says what."""


def load_channels(path: str | None) -> dict[str, Any]:
    """Read and check what names the owner's server and channels: a file, or
    the same text in LEAGUE_DISCORD_CHANNELS, for a host without files."""
    try:
        if path:
            with open(path, encoding="utf-8-sig") as f:
                config = json.load(f)
        else:
            path = CHANNELS_ENV
            if not os.environ.get(path, "").strip():
                raise BotsError(f"give --channels, or put the text of the channels "
                                f"file in {path}")
            config = json.loads(os.environ[path])
    except (OSError, ValueError) as e:
        raise BotsError(f"cannot read {path}: {e}") from None
    channels = config.get("channels") if isinstance(config, dict) else None
    if not isinstance(channels, dict) or not _is_id(config.get("server")):
        raise BotsError(f"{path} needs a \"server\" id and \"channels\"")
    if not _is_id((channels.get(config.get("attendance")) or {}).get("channel")):
        raise BotsError(f"{path}: \"attendance\" must name a channel that has a "
                        "\"channel\" id")
    for name, channel in channels.items():
        if "owner_post" in channel and not (post_id(channel["owner_post"])
                                            and channel.get("purpose")):
            raise BotsError(f"{path}: '{name}' needs a purpose and, as "
                            "owner_post, the link to your post")
    config["owner_id"] = (os.environ.get(OWNER_ENV, "").strip()
                          or config.get("owner_id") or "")
    if config["owner_id"] and not _is_id(config["owner_id"]):
        raise BotsError(f"{path}: owner_id, or {OWNER_ENV}, must be your "
                        "numeric Discord id")
    return config


def load_tokens(path: str | None) -> dict[str, str]:
    """Bot tokens by roster key, from a text file of NAME=token lines or from
    the environment. Errors name the variable, never the token."""
    values = dict(os.environ)
    if path:
        try:
            with open(path, encoding="utf-8-sig") as f:
                lines = f.read().splitlines()
        except (OSError, ValueError) as e:
            raise BotsError(f"cannot read the token file: {type(e).__name__}") from None
        for line in lines:
            name, sign, value = line.partition("=")
            if sign and not line.lstrip().startswith("#"):
                values[name.strip()] = value.strip().strip("\"'")
    known = {m.key for m in ROSTER}
    tokens = {}
    for name, value in values.items():
        if not name.startswith(TOKEN_ENV) or not value:
            continue
        key = name[len(TOKEN_ENV):]
        if key not in known:
            raise BotsError(f"{name} is not the name of a robot")
        if not re.fullmatch(r"[\w-]+\.[\w-]+\.[\w-]+", value):
            raise BotsError(f"{name} does not look like a bot token. Copy it with "
                            "Reset Token on the bot's Bot page")
        tokens[key] = value
    if LEAD not in tokens:
        raise BotsError(f"{TOKEN_ENV}{LEAD} is missing. Bender reads for the "
                        "whole team, so nothing starts without it")
    return tokens


def _is_id(value: Any) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"\d{15,22}", value))


class Lease:
    """Lets one copy act at a time. Each copy keeps one pinned status message
    in the attendance channel and reads the other's.

    A copy writes that it wants the turn before it looks at the other one, so
    two copies can never both miss each other. The hosted copy always gives way
    to a living local one, and the local one waits until the hosted one has let
    go. A copy that cannot reach Discord cannot confirm its turn, and is quiet
    well before the other may take over."""

    def __init__(self, api: Api, channel: str, bot_id: str, copy: str):
        self._api, self._channel, self._bot, self.copy = api, channel, bot_id, copy
        self._other = "hosted" if copy == "local" else "local"
        self._me = os.urandom(4).hex()
        self._ids: dict[str, str] = {}
        self.state = "waiting"
        self._confirmed = (0.0, 0.0)
        self._holding = False

    def active(self) -> bool:
        """True only while the turn is confirmed. Both clocks are asked, because
        one of them stands still while a computer sleeps."""
        steady, wall = self._confirmed
        return (self._holding and time.monotonic() - steady < HOLD_SECONDS
                and 0 <= time.time() - wall < HOLD_SECONDS)

    def beat(self) -> None:
        """Say that this copy lives, then see whose turn it is."""
        began = (time.monotonic(), time.time())
        mine = self._read(self.copy)
        if mine and mine["who"] != self._me and mine["state"] != "stopped" \
                and mine["age"] < HOLD_SECONDS:
            # The same copy runs twice: a host starts the new version before it
            # ends the old one, or someone opened a second window. The one that
            # wrote last keeps the turn.
            self.state, self._holding = "waiting", False
            return
        if self.state == "waiting" and not self._other_wants():
            self.state = "claiming"
        self._write()
        if self._other_wants():
            self.state, self._holding = "waiting", False
            self._write()  # at once, so that the other copy need not wait
        elif self.state in ("claiming", "active"):
            self.state, self._confirmed, self._holding = "active", began, True

    def stop(self) -> None:
        self.state, self._holding = "stopped", False
        try:
            self._write()
        except ApiError:
            pass  # the other copy notices by the silence

    def _other_wants(self) -> bool:
        other = self._read(self._other)
        if not other or other["age"] >= STALE_SECONDS or other["state"] == "stopped":
            return False
        return self._other == "local" or other["state"] in ("active", "claiming")

    def _find(self) -> None:
        for message in self._api.pins(self._channel):
            found = MARK.search(message.get("content", ""))
            if found and message["author"]["id"] == self._bot:
                self._ids[found[1]] = message["id"]

    def _read(self, copy: str) -> dict[str, Any] | None:
        if copy not in self._ids:
            self._find()
        if copy not in self._ids:
            return None
        try:
            message, now = self._api.call(
                "GET", f"/channels/{self._channel}/messages/{self._ids[copy]}",
                tries=1, timeout=10)
        except ApiError as e:
            if e.status != 404:
                raise
            del self._ids[copy]
            return None
        found = MARK.search(message["content"])
        written = _time(message.get("edited_timestamp") or message["timestamp"])
        return {"state": found[2] if found else "stopped",
                "who": found[3] if found else "", "age": now - written}

    def _write(self) -> None:
        shown = {"active": "running here", "stopped": "stopped"}.get(
            self.state, "standing by")
        text = (f"**Bots on {COPIES[self.copy]}:** {shown}. Last sign of life: "
                f"<t:{int(time.time())}:R>\n"
                f"-# bot-status:{self.copy}:{self.state}:{self._me}")
        path = f"/channels/{self._channel}/messages"
        body = {"content": text, "flags": 1 << 12,
                "allowed_mentions": {"parse": []}}
        if self.copy in self._ids:
            try:
                self._api.call("PATCH", f"{path}/{self._ids[self.copy]}",
                               {"content": text}, tries=1, timeout=10, guarded=False)
                return
            except ApiError as e:
                if e.status != 404:
                    raise
        made, _ = self._api.call("POST", path, body, tries=1, timeout=10, guarded=False)
        self._ids[self.copy] = made["id"]
        self._api.call("PUT", f"{path}/pins/{made['id']}", tries=2, guarded=False)


def _time(stamp: str) -> float:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


class Bots:
    """What the bots do in Discord. Everything looks first at what is already
    there, so it can be repeated at any time."""

    def __init__(self, config: dict[str, Any], tokens: dict[str, str],
                 say: Callable[[str], None] = print):
        self.config, self.say = config, say
        self.members: list[Member] = [m for m in ROSTER if m.key in tokens]
        self.guard: Callable[[], bool] = lambda: True
        self.apis = {m.key: Api(tokens[m.key], lambda: self.guard())
                     for m in self.members}
        self.lead = self.apis[LEAD]
        self.attendance = config["channels"][config["attendance"]]["channel"]
        self.owner = config.get("owner_id", "")
        self.ids: dict[str, str] = {}
        self._users: dict[str, dict[str, Any]] = {}
        self._seen: dict[str, int] = {}   # channel -> newest message handled
        self._handled: set[str] = set()   # messages that got their answer
        self._since = (int(time.time() * 1000) - EPOCH_MS - 3_600_000) << 22

    def identify(self) -> None:
        for m in self.members:
            try:
                user = self.apis[m.key].get("/users/@me")
            except ApiError as e:
                if e.status == 401:
                    raise BotsError(f"Discord does not accept {TOKEN_ENV}{m.key}. Make "
                                    "a new token with Reset Token") from None
                raise BotsError(f"{m.name}: {e}") from None
            if user["id"] in self.ids.values():
                raise BotsError(f"{TOKEN_ENV}{m.key} is the token of a bot that "
                                "another robot already uses")
            self.ids[m.key], self._users[m.key] = user["id"], user

    # --- setup check: reads only ---

    def check(self) -> list[str]:
        """What is still missing before the bots can start. Posts nothing."""
        problems = []
        for m in self.members:
            api = self.apis[m.key]
            app = api.get("/applications/@me")
            guild = next((g for g in api.get("/users/@me/guilds")
                          if g["id"] == self.config["server"]), None)
            if m.key == LEAD and not int(app.get("flags") or 0) & CONTENT_FLAGS:
                problems.append(f"{m.name}: turn on Message Content Intent on the "
                                "Bot page, or the owner's words stay unread")
            if not guild:
                problems.append(
                    f"{m.name} is not in your server yet. Add it here: "
                    "https://discord.com/oauth2/authorize?client_id="
                    f"{app['id']}&scope=bot&permissions=0&guild_id="
                    f"{self.config['server']}")
                continue
            allowed = int(guild["permissions"])
            if allowed & ADMINISTRATOR:
                problems.append(f"{m.name} is an administrator. Take that away: its "
                                "token could then delete anything")
                continue
            if allowed & MANAGE_CHANNELS and m.key != LEAD:
                problems.append(f"{m.name} may manage channels. Only Bender should")
            missing = [name for bit, name in NEEDED.items() if not allowed & bit]
            if missing:
                problems.append(f"{m.name} needs your League of Robots role with: "
                                + ", ".join(missing))
        return problems

    def find_owner(self) -> dict[str, str] | None:
        """The account that wrote the forum posts, if its name is the one in
        the channels file."""
        for _, post in self._posts():
            author = self._message(post, post)["author"]
            if author["username"] == self.config.get("owner_username"):
                return {"id": author["id"], "username": author["username"]}
        return None

    def _posts(self) -> list[tuple[str, str]]:
        return [(name, post_id(c["owner_post"]))
                for name, c in self.config["channels"].items() if c.get("owner_post")]

    def _message(self, channel: str, message: str) -> dict[str, Any]:
        return self.lead.get(f"/channels/{channel}/messages/{message}")

    # --- arriving ---

    def arrive(self) -> None:
        """Every bot introduces itself, then acknowledges the owner's posts.
        One bot's trouble does not keep the others from arriving."""
        pinned = self.lead.pins(self.attendance)
        recent = self.lead.get(f"/channels/{self.attendance}/messages", limit=100)
        here = []
        for m in self.members:
            try:
                self._introduce(m, pinned, recent)
                here.append(m)
            except ApiError as e:
                self.say(f"{m.name} is not set up: its introduction could not be "
                         f"posted and pinned ({e})")
        for name, post in self._posts():
            try:
                self._acknowledge(name, post, here)
            except ApiError as e:
                self.say(f"your post in {name} could not be acknowledged ({e})")

    def _introduce(self, m: Member, pinned: list[dict[str, Any]],
                   recent: list[dict[str, Any]]) -> None:
        def own(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
            # Without the Message Content Intent Bender would see no text here.
            return [x for x in messages if x["author"]["id"] == self.ids[m.key]
                    and not MARK.search(x.get("content", ""))]

        if own(pinned):
            return
        api = self.apis[m.key]
        self._show_picture(m, api)
        posted = [x for x in own(recent) if x.get("content") == m.intro]
        message = posted[0] if posted else api.post(self.attendance, m.intro)
        api.pin(self.attendance, message["id"])
        self.say(f"{m.name} has checked in")

    def _show_picture(self, m: Member, api: Api) -> None:
        picture = PICTURES / f"{m.picture}.png"
        if self._users[m.key].get("avatar") or not m.picture or not picture.exists():
            return
        data = base64.b64encode(picture.read_bytes()).decode()
        try:
            api.call("PATCH", "/users/@me", {"avatar": f"data:image/png;base64,{data}"})
        except ApiError:
            self.say(f"{m.name}'s picture could not be set")  # nice to have

    def _acknowledge(self, name: str, post: str, members: list[Member]) -> None:
        opening = self._message(post, post)
        if opening["author"]["id"] != self.owner:
            self.say(f"the post in {name} is not yours, so nobody acknowledges it")
            return
        if not (opening.get("content") or opening.get("attachments")
                or opening.get("embeds")):
            self.say(f"Bender cannot read your post in {name}. Turn on Message "
                     "Content Intent on its Bot page")
            return
        done = {x["author"]["id"] for x in self._after(post, 0)}
        purpose = self.config["channels"][name]["purpose"]
        for m in members:
            if self.ids[m.key] in done:
                continue
            try:
                self.apis[m.key].post(
                    post, "Acknowledged. What belongs here:\n"
                    f"> {purpose}\nI'll keep everything else out of this forum.",
                    quiet=True)
                self.say(f"{m.name} has acknowledged your post in {name}")
            except ApiError as e:
                self.say(f"{m.name} could not reply to your post in {name} ({e})")

    def _after(self, channel: str, last: int) -> list[dict[str, Any]]:
        """All messages after one, oldest first."""
        found: list[dict[str, Any]] = []
        while True:
            page = sorted(self.lead.get(f"/channels/{channel}/messages",
                                        limit=100, after=last),
                          key=lambda x: int(x["id"]))
            found += page
            if len(page) < 100:
                return found
            last = int(page[-1]["id"])

    # --- listening to the owner ---

    def catch_up(self) -> None:
        """Handle what was written while nobody listened. Reads only channels
        with something new."""
        server = self.config["server"]
        places = [c for c in self.lead.get(f"/guilds/{server}/channels")
                  if c["type"] in (0, 5)]
        places += self.lead.get(f"/guilds/{server}/threads/active")["threads"]
        for place in places:
            channel, newest = place["id"], int(place.get("last_message_id") or 0)
            seen = self._seen.get(channel)
            if not newest or (seen is not None and newest <= seen):
                continue
            try:
                messages = (self._after(channel, seen) if seen is not None else sorted(
                    self.lead.get(f"/channels/{channel}/messages", limit=100),
                    key=lambda x: int(x["id"])))
                for x in messages:
                    if x["author"]["id"] in self.ids.values():
                        self._handled.add(_reference(x))
                for x in messages:
                    self.hear(x)
            except ApiError as e:
                if e.status != 403:  # a channel the bots may not see is fine
                    raise
            self._seen[channel] = max(newest, seen or 0)

    def hear(self, message: dict[str, Any]) -> None:
        """React to one message, if the owner wrote it. The account number
        decides that, never a name."""
        if message["author"]["id"] != self.owner or message["id"] in self._handled:
            return
        content = message.get("content") or ""
        text = re.sub(r"^(?:\s*<@!?\d+>)+", "", content).strip()
        channel, subject = message["channel_id"], _reference(message)
        veto = VETO.match(text)
        if LIFT.match(text):
            answer = ("Your veto is lifted." if subject else
                      "Reply to the message you vetoed, so that I know which "
                      "veto to lift.")
            self._answer(LEAD, message, answer, record=bool(subject))
        elif veto and not subject:
            self._answer(LEAD, message, "To veto something, reply to that message "
                         "with \"veto\" and your reason. Nothing is vetoed yet.")
        elif veto:
            answer = ("Veto recorded. This is off the table until you lift it with "
                      "\"lift veto\".\n-# About https://discord.com/channels/"
                      f"{self.config['server']}/{channel}/{subject}")
            if len(veto[1].split()) < 3:
                answer += (f"\n<@{self.owner}> What is your reason? The team should "
                           "learn from it.")
            self._answer(LEAD, message, answer, record=True)
        elif int(message["id"]) > self._since:
            for m in self.members:
                if re.search(rf"<@!?{self.ids[m.key]}>", content):
                    self._answer(m.key, message, "I'm here. I can't answer questions "
                                 "yet, because no language model is connected.")

    def _answer(self, key: str, message: dict[str, Any], text: str,
                record: bool = False) -> None:
        channel = message["channel_id"]
        made = self.apis[key].post(
            channel, text, reply_to=message["id"],
            mention=self.owner if f"<@{self.owner}>" in text else "")
        self._handled.add(message["id"])
        if record:
            self.say("the owner's veto was recorded" if text.startswith("Veto")
                     else "a veto was lifted")
            try:
                self.apis[key].pin(channel, made["id"])
            except ApiError as e:
                self.say(f"the record could not be pinned ({e})")


def _reference(message: dict[str, Any]) -> str:
    return str((message.get("message_reference") or {}).get("message_id") or "")


class Program:
    """Runs the bots until it is stopped."""

    def __init__(self, config: dict[str, Any], tokens: dict[str, str],
                 copy: str = "local", say: Callable[[str], None] = print):
        self.bots, self.tokens, self.say = Bots(config, tokens, say), tokens, say
        self.copy = copy
        self.halt = threading.Event()
        self._gateways: dict[str, Gateway] = {}
        self._inbox: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._told: set[str] = set()

    def run(self) -> None:
        self.bots.identify()
        if not self._set_up():
            return
        self.lease = Lease(self.bots.lead, self.bots.attendance,
                           self.bots.ids[LEAD], self.copy)
        self.bots.guard = self.lease.active
        beats = threading.Thread(target=self._beats, daemon=True)
        beats.start()
        try:
            self._work()
        finally:
            self.halt.set()
            self._offline()
            beats.join(30)
            self.lease.stop()

    def _set_up(self) -> bool:
        """Wait until nothing is missing. Says each missing thing once, so the
        owner can fix it while the program runs. False if stopped meanwhile."""
        while not self.halt.is_set():
            try:
                problems = self.bots.check()
                if not problems and not self.bots.owner:
                    problems = [self._ask_for_owner()]
            except ApiError as e:
                problems = [f"the setup could not be checked ({e})"]
            if not problems:
                return True
            for problem in problems:
                self._tell(f"still to do: {problem}")
            self.halt.wait(RECHECK_SECONDS)
        return False

    def _ask_for_owner(self) -> str:
        found = self.bots.find_owner()
        if not found:
            return ("no forum post by the owner_username in the channels file "
                    "was found")
        return (f"{found['username']} has the number {found['id']}. If that is "
                f"your account, set {OWNER_ENV} to this number, or run --check. "
                "Only that account can veto")

    def _beats(self) -> None:
        while not self.halt.is_set():
            try:
                self.lease.beat()
            except (ApiError, KeyError, ValueError, TypeError) as e:
                self._tell(f"the status message could not be updated ({e})")
            self.halt.wait(BEAT_SECONDS)

    def _tell(self, text: str) -> None:
        """Say something once, not every half minute."""
        if text not in self._told:
            self._told.add(text)
            self.say(text)

    def _work(self) -> None:
        arrived, due, was = False, 0.0, False
        while not self.halt.is_set():
            active = self.lease.active()
            if active != was:
                self.say("this copy is running the bots" if active else
                         "this copy is standing by")
            was = active
            if not active:
                self._offline()
                arrived = False
                self.halt.wait(0.5)
                continue
            try:
                if not arrived:
                    self._online()
                    self.bots.arrive()
                    arrived, due = True, 0.0
                if time.monotonic() >= due:
                    self.bots.catch_up()
                    due = time.monotonic() + CATCH_UP_SECONDS
                for g in self._gateways.values():
                    if g.problem:
                        self._tell(f"{g.name.removeprefix('gateway-')} cannot come "
                                   f"online: {g.problem}")
                message = self._inbox.get(timeout=0.5)
                if message is None:
                    due = 0.0  # connected again: something may have been missed
                else:
                    self.bots.hear(message)
            except queue.Empty:
                pass
            except NotActive:
                pass  # the turn was lost; the next round goes quiet
            except (ApiError, KeyError, ValueError, TypeError) as e:
                self._tell(f"trouble with Discord, trying again ({e})")
                due = 0.0
                self.halt.wait(10)

    def _online(self) -> None:
        if self._gateways:
            return
        for m in self.bots.members:
            lead = m.key == LEAD
            gateway = Gateway(
                m.name, self.tokens[m.key],
                GUILDS | GUILD_MESSAGES | MESSAGE_CONTENT if lead else GUILDS,
                self._inbox.put if lead else None,
                (lambda: self._inbox.put(None)) if lead else None)
            self._gateways[m.key] = gateway
            gateway.start()

    def _offline(self) -> None:
        for gateway in self._gateways.values():
            gateway.stop()
        for gateway in self._gateways.values():
            gateway.join(5)
        self._gateways = {}


def save_owner(path: str, owner_id: str) -> None:
    with open(path, encoding="utf-8-sig") as f:
        config = json.load(f)
    config["owner_id"] = owner_id
    with open(path, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)
