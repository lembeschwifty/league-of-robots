"""The League's own Discord bots (ADR-023): arriving, the owner's veto, and one
active copy at a time. Discord is a local stand-in here, for requests and for
the gateway.

Run: python -m unittest tests.test_bots
"""

import base64
import contextlib
import hashlib
import io
import json
import random
import re
import socket
import struct
import tempfile
import threading
import time
import unittest
import urllib.parse
from datetime import datetime, timezone
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from league_harness import bots, cli, discord_api
from league_harness.roster import ROSTER

SERVER, HALL, POST = "1" * 18, "2" * 18, "3" * 18
GENERAL, OWNER, STRANGER = "4" * 18, "5" * 18, "6" * 18
KEYS = ("BENDER", "CLAMPS", "EDDIE")
TOKENS = {k: f"{k}.abc.secret-{k}" for k in KEYS}
IDS = {k: str(700000000000000000 + n) for n, k in enumerate(KEYS)}
ALL = sum(bots.NEEDED)


class FakeDiscord:
    """Messages, pins and permissions, as one Discord server."""

    def __init__(self):
        self.now = time.time()
        self.lock = threading.RLock()
        self.channels = {HALL: [], POST: [], GENERAL: []}
        self.pinned = {c: [] for c in self.channels}
        self.next_id = self.snowflake()
        self.permissions = {k: ALL for k in KEYS}
        self.members = set(KEYS)
        self.flags = {k: 1 << 19 for k in KEYS}
        self.fail = lambda bot, method, path: None  # returns a status to refuse
        self.requests, self.avatars = [], []
        self.write(POST, OWNER, "Welcome to research", number=POST, username="boss")

    def snowflake(self):
        return (int(self.now * 1000) - bots.EPOCH_MS) << 22

    def stamp(self):
        return datetime.fromtimestamp(self.now, timezone.utc).isoformat()

    def write(self, channel, author, content, reply="", number="", username="x"):
        with self.lock:
            self.next_id += 1
            m = {"id": number or str(self.next_id), "channel_id": channel,
                 "content": content, "timestamp": self.stamp(),
                 "edited_timestamp": None,
                 "author": {"id": author, "username": username}}
            if reply:
                m["message_reference"] = {"message_id": reply}
            self.channels[channel].append(m)
            return m

    def by(self, key, channel):
        return [m for m in self.channels[channel] if m["author"]["id"] == IDS[key]
                and "bot-status" not in m["content"]]

    def answer(self, bot, method, path, query, body):
        with self.lock:
            self.requests.append((bot, method, path))
            status = self.fail(bot, method, path)
            if status:
                return status, {"code": 0}
            if path == "/users/@me":
                if method == "PATCH":
                    self.avatars.append(bot)
                return 200, {"id": IDS[bot], "username": bot, "avatar": None}
            if path == "/applications/@me":
                return 200, {"id": IDS[bot], "flags": self.flags[bot]}
            if path == "/users/@me/guilds":
                return 200, ([{"id": SERVER, "permissions": str(self.permissions[bot])}]
                             if bot in self.members else [])
            if path == f"/guilds/{SERVER}/channels":
                return 200, [self.place(c, 0) for c in (HALL, GENERAL)]
            if path == f"/guilds/{SERVER}/threads/active":
                return 200, {"threads": [self.place(POST, 11)]}
            found = re.fullmatch(r"/channels/(\d+)/messages/pins(?:/(\d+))?", path)
            if found and method == "PUT":
                self.pinned[found[1]].append(found[2])
                return 204, None
            if found:
                items = [{"pinned_at": self.stamp(), "message": m}
                         for m in self.channels[found[1]]
                         if m["id"] in self.pinned[found[1]]]
                return 200, {"items": items, "has_more": False}
            channel, _, one = path.removeprefix("/channels/").partition("/messages")
            messages = self.channels[channel]
            if method == "POST":
                return 200, self.write(
                    channel, IDS[bot], body["content"],
                    (body.get("message_reference") or {}).get("message_id", ""))
            if one:
                m = next((m for m in messages if m["id"] == one[1:]), None)
                if not m:
                    return 404, {"code": 10008}
                if method == "PATCH":
                    m.update(content=body["content"], edited_timestamp=self.stamp())
                return 200, m
            after = int(query.get("after", 0))
            if "after" in query:
                found = sorted((m for m in messages if int(m["id"]) > after),
                               key=lambda m: int(m["id"]))[:100]
            else:
                found = messages[-100:]
            return 200, found[::-1]

    def place(self, channel, kind):
        messages = self.channels[channel]
        return {"id": channel, "type": kind,
                "last_message_id": messages[-1]["id"] if messages else None}


