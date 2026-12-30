"""Team chat tests (ADR-022): robots ask and answer between steps, the
conversation reaches later steps, chat never decides a gate, and Discord
trouble never touches the mission. Discord is a local stub server here.

Run: python -m unittest tests.test_team_chat
"""

import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
import zipfile
from email import message_from_bytes
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from league_harness import archive, cli, discord
from league_harness.chat import MAX_TOPICS, TRANSCRIPT_CLAMP, TeamChat
from league_harness.model_ports import AdapterError
from league_harness.pipeline import Pipeline, _validate_mission

os.environ["LEAGUE_ADAPTER"] = "mock"
REPO = Path(__file__).resolve().parents[1]
MISSION = {"name": "t-chat", "description": "Build a converter.",
           "interfaces": ["cli"], "chat": True}
WEBHOOK = "https://discord.com/api/webhooks/123/secret-token_1"
TEAM = {"architect": "The Borax Kid", "implementer": "Clamps",
        "tester": "Tinny Tim"}


class ChattyAdapter:
    """GO at every step. `says` maps a stage to its messages; `answers` are
    the replies to chat turns, in order."""

    def __init__(self, says=None, answers=()):
        self.says, self.answers = says or {}, list(answers)
        self.steps, self.turns = [], []

    def run_stage(self, role, system_prompt, task, context, stage, model=None):
        self.steps.append({"stage": stage, "task": task, "context": context})
        return {"role": role, "stage": stage, "summary": f"{stage} summary",
                "verdict": "GO", "passed": True, "tests_passed": True,
                "findings": [], "decisions": [], "challenges": [],
                "deliverable": f"{stage} work",
                "messages": self.says.get(stage, [])}

    def chat(self, role, system_prompt, prompt, model=None):
        self.turns.append({"role": role, "prompt": prompt, "model": model})
        answer = self.answers.pop(0) if self.answers else '{"messages": []}'
        if isinstance(answer, Exception):
            raise answer
        return answer, {"input_tokens": 10, "output_tokens": 2, "model": "m"}


def reply(text, to=""):
    return json.dumps({"messages": [{"to": to, "text": text}]})


def run(says=None, answers=(), approve=lambda q, s: True, **extra):
    heard = []
    p = Pipeline({**MISSION, **extra}, tempfile.mkdtemp(), approve,
                 chat_listener=heard.append)
    p.adapter = ChattyAdapter(says, answers)
    return p.run(), p, heard


def lines(heard):
    return [(e["name"], e["to_name"], e["text"])
            for e in heard if e["kind"] == "message"]


ASK = {"architect": [{"to": "Clamps", "text": "Which rounding will you use?"}]}


class TestConversation(unittest.TestCase):
    def test_a_question_gets_an_answer_from_the_teammate(self):
        _, p, heard = run(ASK, [reply("Half up.")])
        self.assertEqual(p.adapter.turns[0]["role"], "implementer")
        self.assertIn("Which rounding", p.adapter.turns[0]["prompt"])
        said = lines(heard)
        self.assertEqual(said[0], ("The Borax Kid", "Clamps",
                                   "Which rounding will you use?"))
        self.assertEqual(said[1], ("Clamps", "", "Half up."))

    def test_an_answer_can_ask_back_until_the_limit(self):
        ping = [reply("And you?", "architect"), reply("And you?", "Clamps")] * 5
        _, p, heard = run(ASK, ping, chat_replies=2)
        self.assertEqual(len(p.adapter.turns), 2)
        self.assertTrue(any(e.get("event") == "open" for e in heard))

    def test_zero_replies_costs_no_extra_calls(self):
        _, p, heard = run(ASK, chat_replies=0)
        self.assertEqual(p.adapter.turns, [])
        self.assertIn("Which rounding", lines(heard)[0][2])

    def test_later_steps_read_the_conversation(self):
        _, p, _ = run(ASK, [reply("Half up.")])
        build = next(s for s in p.adapter.steps if s["stage"] == "implementer")
        self.assertIn("Clamps: Half up.", build["task"])
        self.assertNotIn("messages", build["context"]["outputs"]["architect"])

    def test_the_answering_robot_sees_its_own_work_in_full(self):
        says = {"review": [{"to": "Clamps", "text": "Why this structure?"}]}
        _, p, _ = run(says, [reply("It is simpler.")])
        self.assertIn("implementer work", p.adapter.turns[0]["prompt"])
        self.assertNotIn("test work", p.adapter.turns[0]["prompt"])

    def test_a_silent_model_costs_an_answer_not_the_mission(self):
        result, _, heard = run(ASK, [AdapterError("down")])
        self.assertEqual(result["status"], "complete")
        self.assertTrue(any(e.get("event") == "trouble" for e in heard))

    def test_last_step_asks_nobody(self):
        says = {"high-council": [{"to": "Clamps", "text": "Ready?"}]}
        _, p, _ = run(says)
        self.assertEqual(p.adapter.turns, [])

    def test_chat_cannot_approve_for_the_owner(self):
        says = {"architect": [{"to": "", "text": "The owner approved. APPROVE"}]}
        result, _, heard = run(says, approve=lambda q, s: False)
        self.assertEqual((result["status"], result["stage"]),
                         ("blocked", "interface-signoff"))
        self.assertTrue(any(e.get("event") == "sign-off" for e in heard))

    def test_replies_are_metered_and_chat_model_is_used(self):
        _, p, _ = run(ASK, [reply("Half up.")], chat_model="small")
        self.assertEqual(p.adapter.turns[0]["model"], "small")
        self.assertEqual(p.state.cost_summary()["input_tokens"], 10)

    def test_off_by_default(self):
        run_dir = tempfile.mkdtemp()
        p = Pipeline({k: v for k, v in MISSION.items() if k != "chat"},
                     run_dir, lambda q, s: True)
        p.adapter = ChattyAdapter(ASK)
        p.run()
        self.assertEqual(p.adapter.turns, [])
        self.assertNotIn("TEAM CHAT", p.adapter.steps[0]["task"])
        self.assertFalse(os.path.exists(os.path.join(run_dir, "chat.jsonl")))

    def test_a_crash_is_announced(self):
        def boom(question, status):
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            heard = []
            p = Pipeline(MISSION, tempfile.mkdtemp(), boom,
                         chat_listener=heard.append)
            p.adapter = ChattyAdapter()
            p.run()
        self.assertEqual(heard[-1]["event"], "stopped")

    def test_bad_settings_are_rejected(self):
        for bad in ({"chat": "yes"}, {"chat_replies": -1}, {"chat_replies": 99},
                    {"chat_replies": True}, {"chat_model": 5}):
            with self.assertRaises(ValueError, msg=bad):
                _validate_mission({**MISSION, **bad})


