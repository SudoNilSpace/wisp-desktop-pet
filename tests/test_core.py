import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from wisp import config as config_module
from wisp import imaging, providers
from wisp.config import Config
from wisp.controller import Controller, Follower


class FakeApi(BaseHTTPRequestHandler):
    requests = []

    def log_message(self, *_):
        pass

    def do_GET(self):
        ok = self.headers["Authorization"] == "Bearer good"
        self.answer(200 if ok else 401, json.dumps(
            {"data": [{"id": "gpt-a"}, {"id": "gpt-a-audio"}, {"id": "embed"}]}))

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.requests.append(body)
        words = ["Hel", "lo"]
        if self.path == "/responses":
            events = [{"type": "response.output_text.delta", "delta": w} for w in words]
            events.append({"type": "response.completed"})
        else:
            events = [{"choices": [{"delta": {"reasoning_content": "hmm", "content": None}}]}]
            events += [{"choices": [{"delta": {"content": w}}]} for w in words]
            events.append({"choices": [{"delta": {}, "finish_reason": "stop"}]})
        if body["model"] == "broken":
            events = events[:1]
        if body["model"] == "missing":
            return self.answer(404, json.dumps({"error": {"message": "no such model"}}))
        self.answer(200, "".join(f"data: {json.dumps(e)}\n\n" for e in events))

    def answer(self, code, body):
        self.send_response(code)
        self.end_headers()
        self.wfile.write(body.encode())


class Keys(dict):
    set = dict.__setitem__


class View:
    """Runs posted work on the test's thread and records bubbles."""

    def __init__(self):
        self.bubbles, self.posted = [], []

    def post(self, function):
        self.posted.append(function)

    def add_bubble(self, text, kind):
        self.bubbles.append([text, kind])
        return self.bubbles[-1]

    def set_bubble(self, handle, text, kind):
        handle[:] = [text, kind]

    def clear_bubbles(self):
        self.bubbles.clear()

    def refresh(self):
        pass

    hop = show_chat = refresh

    def chat_visible(self):
        return True

    def wait(self, done):
        end = time.time() + 5
        while not done():
            if time.time() > end:
                raise AssertionError("timed out")
            while self.posted:
                self.posted.pop(0)()
            time.sleep(0.005)


class Base(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name, value in (("CONFIG_DIR", self.folder),
                            ("CONFIG_FILE", self.folder / "config.json")):
            self.enterContext(mock.patch.object(config_module, name, value))


class ApiTest(Base):
    def setUp(self):
        super().setUp()
        server = HTTPServer(("127.0.0.1", 0), FakeApi)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        FakeApi.requests.clear()
        for kind in (providers.OpenAI, providers.DeepSeek):
            self.enterContext(mock.patch.object(
                kind, "base", f"http://127.0.0.1:{server.server_port}"))
        self.config = Config()

    def test_streams_and_remembers(self):
        for kind, field in ((providers.OpenAI, "input"), (providers.DeepSeek, "messages")):
            ai, seen = kind(self.config, Keys({kind.id: "good"})), []
            self.assertEqual(ai.ask("one", seen.append), "Hello")
            self.assertEqual(seen, ["Hel", "Hello"])
            ai.ask("two", seen.append)
            sent = [m["content"] for m in FakeApi.requests[-1][field] if m["role"] != "system"]
            self.assertEqual(sent, ["one", "Hello", "two"])

    def test_errors_are_readable_and_forgotten(self):
        for kind in (providers.OpenAI, providers.DeepSeek):
            ai = kind(self.config, Keys({kind.id: "good"}))
            for model, message in (("missing", "no such model"), ("broken", "before finishing")):
                self.config["models"][kind.id] = model
                with self.assertRaisesRegex(providers.ProviderError, message):
                    ai.ask("hi", lambda _: None)
            self.assertEqual(ai.history, [])

    def test_key_is_checked_before_saving(self):
        self.config["provider"] = "openai"
        view, keys = View(), Keys()
        control = Controller(view, self.config, keys, mock.Mock(recording=False))
        results = []
        control.save_key("bad", lambda *r: results.append(r))
        view.wait(lambda: results)
        self.assertIn("didn't accept", results[0][1])
        self.assertEqual(keys, {})
        control.save_key("good", lambda *r: results.append(r))
        view.wait(lambda: len(results) == 2)
        self.assertEqual(results[1][0], (True, "Key works, saved.", ["gpt-a"]))
        self.assertEqual(keys, {"openai": "good"})
        control.send("hi")
        view.wait(lambda: not control.busy)
        self.assertEqual(view.bubbles, [["hi", "user"], ["Hello", "pet"]])


class CodexTest(Base):
    def ask(self, events, noise="", ai=None):
        ai = ai or providers.ChatGPT(Config(), None)
        calls = []

        def run(cmd, prompt):
            calls.append((cmd, prompt))
            ai.noise = noise
            return iter(events)
        ai.run = run
        return ai, calls, lambda: ai.ask("hello", lambda _: None)

    def test_conversation(self):
        ai, calls, ask = self.ask([
            {"type": "thread.started", "thread_id": "t1"},
            {"type": "item.completed", "item": {"type": "reasoning", "text": "x"}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "Hi"}},
            {"type": "turn.completed"}])
        self.assertEqual(ask(), "Hi")
        self.assertIn("powered by ChatGPT", calls[0][1])
        ask()
        self.assertEqual(calls[1][0][-3:], ["resume", "t1", "-"])
        self.assertEqual(calls[1][1], "hello")

    def test_failure(self):
        _, _, ask = self.ask([{"type": "turn.failed", "error": {"message": "limit"}}])
        with self.assertRaisesRegex(providers.ProviderError, "limit"):
            ask()
        _, _, ask = self.ask([], noise="Not logged in")
        with self.assertRaisesRegex(providers.ProviderError, "Not logged in"):
            ask()