class Handler(BaseHTTPRequestHandler):
    def handle_one(self):
        size = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(size)) if size else None
        parts = urllib.parse.urlsplit(self.path)
        token = self.headers["Authorization"].removeprefix("Bot ")
        bot = next((k for k, t in TOKENS.items() if t == token), None)
        fake = self.server.fake
        status, answer = (fake.answer(bot, self.command, parts.path,
                                      dict(urllib.parse.parse_qsl(parts.query)), body)
                          if bot else (401, {"code": 0}))
        data = json.dumps(answer).encode() if answer is not None else b""
        self.send_response_only(status)
        self.send_header("Date", formatdate(fake.now, usegmt=True))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_PATCH = handle_one

    def log_message(self, *args):
        pass


class WithDiscord(unittest.TestCase):
    def setUp(self):
        self.fake = FakeDiscord()
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.fake = self.fake
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        patch = mock.patch.object(discord_api, "API",
                                  f"http://127.0.0.1:{server.server_port}")
        patch.start()
        self.addCleanup(patch.stop)
        self.config = {
            "server": SERVER, "attendance": "hall", "owner_username": "boss",
            "owner_id": OWNER, "channels": {
                "hall": {"channel": HALL},
                "research": {"purpose": "Findings and sources.", "owner_post":
                             f"https://discord.com/channels/{SERVER}/{POST}/{POST}"}}}
        self.said = []

    def team(self, tokens=None):
        team = bots.Bots(self.config, tokens or TOKENS, self.said.append)
        team.identify()
        return team


class TestArriving(WithDiscord):
    def test_each_bot_introduces_itself_and_pins_it(self):
        self.team().arrive()
        for key in KEYS:
            (intro,) = self.fake.by(key, HALL)
            self.assertEqual(intro["content"],
                             next(m.intro for m in ROSTER if m.key == key))
            self.assertIn(intro["id"], self.fake.pinned[HALL])

    def test_each_bot_replies_under_the_owners_post(self):
        self.team().arrive()
        for key in KEYS:
            (reply,) = self.fake.by(key, POST)
            self.assertIn("Findings and sources.", reply["content"])

    def test_arriving_again_posts_nothing(self):
        self.team().arrive()
        before = len(self.fake.channels[HALL]), len(self.fake.channels[POST])
        self.team().arrive()
        self.assertEqual(
            before, (len(self.fake.channels[HALL]), len(self.fake.channels[POST])))

    def test_an_unpinned_introduction_is_pinned_not_repeated(self):
        intro = next(m.intro for m in ROSTER if m.key == "CLAMPS")
        said = self.fake.write(HALL, IDS["CLAMPS"], intro)
        self.team().arrive()
        self.assertEqual(self.fake.by("CLAMPS", HALL), [said])
        self.assertIn(said["id"], self.fake.pinned[HALL])

    def test_a_bot_that_cannot_check_in_acknowledges_nothing(self):
        self.fake.fail = lambda bot, method, path: (
            403 if bot == "CLAMPS" and "/pins/" in path else None)
        self.team().arrive()
        self.assertIn("Clamps is not set up", " ".join(self.said))
        self.assertEqual(self.fake.by("CLAMPS", POST), [])
        self.assertEqual(len(self.fake.by("EDDIE", POST)), 1)

    def test_an_unreadable_post_is_not_acknowledged(self):
        self.fake.channels[POST][0]["content"] = ""
        self.team().arrive()
        self.assertEqual(self.fake.by("BENDER", POST), [])
        self.assertIn("Message Content Intent", " ".join(self.said))

    def test_someone_elses_post_is_not_acknowledged(self):
        self.fake.channels[POST][0]["author"]["id"] = STRANGER
        self.team().arrive()
        self.assertEqual(self.fake.by("BENDER", POST), [])


