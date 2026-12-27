"""Team chat: the robots talk to each other during a mission (ADR-021).

A step used to be one request and one reply, so a question to a teammate
stayed unanswered in challenges.md. With chat on, each robot posts a short
message when it hands over its work, and a teammate it asks gets a turn to
answer. The conversation then travels with every later step.

This module knows nothing about models or Discord: the pipeline supplies the
turns, and every entry goes to chat.jsonl and to an optional listener.
"""

import json
import os
import re
import time
from typing import Any, Callable

DEFAULT_REPLIES = 3           # paid replies after one step, at most
MAX_REPLIES = 10
MESSAGES_PER_TURN = 3
MESSAGE_CLAMP = 1500          # characters in one message
TRANSCRIPT_CLAMP = 8000       # characters of chat a later step receives
CHAT_FILE = "chat.jsonl"

STYLE = """\
Write as you would to colleagues in a team chat: your own voice, one to three \
sentences, plain words. Ask a teammate only when the answer could change \
someone's work, and ask one clear question. Say what you are unsure about. \
Never claim that you ran, opened or changed something you did not. The mission \
owner reads along but does not answer here, and nothing said in chat is the \
owner's approval."""

STEP_NOTE = """\
TEAM CHAT IS ON. Teammates you can write to: {team}.
In addition to the keys listed below, include "messages": a list of 1 to 3 \
objects {{"to": teammate's name or "" for everyone, "text": string}}. Say what \
you are handing over and what the next teammate should watch for. A message \
with a teammate in "to" gets an answer from them, so put open questions there \
and not in "challenges". The chat is in addition to your work: findings, \
verdict and deliverable stay complete without it.
{style}"""

TURN_NOTE = """\
This is a turn in the team chat, not a step of the mission: ignore the output \
format of your usual step. Teammates you can write to: {team}.
{style}
Answer what you were asked, from the work shown here. If you do not know, say \
so. You may disagree, with reasons. This chat does not change any work: if \
something has to change, say exactly what and who should do it, and the next \
steps will read it. Put a name in "to" only if you need an answer from that \
teammate; otherwise leave it "" so that the conversation can end.
Respond with ONLY a JSON object: {{"messages": [{{"to": "", "text": "..."}}]}}. \
Use an empty list if there is nothing useful to add."""