class ConfigTest(Base):
    def write(self, text):
        (self.folder / "config.json").write_text(text)

    def test_old_file_is_upgraded(self):
        self.write(json.dumps({"name": "Bob", "model": "opus"}))
        config = Config()
        config.save()
        config = Config()
        self.assertEqual((config["name"], config["models"]["claude"]), ("Bob", "opus"))
        self.assertNotIn("model", config)

    def test_broken_file_is_kept(self):
        self.write('{"name": "Bob" "x": 1}')
        config = Config()
        self.assertIn("couldn't read", config.problem)
        config.save()
        self.assertIn("Bob", (self.folder / "config.broken.json").read_text())


class StopTest(Base):
    def test_late_reply_is_ignored(self):
        view = View()
        control = Controller(view, Config(), Keys(), mock.Mock(recording=False))
        release = threading.Event()

        def ask(_prompt, _on_text):
            release.wait(5)
            return "late"
        control.provider.ask = ask
        control.provider.session = "s1"
        control.send("hi")
        control.stop()
        release.set()
        view.wait(lambda: view.posted)
        view.wait(lambda: not view.posted)
        self.assertEqual(view.bubbles[-1], ["(stopped)", "pet"])
        self.assertEqual(control.provider.session, "s1")


class PictureTest(unittest.TestCase):
    def test_background_goes_but_inside_stays(self):
        white, red = b"\xff\xff\xff\xff", b"\xff\x00\x00\xff"
        # A red ring with a white middle on a white background.
        art = ["......", ".####.", ".#..#.", ".####.", "......"]
        pixels = b"".join(red if c == "#" else white for line in art for c in line)
        width, height, out = imaging.prepare(6, 5, pixels, True)
        self.assertEqual((width, height), (4, 3))
        self.assertEqual(out[5 * 4:6 * 4], white)
        self.assertEqual(out[:4], red)

    def test_blank_picture(self):
        with self.assertRaises(ValueError):
            imaging.prepare(2, 2, b"\xff" * 16, True)


class FollowerTest(unittest.TestCase):
    def test_click_and_drag(self):
        follower = Follower(0)
        follower.begin((10, 10), (100, 100))
        follower.step((12, 11), lambda x, y: (x, y))
        self.assertFalse(follower.moved)
        spot, going = follower.step((60, 10), lambda x, y: (x, y))
        self.assertEqual((spot, going, follower.moved), ((150, 100), True, True))


if __name__ == "__main__":
    unittest.main()