class TestVeto(WithDiscord):
    def setUp(self):
        super().setUp()
        self.plan = self.fake.write(GENERAL, IDS["CLAMPS"], "We drop the tests.")

    def answers(self):
        return [m["content"] for m in self.fake.by("BENDER", GENERAL)]

    def test_the_owners_veto_is_recorded_and_pinned_once(self):
        self.fake.write(GENERAL, OWNER, "Veto: tests are how we catch mistakes",
                        self.plan["id"])
        self.team().catch_up()
        self.team().catch_up()  # another copy, or a restart
        (answer,) = self.answers()
        self.assertIn("Veto recorded", answer)
        self.assertIn(self.plan["id"], answer)
        self.assertNotIn("reason", answer)
        self.assertEqual(len(self.fake.pinned[GENERAL]), 1)

    def test_a_veto_without_a_reason_counts_and_asks_for_one(self):
        self.fake.write(GENERAL, OWNER, "veto", self.plan["id"])
        self.team().catch_up()
        self.assertIn("Veto recorded", self.answers()[0])
        self.assertIn(f"<@{OWNER}> What is your reason?", self.answers()[0])

    def test_only_the_owners_account_can_veto(self):
        self.fake.write(GENERAL, STRANGER, "veto, because I say so",
                        self.plan["id"], username="boss")
        self.team().catch_up()
        self.assertEqual(self.answers(), [])

    def test_a_veto_of_nothing_asks_what_it_is_about(self):
        self.fake.write(GENERAL, OWNER, "veto this please")
        self.team().catch_up()
        self.assertIn("Nothing is vetoed yet", self.answers()[0])

    def test_the_owner_can_lift_a_veto(self):
        self.fake.write(GENERAL, OWNER, "lift veto", self.plan["id"])
        self.team().catch_up()
        self.assertIn("lifted", self.answers()[0])

    def test_ordinary_talk_gets_no_answer(self):
        self.fake.write(GENERAL, OWNER, "Nice work, no veto from me", self.plan["id"])
        self.team().catch_up()
        self.assertEqual(self.answers(), [])

    def test_the_mentioned_bot_answers(self):
        self.fake.write(GENERAL, OWNER, f"<@{IDS['EDDIE']}> are you there?")
        self.team().catch_up()
        self.assertEqual(self.answers(), [])
        self.assertIn("I'm here", self.fake.by("EDDIE", GENERAL)[0]["content"])