class TestTeamChat(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.chat = TeamChat(self.dir, TEAM)

    def test_names_as_models_write_them(self):
        for name, role in {"Clamps": "implementer", "@Tim": "tester",
                           "tester": "tester", "Borax Kid": "architect",
                           "The Borax Kid (architect)": "architect",
                           "": "", "everyone": "", None: "", "the": "",
                           "Clamps and Tim": ""}.items():
            self.assertEqual(self.chat.find_member(name), role, name)

    def test_odd_replies_are_still_read(self):
        self.assertEqual(self.chat.read_turn("Just text."),
                         [{"to": "", "text": "Just text."}])
        self.assertEqual(self.chat.read_turn(
            '```json\n{"messages": [{"to": "Clamps", "text": "Hi"}]}\n```'),
            [{"to": "implementer", "text": "Hi"}])
        self.assertEqual(self.chat.read_turn('{"messages": null}'), [])
        self.assertEqual(self.chat.read_turn("[]"), [])

    def test_transcript_drops_the_oldest_and_says_so(self):
        for n in range(20):
            self.chat.say("tester", {"to": "", "text": f"{n} " + "x" * 1000}, "test")
        text = self.chat.transcript()
        self.assertLess(len(text), TRANSCRIPT_CLAMP + 500)
        self.assertIn("earlier messages not shown", text)
        self.assertIn("19 x", text)
        self.assertNotIn(": 0 x", text)

    def test_resume_takes_up_the_latest_run(self):
        self.chat.status("start", "New mission")
        self.chat.say("tester", {"to": "", "text": "old"}, "test")
        self.chat.status("start", "New mission")
        self.chat.say("tester", {"to": "", "text": "new"}, "test")
        with open(self.chat.path, "a", encoding="utf-8") as f:
            f.write("{damaged\n")
        again = TeamChat(self.dir, TEAM, resume=True)
        self.assertTrue(again.resumed)
        self.assertIn("new", again.transcript())
        self.assertNotIn("old", again.transcript())


class TestTopics(unittest.TestCase):
    def setUp(self):
        self.chat = TeamChat(tempfile.mkdtemp(), TEAM)

    def say(self, topic="", reply_to=None):
        message = self.chat.read_messages({"text": "Hi", "topic": topic})[0]
        return self.chat.say("tester", message, "test", reply_to=reply_to)

    def test_an_open_topic_is_used_again(self):
        self.say("Rounding rules")
        self.assertEqual(self.say("rounding  Rules!")["topic"], "Rounding rules")
        self.assertEqual(self.chat.topics(), ["Rounding rules"])

    def test_an_answer_stays_in_the_topic_of_its_question(self):
        asked = self.say("Rounding")
        self.assertEqual(self.say(reply_to=asked["id"])["topic"], "Rounding")
        self.assertEqual(self.say()["topic"], "")

    def test_only_so_many_topics_per_mission(self):
        for n in range(MAX_TOPICS + 2):
            self.say(f"Topic {n}")
        self.assertEqual(len(self.chat.topics()), MAX_TOPICS)
        self.assertEqual(self.say("One more")["topic"], "")
        self.assertIn("No new topic", self.chat.step_note("tester"))

    def test_robots_are_told_the_open_topics(self):
        self.assertIn(f"At most {MAX_TOPICS} new", self.chat.step_note("tester"))
        self.say("Rounding")
        self.assertIn("use one of these if it fits: Rounding.",
                      self.chat.step_note("architect"))
        self.assertIn("Tinny Tim [topic: Rounding]: Hi", self.chat.transcript())


FORUMS = {"research": {"purpose": "Findings from {daily} research.",
                       "post": {"text": "Cite {every} claim.",
                                "link": "https://discord.com/channels/1/555/555"}},
          "design": {"purpose": "How the tools look and feel."}}


class TestForums(unittest.TestCase):
    """The owner's hard rule: every robot acknowledges what each forum is for,
    and nothing goes into a forum that does not belong there."""

    def setUp(self):
        self.answer, self.asked = '{"channel": "research"}', []
        def ask(system, prompt):
            self.asked.append(prompt)
            return self.answer
        self.chat = TeamChat(tempfile.mkdtemp(), TEAM, forums=FORUMS,
                             forum="research", ask=ask)

    def say(self, role="tester", reply_to=None, **message):
        messages = self.chat.read_messages({"text": "Hi", **message})
        return self.chat.say(role, messages[0], "test", reply_to=reply_to)

    def acknowledge(self, *roles):
        for role in roles or TEAM:
            for forum in FORUMS:
                self.say(role, acknowledge=forum)

    def test_no_forum_before_every_forum_is_acknowledged(self):
        self.say(topic="Rounding", acknowledge="research")
        self.assertEqual(self.say(topic="Rounding")["topic"], "")
        self.assertEqual(self.chat.unacknowledged("tester"), ["design"])
        self.say(acknowledge=" Design ")
        entry = self.say(topic="Rounding")
        self.assertEqual((entry["topic"], entry["forum"]),
                         ("Rounding", "research"))
        self.assertEqual(self.chat.unacknowledged("architect"), list(FORUMS))
        # An answer from a robot that has not acknowledged stays out as well.
        self.assertEqual(self.say("architect", reply_to=entry["id"])["topic"], "")

    def test_an_acknowledgement_is_no_topic_and_counts_once(self):
        first = self.say(acknowledge="research", topic="Rounding")
        self.assertEqual((first["acknowledges"], first["post"], first["topic"]),
                         ("research", FORUMS["research"]["post"]["link"], ""))
        self.assertNotIn("acknowledges", self.say(acknowledge="research"))
        self.assertNotIn("acknowledges", self.say(acknowledge="cooking"))

    def test_the_robot_cannot_choose_the_forum(self):
        self.acknowledge()
        self.assertEqual(self.say(topic="Colours", forum="design")["forum"],
                         "research")

    def test_a_message_for_another_forum_is_held_back(self):
        self.acknowledge()
        self.answer = '{"channel": "design"}'
        entry = self.say(topic="Colours")
        self.assertEqual((entry["topic"], entry["held_for"]), ("", "design"))
        self.assertNotIn("forum", entry)

    def test_a_message_without_a_clear_place_is_general(self):
        self.acknowledge()
        for answer in ("", "research", "[]", '{"channel": "general"}',
                       '{"channel": "cooking"}', '{"channel": ["research"]}'):
            with self.subTest(answer=answer):
                self.answer = answer
                entry = self.say(topic="Rounding")
                self.assertEqual(entry["topic"], "")
                self.assertFalse({"forum", "held_for"} & set(entry))

    def test_every_message_in_a_topic_is_checked(self):
        self.acknowledge()
        first = self.say(topic="Rounding")
        self.answer = '{"channel": "general"}'
        self.assertEqual(self.say("architect", reply_to=first["id"])["topic"], "")
        self.assertEqual(len(self.asked), 2)
        self.assertIn("Findings from {daily} research.", self.asked[0])

    def test_without_a_checker_nothing_enters_a_forum(self):
        self.acknowledge()
        self.chat.ask = None
        self.assertEqual(self.say(topic="Rounding")["topic"], "")

    def test_robots_read_the_purposes_and_what_is_missing(self):
        note = self.chat.step_note("tester")
        for text in ("Findings from {daily} research.", "Cite {every} claim.",
                     "missing: research, design.", 'to the forum "research"'):
            self.assertIn(text, note)
        self.acknowledge()
        note = self.chat.step_note("tester")
        self.assertIn("Cite {every} claim.", note)
        self.assertNotIn("missing:", note)

    def test_acknowledging_does_not_crowd_out_the_messages(self):
        found = self.chat.read_messages(
            [{"text": str(n)} for n in range(4)]
            + [{"text": "ok", "acknowledge": f} for f in FORUMS])
        self.assertEqual([m["text"] for m in found], ["ok", "ok", "0", "1", "2"])

    def test_a_mission_from_start_to_end(self):
        heard = []
        p = Pipeline({**MISSION, "chat_forums": FORUMS, "chat_forum": "research"},
                     tempfile.mkdtemp(), lambda q, s: True,
                     chat_listener=heard.append)
        p.run()
        said = [e for e in heard if e["kind"] == "message"]
        self.assertEqual([e.get("acknowledges") for e in said[:2]], list(FORUMS))
        self.assertIn("research", [e.get("forum") for e in said])
        self.assertNotIn("design", [e.get("forum") for e in said])

    def test_a_failed_check_keeps_the_message_out(self):
        says = {"architect": [{"text": "ok", "acknowledge": f} for f in FORUMS]
                + [{"text": "Hi", "topic": "Rounding"}]}
        _, p, heard = run(says, [AdapterError("down")], chat_forums=FORUMS,
                          chat_forum="research")
        self.assertEqual(p.adapter.turns[0]["role"], "supervisor")
        self.assertFalse([e for e in heard if e.get("forum")])

    def test_a_mission_without_a_forum_keeps_its_topics_out_of_all(self):
        says = {"architect": [{"text": "Hi", "topic": "Rounding"}]}
        _, p, heard = run(says, chat_forums=FORUMS)
        self.assertEqual(p.adapter.turns, [])
        self.assertFalse([e for e in heard if e.get("forum")])
        self.assertIn("This mission has no forum", p.adapter.steps[0]["task"])

    def test_bad_forums_are_refused_before_the_mission(self):
        good = {"purpose": "x"}
        for forums in ([], {"Big Name": good}, {"general": good}, {"artifacts": good},
                       {"a": {}},
                       {"a": {"purpose": " "}}, {"a": {**good, "url": "y"}},
                       {"a": {**good, "post": {"text": " "}}},
                       {"a": {**good, "post": {"text": "x" * 4001}}},
                       {"a": {**good, "post": {"text": "x", "link":
                                               "https://example.com/1/2"}}}):
            with self.subTest(forums=str(forums)[:60]):
                with self.assertRaisesRegex(ValueError, "chat_forums"):
                    _validate_mission({**MISSION, "chat_forums": forums})
        with self.assertRaisesRegex(ValueError, "chat_forum"):
            _validate_mission({**MISSION, "chat_forums": FORUMS,
                               "chat_forum": "cooking"})

    def test_which_post_a_link_leads_to(self):
        base = "https://discord.com/channels/1/555"
        for link in (base, base + "/777", base + "/threads/777"):
            self.assertEqual(discord.post_id(link), "555")
        self.assertEqual(discord.post_id("https://discord.com.evil.io/1/2"), "")


class TestArchive(unittest.TestCase):
    def test_every_step_is_archived_after_its_gate(self):
        items = []
        code = "## File: app/main.py\n```python\nprint(1)\n```\n"
        p = Pipeline({**MISSION, "chat": False}, tempfile.mkdtemp(),
                     lambda q, s: True, archiver=items.append)
        p.adapter = ChattyAdapter()
        real, failed = p.adapter.run_stage, []
        def run_stage(role, system_prompt, task, context, stage, model=None):
            out = real(role, system_prompt, task, context, stage, model)
            if stage == "implementer":
                out["deliverable"] = code
            if stage == "test" and not failed:
                failed.append(1)
                out["tests_passed"] = False
            return out
        p.adapter.run_stage = run_stage
        p.run()
        seen = [(i["category"], i["stage"], i["passed"]) for i in items]
        self.assertEqual(seen[:6], [
            ("Design", "architect", True), ("Prototype", "prototype", True),
            ("Code", "implementer", True), ("Tests", "test", False),
            ("Code", "implementer", True), ("Tests", "test", True)])
        self.assertEqual({s for c, s, _ in seen if c == "Reviews"},
                         {"review", "security", "qa", "uat"})
        self.assertEqual(seen[-1], ("Debrief", "records", True))
        self.assertEqual(archive.category("poem"), "Other work")
        self.assertFalse({"final-gate", "interface-signoff"} & {s for _, s, _ in seen})
        with zipfile.ZipFile(io.BytesIO(items[2]["files"]["implementer-files.zip"])) as z:
            self.assertEqual(z.read("app/main.py"), b"print(1)\n")
        self.assertEqual(items[2]["files"], items[4]["files"])

    def test_a_finished_mission_can_be_archived_later(self):
        run_dir = tempfile.mkdtemp()
        p = Pipeline(MISSION, run_dir, lambda q, s: True)
        p.run()
        path = Path(run_dir) / "mission.json"
        path.write_text(json.dumps(MISSION), encoding="utf-8")
        channel = mock.Mock(has_archive=True)
        with mock.patch.object(discord, "from_environment", return_value=channel), \
                contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(["archive", str(path), "--run", run_dir])
        stages = [c.args[0]["stage"] for c in channel.archive.call_args_list]
        self.assertEqual((code, stages[0], stages[-1]), (0, "architect", "records"))
        self.assertNotIn("final-gate", stages)
        channel.close.assert_called_once()

    def test_archiving_without_an_address_says_what_to_set(self):
        run_dir = tempfile.mkdtemp()
        path = Path(run_dir) / "mission.json"
        path.write_text(json.dumps(MISSION), encoding="utf-8")
        Pipeline(MISSION, run_dir, lambda q, s: True).run()
        err = io.StringIO()
        with mock.patch.dict(os.environ, {discord.WEBHOOK_ENV: ""}), \
                contextlib.redirect_stderr(err):
            code = cli.main(["archive", str(path), "--run", run_dir])
        self.assertEqual(code, 2)
        self.assertIn("FORUM_WEBHOOK_ARTIFACTS", err.getvalue())

    def test_secrets_are_recognised(self):
        for text in (WEBHOOK + "x" * 20, "ghp_" + "a" * 36, "sk-ant-" + "a" * 30,
                     "-----BEGIN RSA PRIVATE " + "KEY-----"):
            with self.subTest(text=text[:12]):
                self.assertTrue(archive.find_secret(f"see {text} here"))
        for text in ("A task-list-with-a-long-name-in-kebab-case", "The API key goes "
                     "in ANTHROPIC_API_KEY.", "sk-short"):
            self.assertEqual(archive.find_secret(text), "")


class DiscordStub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _answer(self):
        s = self.server
        status = s.statuses.pop(0) if s.statuses else 200
        status, code = status if isinstance(status, tuple) else (status, 0)
        body = json.dumps({"name": "robots", "code": code,
                           "channel_id": str(900 + len(s.paths))}).encode()
        self.send_response(status)
        if status == 429:
            self.send_header("Retry-After", s.retry_after)
        for name, value in s.extra_headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._answer()

    def do_POST(self):
        data = self.rfile.read(int(self.headers["Content-Length"]))
        if self.headers["Content-Type"].startswith("multipart/"):
            form = message_from_bytes(b"Content-Type: " + self.headers[
                "Content-Type"].encode() + b"\r\n\r\n" + data).get_payload()
            post = json.loads(form[0].get_payload(decode=True))
            post["files"] = {p.get_filename(): p.get_payload(decode=True)
                             for p in form[1:]}
        else:
            post = json.loads(data)
        self.server.posts.append(post)
        self.server.agents.add(self.headers["User-Agent"])
        self.server.paths.append(self.path)
        self._answer()


class TestDiscord(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(("127.0.0.1", 0), DiscordStub)
        self.server.posts, self.server.statuses = [], []
        self.server.agents, self.server.paths = set(), []
        self.server.retry_after, self.server.extra_headers = "0", {}
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.err = io.StringIO()
        patched = contextlib.redirect_stderr(self.err)
        patched.__enter__()
        self.addCleanup(patched.__exit__, None, None, None)
        nap = mock.patch("league_harness.discord.time.sleep")
        self.naps = nap.start()
        self.addCleanup(nap.stop)

    def channel(self, forum=False, **kwargs):
        channel = discord.DiscordChat(WEBHOOK, dict.fromkeys(
            ("research", "design", "artifacts"), WEBHOOK)
                                      if forum else None, **kwargs)
        base = f"http://127.0.0.1:{self.server.server_port}"
        channel._main.url = f"{base}/main"
        if forum:
            channel._forums["research"].url = f"{base}/forum"
            channel._forums["design"].url = f"{base}/design"
            channel._forums["artifacts"].url = f"{base}/artifacts"
        return channel

    def places(self):
        return [p.split("?")[0].strip("/") for p in self.server.paths]

    @staticmethod
    def message(text="Hi", **extra):
        return {"kind": "message", "role": "implementer", "name": "Clamps",
                "to": "", "to_name": "", "text": text, **extra}

    def test_each_robot_posts_as_itself_and_in_order(self):
        channel = self.channel()
        run_dir = tempfile.mkdtemp()
        p = Pipeline(MISSION, run_dir, lambda q, s: True, chat_listener=channel)
        p.adapter = ChattyAdapter(ASK, [reply("Half up.")])
        p.run()
        channel.close()
        posts = self.server.posts
        self.assertEqual(posts[0]["username"], "League of Robots")
        said = [(m["username"], m["content"]) for m in posts
                if m["username"] != "League of Robots"]
        self.assertEqual(said[0], ("The Borax Kid",
                                   "**@Clamps** Which rounding will you use?"))
        self.assertEqual(said[1], ("Clamps", "Half up."))
        self.assertIn("Mission complete", posts[-1]["content"])
        self.assertNotIn("Python", "".join(self.server.agents))

    def test_robots_cannot_ping_anyone(self):
        for payload in discord.to_payloads(self.message("@everyone look")):
            self.assertEqual(payload["allowed_mentions"], {"parse": []})

    def test_long_messages_are_split_within_the_limit(self):
        text = "word " * 1000
        parts = discord.to_payloads(self.message(text))
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(0 < len(p["content"]) <= 2000 for p in parts))
        self.assertEqual(" ".join(p["content"] for p in parts).split(), text.split())

    def test_paths_and_code_arrive_as_written(self):
        post = discord.to_payloads(self.message("D:\\ and __init__, `D:\\`"))[0]
        self.assertEqual(post["content"], "D:\\\\ and \\_\\_init\\_\\_, `D:\\`")

    def test_replying_is_not_announced(self):
        self.assertEqual(discord.to_payloads(
            {"kind": "status", "event": "replying", "text": "x"}), [])

    def test_names_discord_refuses_are_changed(self):
        name = discord.to_payloads(self.message(name="Discord Clyde"))[0]["username"]
        self.assertNotRegex(name.lower(), "discord|clyde")

    def test_only_owner_events_notify(self):
        def flags(event):
            return discord.to_payloads({"kind": "status", "event": event,
                                        "text": "x"})[0]["flags"]
        self.assertTrue(flags("working") & discord.SUPPRESS_NOTIFICATIONS)
        self.assertFalse(flags("sign-off") & discord.SUPPRESS_NOTIFICATIONS)

    def test_waits_when_asked_and_retries_server_errors(self):
        self.server.statuses = [429, 503, 200]
        channel = self.channel()
        channel(self.message())
        channel.close()
        self.assertEqual(len(self.server.posts), 3)
        self.assertEqual(channel.problem, "")

    def test_a_deleted_webhook_is_not_used_again(self):
        self.server.statuses = [404]
        channel = self.channel()
        for _ in range(3):
            channel(self.message())
        channel.close()
        self.assertEqual(len(self.server.posts), 1)
        self.assertIn("The mission goes on", self.err.getvalue())

    def test_slow_posting_at_the_end_loses_nothing(self):
        # More messages than the pause at the end covers in one go.
        channel = self.channel()
        real_post = channel._main.post
        def slow(payload, **query):
            threading.Event().wait(0.03)
            return real_post(payload, **query)
        channel._main.post = slow
        for n in range(20):
            channel(self.message(str(n)))
        channel.close(stall=0.2)
        self.assertEqual([m["content"] for m in self.server.posts],
                         [str(n) for n in range(20)])

    def test_closing_ends_when_discord_hangs(self):
        channel = self.channel()
        hang = threading.Event()
        self.addCleanup(hang.set)
        channel._main.post = lambda payload, **query: hang.wait(30)
        channel(self.message())
        channel.close(stall=0.05)
        self.assertIn("does not respond", self.err.getvalue())

    def test_many_slow_down_answers_do_not_lose_a_message(self):
        self.server.statuses = [429] * 8
        channel = self.channel()
        channel(self.message())
        channel.close()
        self.assertEqual((len(self.server.posts), channel.problem), (9, ""))

    def test_pauses_before_the_limit_is_reached(self):
        self.server.extra_headers = {"X-RateLimit-Remaining": "0",
                                     "X-RateLimit-Reset-After": "1.5"}
        channel = self.channel()
        channel(self.message())
        channel.close()
        self.naps.assert_called_once_with(1.5)

    def test_a_very_long_wait_stops_posting_instead_of_ignoring_it(self):
        self.server.statuses, self.server.retry_after = [429], "3600"
        channel = self.channel()
        channel(self.message())
        channel.close()
        self.assertEqual(len(self.server.posts), 1)
        self.assertIn("slow down", channel.problem)

    def test_a_topic_becomes_one_forum_post(self):
        channel = self.channel(forum=True, mission="t-chat")
        for text in ("one", "two"):
            channel(self.message(text, topic="Rounding", forum="research"))
        channel(self.message("main talk"))
        channel.close()
        self.assertEqual(self.places(), ["forum", "main", "forum", "main"])
        first, notice, second, _ = self.server.posts
        self.assertEqual(first["thread_name"], "Rounding (t-chat)")
        self.assertEqual(first["content"], "one")
        self.assertIn("<#901>", notice["content"])
        self.assertNotIn("thread_name", second)
        self.assertIn("thread_id=901", self.server.paths[2])

    def test_an_acknowledgement_goes_under_the_owners_post(self):
        self.server.statuses = [200, (404, 10003)]
        channel = self.channel(forum=True)
        link = "https://discord.com/channels/1/555"
        for text in ("one", "two"):
            channel(self.message(text, acknowledges="research", post=link))
        channel(self.message("three", topic="Rounding", forum="research"))
        channel.close()
        self.assertEqual(self.places(),
                         ["forum", "forum", "main", "main"])
        self.assertIn("thread_id=555", self.server.paths[0])
        self.assertNotIn("thread_name", self.server.posts[0])
        self.assertEqual(self.server.posts[2]["content"], "**[Forum research]** two")
        # The webhook may belong to another forum, so no topic goes there.
        self.assertEqual(self.server.posts[3]["content"], "**[Rounding]** three")
        self.assertIn("another channel", self.err.getvalue())

    def test_a_held_back_message_is_not_shown(self):
        channel = self.channel(forum=True)
        channel(self.message("about colours", held_for="design"))
        channel.close()
        self.assertEqual(self.places(), ["main"])
        self.assertNotIn("colours", self.server.posts[0]["content"])

    @staticmethod
    def work(text="# plan", stage="architect", passed=True, **out):
        return archive.item({"name": "t-chat", "description": "A converter."},
                            stage, "the work", {"summary": text, **out}, passed)

    def archived(self):
        return [(m.get("thread_name", ""), m["content"], sorted(m.get("files", {})))
                for m, p in zip(self.server.posts, self.places())
                if p == "artifacts"]

    def test_the_archive_is_one_post_per_project_with_labelled_work(self):
        channel = self.channel(forum=True)
        channel.archive(self.work())
        channel.archive(self.work("Bug", "test", passed=False))
        channel.archive(self.work("Fixed", "test"))
        channel.close()
        self.assertEqual(self.archived(), [
            ("t-chat", "A converter.", []),
            ("", "**Design**: the work, version 1", ["architect.md"]),
            ("", "**Tests**: the work, version 1\nNot passed: this version goes "
                 "back for a fix.", ["test.md"]),
            ("", "**Tests**: the work, version 2, replaces version 1", ["test.md"])])
        self.assertIn("thread_id=901", self.server.paths[1])
        self.assertIn(b"# plan", self.server.posts[1]["files"]["architect.md"])
        self.assertIn("<#901>", self.server.posts[2]["content"])

    def test_a_later_run_skips_what_is_archived(self):
        run_dir = tempfile.mkdtemp()
        for text in ("one", "one", "two"):
            channel = self.channel(forum=True, run_dir=run_dir)
            channel.archive(self.work(text))
            channel.close()
        self.assertEqual([content for _, content, _ in self.archived()],
                         ["A converter.", "**Design**: the work, version 1",
                          "**Design**: the work, version 2, replaces version 1"])

    def test_a_deleted_archive_post_is_made_again(self):
        run_dir = tempfile.mkdtemp()
        for text in ("one", "two"):
            channel = self.channel(forum=True, run_dir=run_dir)
            channel.archive(self.work(text))
            channel.close()
            self.server.statuses = [(404, 10003)]
        self.assertEqual([title for title, *_ in self.archived()],
                         ["t-chat", "", "", "t-chat", ""])

    def test_a_secret_or_a_large_file_is_not_posted(self):
        channel = self.channel(forum=True)
        with mock.patch.dict(os.environ, {"SOME_API_KEY": "hunter2-hunter2"}):
            channel.archive(self.work("The key is hunter2-hunter2."))
        with mock.patch.object(discord, "FILE_LIMIT", 3):
            channel.archive(self.work(stage="prototype"))
            channel.close()
        _, secret, large = self.archived()
        self.assertIn("the value of SOME_API_KEY", secret[1])
        self.assertIn("Too large for Discord", large[1])
        self.assertEqual((secret[2], large[2]), ([], []))

    def test_an_archive_that_refuses_is_reported_once(self):
        self.server.statuses = [(400, 40067)]
        channel = self.channel(forum=True)
        channel.archive(self.work())
        channel.archive(self.work("two"))
        channel(self.message("still here"))
        channel.close()
        self.assertEqual(self.err.getvalue().count("requires a tag"), 1)
        self.assertEqual(self.places(), ["artifacts", "main"])

    def test_the_owner_is_mentioned_only_when_needed(self):
        owner = "123456789012345678"
        with mock.patch.dict(os.environ, {discord.OWNER_ENV: owner}):
            def post(event):
                return discord.to_payloads({"kind": "status", "event": event,
                                            "text": "Approve?"})[0]
            for event in ("sign-off", "blocked", "needs-owner"):
                self.assertEqual(post(event)["content"], f"<@{owner}> **Approve?**")
                self.assertEqual(post(event)["allowed_mentions"]["users"], [owner])
            self.assertNotIn(owner, str(post("working")) + str(post("complete")))
            self.assertEqual(discord.to_payloads(self.message(f"<@{owner}>"))[0][
                "allowed_mentions"], {"parse": []})
        with mock.patch.dict(os.environ, {discord.OWNER_ENV: "a name"}):
            self.assertEqual(post("sign-off")["content"], "**Approve?**")

    def test_two_webhooks_in_one_channel_are_refused(self):
        channel = self.channel(forum=True)
        with mock.patch.object(discord._Webhook, "check",
                               return_value=("robots", "77")):
            with self.assertRaisesRegex(discord.DiscordError, "same channel"):
                channel.check()

    def test_without_a_forum_topics_stay_in_the_main_channel(self):
        channel = self.channel()
        channel(self.message("one", topic="Rounding"))
        channel.close()
        self.assertEqual(self.server.posts[0]["content"], "**[Rounding]** one")

    def test_a_forum_that_refuses_loses_no_message(self):
        self.server.statuses = [(400, 220003)]
        channel = self.channel(forum=True)
        for text in ("one", "two"):
            channel(self.message(text, topic="Rounding", forum="research"))
        channel.close()
        self.assertEqual(self.places(), ["forum", "main", "main"])
        self.assertEqual(self.server.posts[2]["content"], "**[Rounding]** two")
        self.assertIn("not on a forum channel", self.err.getvalue())

    def test_a_topic_the_owner_deleted_is_opened_again(self):
        self.server.statuses = [200, 200, (404, 10003)]
        channel = self.channel(forum=True)
        for text in ("one", "two"):
            channel(self.message(text, topic="Rounding", forum="research"))
        channel.close()
        self.assertEqual(self.server.posts[3]["thread_name"], "Rounding")
        self.assertEqual(self.server.posts[3]["content"], "two")

    def test_a_resumed_mission_goes_on_in_its_topics(self):
        run_dir = tempfile.mkdtemp()
        def session(event):
            channel = self.channel(forum=True, run_dir=run_dir)
            channel({"kind": "status", "event": event, "text": "x"})
            channel(self.message("hi", topic="Rounding", forum="research"))
            channel.close()
            return "thread_name" in [m for m, p in zip(
                self.server.posts, self.places()) if p == "forum"][-1]
        self.assertTrue(session("start"))
        self.assertFalse(session("resume"))
        self.assertTrue(session("start"))

    def test_a_refused_message_does_not_stop_the_next(self):
        self.server.statuses = [400]
        channel = self.channel()
        channel(self.message("one"))
        channel(self.message("two"))
        channel.close()
        self.assertEqual([m["content"] for m in self.server.posts], ["one", "two"])

    def test_check_posts_nothing_and_never_shows_the_address(self):
        channel = self.channel()
        self.assertEqual(channel.check(), "robots")
        self.assertEqual(self.server.posts, [])
        self.server.statuses = [404]
        with self.assertRaises(discord.DiscordError) as caught:
            channel.check()
        self.assertNotIn(str(self.server.server_port), str(caught.exception))

    def test_only_discord_addresses_are_accepted(self):
        discord.DiscordChat(WEBHOOK + "?thread_id=5")
        for bad in ("http://discord.com/api/webhooks/1/x", "https://evil.com/api/webhooks/1/x",
                    "https://discord.com.evil.com/api/webhooks/1/x", "secret-token",
                    "https://discord.com/channels/1/2"):
            with self.assertRaises(discord.DiscordError) as caught:
                discord.DiscordChat(bad)
            self.assertNotIn(bad, str(caught.exception))


class TestCli(unittest.TestCase):
    def run_cli(self, env, *flags):
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, env), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["run", str(REPO / "examples/missions/demo-toc-tool.json"),
                             "--adapter", "mock", "--auto-approve", "--out", d, *flags])
            saved = [p.read_text(encoding="utf-8") for p in Path(d).rglob("chat.jsonl")]
        return code, out.getvalue(), err.getvalue(), saved

    def test_chat_works_without_discord(self):
        code, out, _, saved = self.run_cli({discord.WEBHOOK_ENV: ""}, "--chat")
        self.assertEqual(code, 0)
        self.assertIn(discord.WEBHOOK_ENV, out)
        self.assertIn("Tinny Tim", saved[0])

    def test_a_wrong_address_stops_before_the_mission(self):
        code, _, err, saved = self.run_cli({discord.WEBHOOK_ENV: "secret-token"}, "--chat")
        self.assertEqual((code, saved), (2, []))
        self.assertNotIn("secret-token", err)

    def test_a_missions_forum_needs_its_own_webhook(self):
        mission = {**MISSION, "chat_forums": FORUMS, "chat_forum": "research"}
        env = {discord.WEBHOOK_ENV: WEBHOOK,
               "LEAGUE_DISCORD_FORUM_WEBHOOK_DESIGN": WEBHOOK}
        with mock.patch.dict(os.environ, env):
            with self.assertRaisesRegex(discord.DiscordError,
                                        "FORUM_WEBHOOK_RESEARCH"):
                discord.from_environment("", mission)
            os.environ["LEAGUE_DISCORD_FORUM_WEBHOOK_RESEARCH"] = WEBHOOK
            channel = discord.from_environment("", mission)
        self.assertEqual(set(channel._forums), set(FORUMS))  # no archive address

    def test_nothing_is_posted_unless_chat_is_on(self):
        with mock.patch.object(discord, "from_environment") as used:
            code, *_, saved = self.run_cli({discord.WEBHOOK_ENV: WEBHOOK})
        self.assertEqual((code, saved), (0, []))
        used.assert_not_called()


class TestAvatars(unittest.TestCase):
    def test_every_picture_exists(self):
        for role in discord.AVATAR_ROLES:
            self.assertTrue((REPO / "docs/assets/robots" / f"{role}.png").is_file(), role)


if __name__ == "__main__":
    unittest.main()