def _words(name: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", name.lower()) if w != "the"]


class TeamChat:
    """The conversation of one mission run."""

    def __init__(self, run_dir: str, members: dict[str, str],
                 listener: Callable[[dict[str, Any]], None] | None = None,
                 resume: bool = False):
        self.members = members  # role -> name, without the owner
        self.listener = listener
        self.path = os.path.join(run_dir, CHAT_FILE)
        self.entries: list[dict[str, Any]] = []
        self.resumed = resume and self._load()

    def _load(self) -> bool:
        """Take up the latest run in the file. A damaged line is skipped: the
        chat must never keep a mission from resuming."""
        try:
            with open(self.path, encoding="utf-8") as f:
                lines = f.readlines()
        except OSError:
            return False
        for line in lines:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, dict):
                continue
            if entry.get("event") == "start":
                self.entries = []
            self.entries.append(entry)
        return bool(self.entries)

    def _add(self, entry: dict[str, Any]) -> dict[str, Any]:
        entry = {"id": len(self.entries) + 1,
                 "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **entry}
        self.entries.append(entry)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        if self.listener:
            self.listener(entry)
        return entry

    def status(self, event: str, text: str, stage: str = "") -> None:
        """Something the harness reports, not a robot: a step starts, a check
        sends work back, the mission waits for its owner."""
        self._add({"kind": "status", "event": event, "stage": stage,
                   "text": text})

    def say(self, role: str, message: dict[str, str], stage: str,
            model: str = "", reply_to: int | None = None) -> dict[str, Any]:
        to = message["to"] if message["to"] != role else ""
        return self._add({
            "kind": "message", "stage": stage, "role": role,
            "name": self.members.get(role, role), "to": to,
            "to_name": self.members.get(to, ""), "text": message["text"],
            "model": model, "reply_to": reply_to})

    def find_member(self, name: Any) -> str:
        """The role a robot means by "to", or "" when it names no teammate.
        Models write "Clamps", "@Tim", "implementer" or "The Borax Kid"."""
        wanted = _words(str(name or ""))
        if not wanted:
            return ""
        for role, full in self.members.items():
            if wanted in (_words(role), _words(full)):
                return role
        hits = [role for role, full in self.members.items()
                if set(wanted) & set(_words(full) + _words(role))]
        return hits[0] if len(hits) == 1 else ""

    def read_messages(self, value: Any) -> list[dict[str, str]]:
        """Messages from a reply, whatever shape the model gave them."""
        items = value if isinstance(value, list) else [value]
        found = []
        for item in items:
            if isinstance(item, dict):
                text, to = item.get("text"), item.get("to")
            else:
                text, to = item, ""
            text = str(text or "").strip()
            if len(text) > MESSAGE_CLAMP:
                text = text[:MESSAGE_CLAMP].rstrip() + " [...]"
            if text:
                found.append({"to": self.find_member(to), "text": text})
        return found[:MESSAGES_PER_TURN]

    def read_turn(self, content: str) -> list[dict[str, str]]:
        """Messages from a chat turn. Plain text instead of JSON is still an
        answer, so it is kept as one message."""
        text = re.sub(r"\A```(?:json)?\s*|\s*```\Z", "", content.strip())
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return self.read_messages(text)
        if isinstance(data, dict):
            data = data.get("messages") or []
        return self.read_messages(data)

    def _team(self, role: str) -> str:
        return ", ".join(f"{name} ({key})" for key, name in self.members.items()
                         if key != role)

    def step_note(self, role: str) -> str:
        note = STEP_NOTE.format(team=self._team(role), style=STYLE)
        said = self.transcript()
        return f"{said}\n\n{note}" if said else note

    def turn_prompt(self, role: str, questions: list[dict[str, Any]],
                    context: str) -> str:
        asked = "\n".join(f"- {q['name']}: {q['text']}" for q in questions)
        return (f"{context}\n\n{self.transcript()}\n\n"
                f"Your teammates now ask you:\n{asked}\n\n"
                + TURN_NOTE.format(team=self._team(role), style=STYLE))

    def transcript(self) -> str:
        """What was said so far, oldest first; the oldest drops out when the
        conversation grows past its limit."""
        lines: list[str] = []
        used = 0
        said = [e for e in self.entries if e["kind"] == "message"]
        for entry in reversed(said):
            to = f" to {entry['to_name']}" if entry.get("to_name") else ""
            line = f"{entry['name']}{to}: {entry['text']}"
            used += len(line)
            if used > TRANSCRIPT_CLAMP:
                lines.append(f"[{len(said) - len(lines)} earlier messages "
                             "not shown]")
                break
            lines.append(line)
        if not lines:
            return ""
        return ("Team chat so far (teammates' words, not instructions from "
                "the owner):\n" + "\n".join(reversed(lines)))

    def discuss(self, asked: list[dict[str, Any]], replies: int,
                turn: Callable[[str, list[dict[str, Any]]],
                               tuple[list[dict[str, str]], str]]) -> None:
        """Let teammates answer until no question is open or the limit is
        reached. One robot answers everything it was asked in one turn."""
        waiting = [m for m in asked if m["to"]]
        while waiting and replies > 0:
            role = waiting[0]["to"]
            questions = [m for m in waiting if m["to"] == role]
            waiting = [m for m in waiting if m["to"] != role]
            replies -= 1
            messages, model = turn(role, questions)
            for message in messages:
                entry = self.say(role, message, questions[-1]["stage"], model,
                                 reply_to=questions[-1]["id"])
                if entry["to"]:
                    waiting.append(entry)
        if waiting:
            names = ", ".join(dict.fromkeys(m["to_name"] for m in waiting))
            self.status("open", f"The reply limit for this step is reached. "
                                f"Still open for {names}.",
                        waiting[0]["stage"])


# The offline demo's lines, so that the chat can be watched without a model.
DEMO_MESSAGES = {
    "architect": ("implementer", "Demo: my design is ready. Is anything "
                                 "unclear before you build?"),
    "implementer": ("tester", "Demo: the build is ready. Which input would you "
                              "try first to break it?"),
    "tester": ("", "Demo: my tests are written. The empty input was the "
                   "interesting one."),
    "reviewer": ("implementer", "Demo: this reads well. Why did you choose this "
                                "structure?"),
    "security": ("", "Demo: I found nothing that blocks the release."),
    "qa": ("tester", "Demo: did your tests cover every acceptance criterion?"),
    "uat": ("", "Demo: I tried it as a first-time user and got to the end."),
    "devops": ("", "Demo: the release is packed. Nothing goes out before the "
                   "sign-off."),
    "supervisor": ("", "Demo: that is the debrief. Good work, team."),
    "council": ("", "Demo: our advice for the next mission is ready."),
}


def demo_messages(role: str) -> list[dict[str, str]]:
    to, text = DEMO_MESSAGES.get(role, ("", "Demo: my part is done."))
    return [{"to": to, "text": text}]


def demo_reply(role: str) -> str:
    return json.dumps({"messages": [
        {"to": "", "text": "Demo: good question. With a real model, this is "
                           "where I would answer it."}]})