class TestOneCopyAtATime(WithDiscord):
    def setUp(self):
        super().setUp()
        # The leases' clocks and Discord's clock move together, by hand.
        clock = mock.Mock(monotonic=lambda: self.fake.now, time=lambda: self.fake.now)
        patch = mock.patch.object(bots, "time", clock)
        patch.start()
        self.addCleanup(patch.stop)

    def lease(self, copy):
        lease = bots.Lease(discord_api.Api(TOKENS["BENDER"], lambda: False), HALL,
                           IDS["BENDER"], copy)
        return lease

    def test_the_hosted_copy_takes_over_and_hands_back(self):
        local, hosted = self.lease("local"), self.lease("hosted")
        local.beat()
        hosted.beat()
        self.assertEqual((local.active(), hosted.active()), (True, False))
        self.fake.now += 100  # the computer sleeps
        hosted.beat()
        self.assertEqual((local.active(), hosted.active()), (False, False))
        self.fake.now += 100
        hosted.beat()
        self.assertEqual((local.active(), hosted.active()), (False, True))
        local.beat()  # it wakes up, and has to wait for the other to let go
        self.assertEqual((local.active(), hosted.active()), (False, True))
        hosted.beat()
        self.assertFalse(hosted.active())
        local.beat()
        self.assertEqual((local.active(), hosted.active()), (True, False))

    def test_a_clean_stop_hands_over_at_once(self):
        local, hosted = self.lease("local"), self.lease("hosted")
        local.beat()
        local.stop()
        hosted.beat()
        self.assertTrue(hosted.active())

    def test_never_two_active_copies_in_any_order(self):
        for seed in range(25):
            rng = random.Random(seed)
            self.fake.channels[HALL].clear()
            self.fake.pinned[HALL].clear()
            pair = [self.lease("local"), self.lease("hosted")]
            for _ in range(40):
                self.fake.now += rng.choice((1, 20, 60, 95, 200))
                try:
                    rng.choice(pair).beat()
                except bots.ApiError:
                    pass
                down = rng.random() < 0.2  # Discord is unreachable for a while
                self.fake.fail = lambda *a, down=down: 403 if down else None
                self.assertLess(sum(c.active() for c in pair), 2, f"seed {seed}")
            self.fake.fail = lambda *a: None

    def test_interleaved_requests_never_give_both_the_turn(self):
        """Stops each copy after every single request, in random order."""
        for seed in range(30):
            rng = random.Random(seed)
            self.fake.channels[HALL].clear()
            self.fake.pinned[HALL].clear()
            pair = [self.lease("local"), self.lease("hosted")]
            turn = [threading.Semaphore(0), threading.Semaphore(0)]
            back = threading.Semaphore(0)

            def play(n, lease):
                real = lease._api.call

                def step(*a, **k):
                    back.release()
                    turn[n].acquire()
                    return real(*a, **k)
                lease._api.call = step
                turn[n].acquire()
                for _ in range(4):
                    lease.beat()
                done[n] = True
                back.release()

            done = [False, False]
            threads = [threading.Thread(target=play, args=(n, c), daemon=True)
                       for n, c in enumerate(pair)]
            for t in threads:
                t.start()
            while not all(done):
                n = rng.choice([i for i in (0, 1) if not done[i]])
                self.fake.now += 0.5
                turn[n].release()
                back.acquire()
                self.assertLess(sum(c.active() for c in pair), 2, f"seed {seed}")
            for t in threads:
                t.join(5)

    def test_the_same_copy_does_not_start_twice(self):
        for copy in ("local", "hosted"):  # a host overlaps versions when updating
            with self.subTest(copy):
                old, new = self.lease(copy), self.lease(copy)
                old.beat()
                new.beat()
                self.assertEqual((old.active(), new.active()), (True, False))
                old.stop()
                new.beat()
                self.assertTrue(new.active())
                new.stop()

    def test_an_old_version_that_hangs_gives_way_to_the_new_one(self):
        old, new = self.lease("hosted"), self.lease("hosted")
        old.beat()
        self.fake.now += 100
        new.beat()
        old.beat()
        self.assertEqual((old.active(), new.active()), (False, True))

    def test_a_copy_without_the_turn_posts_nothing(self):
        team = self.team()
        team.guard = lambda: False
        with self.assertRaises(bots.NotActive):
            team.arrive()
        self.assertEqual(self.fake.channels[HALL], [])


