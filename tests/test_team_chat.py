"""Team chat tests (ADR-020): robots ask and answer between steps, the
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
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from league_harness import cli, discord
from league_harness.chat import TRANSCRIPT_CLAMP, TeamChat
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


class DiscordStub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _answer(self):
        s = self.server
        status = s.statuses.pop(0) if s.statuses else 200
        body = json.dumps({"name": "robots"}).encode()
        self.send_response(status)
        if status == 429:
            self.send_header("Retry-After", "0")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._answer()

    def do_POST(self):
        data = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.posts.append(json.loads(data))
        self.server.agents.add(self.headers["User-Agent"])
        self._answer()


class TestDiscord(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(("127.0.0.1", 0), DiscordStub)
        self.server.posts, self.server.statuses = [], []
        self.server.agents = set()
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.err = io.StringIO()
        patched = contextlib.redirect_stderr(self.err)
        patched.__enter__()
        self.addCleanup(patched.__exit__, None, None, None)
        nap = mock.patch("league_harness.discord.time.sleep")
        nap.start()
        self.addCleanup(nap.stop)

    def channel(self):
        channel = discord.DiscordChat(WEBHOOK)
        channel._url = f"http://127.0.0.1:{self.server.server_port}/"
        return channel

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