class TestSetup(WithDiscord):
    def files(self, **config):
        folder = Path(tempfile.mkdtemp())
        channels, tokens = folder / "channels.json", folder / "bot-tokens.txt"
        channels.write_text(json.dumps({**self.config, **config}))
        # Notepad adds a byte order mark.
        tokens.write_text("# my bots\n" + "".join(
            f"LEAGUE_DISCORD_BOT_{k}={t}\n" for k, t in TOKENS.items()),
            encoding="utf-8-sig")
        return channels, tokens

    def check(self, channels, tokens, answer="yes"):
        out, err = io.StringIO(), io.StringIO()
        with (contextlib.redirect_stdout(out), contextlib.redirect_stderr(err),
              mock.patch("builtins.input", return_value=answer)):
            code = cli.main(["bots", "--check", "--channels", str(channels),
                             "--tokens", str(tokens)])
        self.assertNotIn("secret", out.getvalue() + err.getvalue())
        return code, out.getvalue() + err.getvalue()

    def test_a_ready_setup_saves_the_owner_after_a_yes(self):
        channels, tokens = self.files(owner_id="")
        self.assertEqual(self.check(channels, tokens, "no")[0], 1)
        self.assertEqual(json.loads(channels.read_text())["owner_id"], "")
        code, text = self.check(channels, tokens)
        self.assertEqual(code, 0, text)
        self.assertEqual(json.loads(channels.read_text())["owner_id"], OWNER)
        self.assertFalse(any(m != "GET" for _, m, _ in self.fake.requests))

    def test_it_names_everything_that_is_missing(self):
        self.fake.members.remove("CLAMPS")
        self.fake.flags["BENDER"] = 0
        self.fake.permissions["EDDIE"] = ALL & ~(1 << 51) | bots.MANAGE_CHANNELS
        code, text = self.check(*self.files())
        self.assertEqual(code, 1)
        self.assertIn(f"client_id={IDS['CLAMPS']}&scope=bot&permissions=0", text)
        self.assertIn("Message Content Intent", text)
        self.assertIn("Malfunctioning Eddie needs your League of Robots role with: "
                      "Pin Messages", text)
        self.assertIn("Malfunctioning Eddie may manage channels", text)

    def test_administrator_is_refused(self):
        self.fake.permissions["CLAMPS"] = bots.ADMINISTRATOR
        self.assertIn("Clamps is an administrator", self.check(*self.files())[1])

    def test_a_wrong_token_is_named_not_shown(self):
        channels, tokens = self.files()
        tokens.write_text("LEAGUE_DISCORD_BOT_BENDER=wrong.secret.token")
        code, text = self.check(channels, tokens)
        self.assertEqual(code, 2)
        self.assertIn("does not accept LEAGUE_DISCORD_BOT_BENDER", text)

    def test_two_robots_cannot_share_a_bot(self):
        with self.assertRaisesRegex(bots.BotsError, "another robot"):
            self.team({**TOKENS, "FRY": TOKENS["CLAMPS"]})

    def test_the_program_waits_for_the_setup_and_names_the_owner(self):
        self.config["owner_id"] = ""
        self.fake.members.remove("CLAMPS")
        program = bots.Program(self.config, TOKENS, say=self.said.append)
        with mock.patch.object(bots, "RECHECK_SECONDS", 0.05):
            thread = threading.Thread(target=program.run, daemon=True)
            thread.start()
            self.assertTrue(wait_for(lambda: self.said))
            self.assertIn("Clamps is not in your server yet", self.said[0])
            self.fake.members.add("CLAMPS")
            self.assertTrue(wait_for(lambda: len(self.said) > 1))
            self.assertIn(f"boss has the number {OWNER}", self.said[1])
            time.sleep(0.2)
            program.halt.set()
            thread.join(5)
        self.assertEqual(len(self.said), 2)  # each thing once
        self.assertFalse(any(m != "GET" for _, m, _ in self.fake.requests))

    def test_a_host_can_give_everything_as_variables(self):
        config = json.dumps({**self.config, "owner_id": ""})
        with mock.patch.dict("os.environ", {"LEAGUE_DISCORD_CHANNELS": config,
                                            "LEAGUE_DISCORD_OWNER_ID": OWNER}):
            self.assertEqual(bots.load_channels(None)["owner_id"], OWNER)
        with self.assertRaisesRegex(bots.BotsError, "LEAGUE_DISCORD_CHANNELS"):
            bots.load_channels(None)

    def test_every_robot_is_on_the_roster_once(self):
        self.assertEqual(len({m.key for m in ROSTER}), 24)
        for m in ROSTER:
            self.assertTrue(not m.picture or (bots.PICTURES / f"{m.picture}.png").exists())


class FakeGateway(threading.Thread):
    """Accepts bots one after another and remembers what they send."""

    sending = threading.Lock()

    def __init__(self, close_with=0):
        super().__init__(daemon=True)
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.got, self.close_with, self.lines = [], close_with, []

    def run(self):
        while True:
            try:
                line, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self.serve, args=(line,), daemon=True).start()

    def serve(self, line):
        stream = line.makefile("rb")
        head = b""
        while not head.endswith(b"\r\n\r\n"):
            head += stream.readline()
        key = re.search(rb"Sec-WebSocket-Key: (\S+)", head)[1]
        accept = base64.b64encode(hashlib.sha1(
            key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
        line.sendall(b"HTTP/1.1 101 Switching Protocols\r\nSec-WebSocket-Accept: "
                     + accept + b"\r\n\r\n")
        self.send(line, {"op": 10, "d": {"heartbeat_interval": 200}})
        self.lines.append(line)
        while True:
            try:
                first = stream.read(2)
            except OSError:
                return
            if len(first) < 2:
                return
            size = first[1] & 127
            if size == 126:
                size = struct.unpack("!H", stream.read(2))[0]
            mask, data = stream.read(4), stream.read(size)
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if first[0] & 15 != 1:
                continue
            event = json.loads(data)
            self.got.append(event)
            if event["op"] == 2 and self.close_with:
                line.sendall(b"\x88\x02" + struct.pack("!H", self.close_with))
            elif event["op"] == 2:
                self.send(line, {"op": 0, "s": 1, "t": "READY", "d": {}})
            elif event["op"] == 1:
                self.send(line, {"op": 11})

    @staticmethod
    def send(line, event):
        data = json.dumps(event).encode()
        size = (bytes([len(data)]) if len(data) < 126
                else b"\x7e" + struct.pack("!H", len(data)))
        frame = b"\x81" + size + data
        with FakeGateway.sending:
            line.sendall(frame[:5])  # arrives in pieces, as on a real line
            time.sleep(0.01)
            line.sendall(frame[5:])


def wait_for(check, seconds=10):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if check():
            return True
        time.sleep(0.02)
    return False


class TestOnline(WithDiscord):
    def gateway(self, **kw):
        fake = FakeGateway(**kw)
        fake.start()
        self.addCleanup(fake.server.close)
        for patch in (mock.patch.object(discord_api, "GATEWAY",
                                        f"ws://127.0.0.1:{fake.port}/?v=10"),
                      mock.patch.object(discord_api.Gateway, "PAUSE", 0.05)):
            patch.start()
            self.addCleanup(patch.stop)
        return fake

    def test_a_bot_shows_as_idle_and_keeps_the_line_alive(self):
        fake = self.gateway()
        heard = []
        g = discord_api.Gateway("x", TOKENS["CLAMPS"], on_message=heard.append)
        g.start()
        self.addCleanup(g.stop)
        self.assertTrue(g.ready.wait(5))
        self.assertEqual(fake.got[0]["d"]["presence"]["status"], "idle")
        self.assertTrue(wait_for(lambda: sum(e["op"] == 1 for e in fake.got) >= 3))
        fake.send(fake.lines[0], {"op": 0, "s": 2, "t": "MESSAGE_CREATE",
                                  "d": {"content": "ä" * 200}})
        self.assertTrue(wait_for(lambda: heard))
        self.assertEqual(heard[0]["content"], "ä" * 200)

    def test_a_dropped_line_is_connected_again(self):
        fake = self.gateway()
        g = discord_api.Gateway("x", TOKENS["CLAMPS"])
        g.start()
        self.addCleanup(g.stop)
        self.assertTrue(g.ready.wait(5))
        fake.lines[0].shutdown(socket.SHUT_RDWR)
        self.assertTrue(wait_for(lambda: sum(e["op"] == 2 for e in fake.got) == 2))

    def test_a_refused_bot_stops_trying_and_says_why(self):
        fake = self.gateway(close_with=4014)
        g = discord_api.Gateway("x", TOKENS["BENDER"])
        g.start()
        g.join(5)
        self.assertIn("Message Content Intent", g.problem)
        self.assertEqual(sum(e["op"] == 2 for e in fake.got), 1)

    def test_the_whole_program(self):
        fake = self.gateway()
        program = bots.Program(self.config, TOKENS, say=self.said.append)
        thread = threading.Thread(target=program.run, daemon=True)
        thread.start()
        self.assertTrue(wait_for(lambda: len(self.fake.by("EDDIE", POST)) == 1), self.said)
        self.assertTrue(wait_for(lambda: len(fake.lines) == 3))
        self.fake.now = time.time()
        plan = self.fake.write(GENERAL, IDS["CLAMPS"], "We drop the tests.")
        veto = self.fake.write(GENERAL, OWNER, "veto, we need those tests", plan["id"])
        for line in fake.lines:
            fake.send(line, {"op": 0, "s": 2, "t": "MESSAGE_CREATE", "d": veto})
        self.assertTrue(wait_for(lambda: self.fake.by("BENDER", GENERAL)), self.said)
        program.halt.set()
        thread.join(20)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(self.fake.by("BENDER", GENERAL)), 1)
        (status,) = [m for m in self.fake.channels[HALL]
                     if "bot-status" in m["content"]]
        self.assertIn(":stopped:", status["content"])


if __name__ == "__main__":
    unittest.main()
