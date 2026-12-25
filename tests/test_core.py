import hashlib
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from wisp import config as config_module
from wisp import controller as controller_module
from wisp import imaging, providers, theme, updates
from wisp.config import Config
from wisp.controller import Controller, Follower


class FakeApi(BaseHTTPRequestHandler):
    requests = []

    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path.startswith("/v1/"):  # a local server wants no key
            return self.answer(200, json.dumps(
                {"data": [{"id": "nomic-embed"}, {"id": "thinker"}]}))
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
            if body["model"] == "thinker":
                words = ["<thi", "nk>secret", "</think>\n\nHel", "lo"]
            events += [{"choices": [{"delta": {"content": w}}]} for w in words]
            events.append({"choices": [{"delta": {}, "finish_reason": "stop"}]})
        if body["model"] == "broken":
            events = events[:1]
        if body["model"] == "strict" and "reasoning_effort" in body:
            return self.answer(400, json.dumps({"error": "unknown option"}))
        if body["model"] == "busy":
            return self.answer(429, json.dumps({"error": {"message": "slow down"}}))
        if body["model"] == "missing":
            return self.answer(404, json.dumps({"error": {"message": "no such model"}}))
        self.answer(200, "".join(f"data: {json.dumps(e)}\n\n" for e in events))

    def answer(self, code, body):
        self.send_response(code)
        self.end_headers()
        self.wfile.write(body.encode())


class Keys(dict):
    set = dict.__setitem__

    def clear(self, provider):
        self.pop(provider, None)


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

    hop = show_chat = show_pet = show_theme = show_update = refresh

    def announce(self, text):
        self.add_bubble(text, "pet")

    def load_pixels(self, _path):
        return 2, 1, b"\x00\x00\x00\xff" * 2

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
        self.enterContext(mock.patch.object(controller_module, "CONFIG_DIR", self.folder))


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
            for model, message in (("missing", "no such model"), ("busy", "Try again.*slow down"), ("broken", "before finishing")):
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


    def test_local_model(self):
        self.config["provider"] = "local"
        view = View()
        control = Controller(view, self.config, Keys(), mock.Mock(recording=False))
        port = providers.DeepSeek.base.rsplit(":")[-1]
        results = []
        for address in (f"localhost:{port}/", ""):  # typed, then found by itself
            with mock.patch.object(providers.Local, "known", (("Nothing", 9), ("Ollama", port))):
                control.connect_server(address, "", lambda *r: results.append(r))
                view.wait(lambda: results)
            (ready, _, models), error = results.pop()
            self.assertEqual((ready, models, error), (True, ["thinker"], None))
        self.assertEqual(self.config["local_address"], f"http://127.0.0.1:{port}/v1")
        control.new_chat()
        control.send("hi")
        view.wait(lambda: not control.busy)
        self.assertEqual(view.bubbles[-1], ["Hello", "pet"])
        self.assertEqual(control.provider.history[-1]["content"], "Hello")
        self.assertEqual(FakeApi.requests[-1]["reasoning_effort"], "none")
        control.choose_model("strict")  # refuses options it doesn't know
        control.send("hi")
        view.wait(lambda: not control.busy)
        self.assertEqual(view.bubbles[-1], ["Hello", "pet"])
        control.connect_server("localhost:9", "", lambda *r: results.append(r))
        view.wait(lambda: results)
        self.assertIn("Is it running?", results[0][1])


    def test_other_service(self):
        self.config["provider"] = "service"
        view, keys, results = View(), Keys(), []
        control = Controller(view, self.config, keys, mock.Mock(recording=False))

        def connect(address, key):
            results.clear()
            control.connect_server(address, key, lambda *r: results.append(r))
            view.wait(lambda: results)
            return results[0]
        address = providers.DeepSeek.base + "/v1"
        host = address.split("/")[2]
        (ready, _, models), _ = connect(address, "")  # reachable, but still wants a key
        self.assertEqual((ready, models, keys), (True, ["thinker"], {}))
        connect(address, "secret")
        self.assertEqual(keys, {"service:" + host: "secret"})
        control.send("hi")
        view.wait(lambda: not control.busy)
        self.assertIn("a model in Settings", view.bubbles[-1][0])  # never guess: it may cost
        control.choose_model("thinker")
        control.send("hi")
        view.wait(lambda: not control.busy)
        self.assertEqual(view.bubbles[-1], ["Hello", "pet"])
        other = address.replace("127.0.0.1", "localhost")
        self.assertIn("Paste your key", connect(other, "")[0][1])  # not given the first one's
        connect(address, "")
        self.assertEqual(keys, {"service:" + host: "secret"})
        self.assertEqual(providers.Service.full_address("api.x.ai/v1/"), "https://api.x.ai/v1")

    def test_known_services(self):
        self.config["provider"] = "service"
        control = Controller(View(), self.config, Keys(), mock.Mock(recording=False))
        self.assertEqual(control.service_chosen(), 0)
        self.config["service_address"] = "https://api.orcarouter.ai/v1"
        self.assertEqual(control.service_choices()[control.service_chosen()][1], "OrcaRouter")
        self.config["service_address"] = "https://example.com/v1"
        self.assertEqual(control.service_choices()[control.service_chosen()][0], None)
        with mock.patch.object(providers.Local, "list_models",
                               lambda *_: ["a-paid", "b:free", "c", "d-free"]):
            self.assertEqual(control.provider.list_models(), ["b:free", "d-free", "a-paid", "c"])


class ThemeTest(Base):
    def test_always_readable(self):
        awkward = [{"background": a, "surface": b, "accent": c, "text": d}
                   for a in ("#ffffff", "#000000", "#808080") for b in ("#ffffff", "#202020")
                   for c in ("#ffffff", "#000000", "#777777") for d in ("#ffffff", "#000000")]
        self.assertEqual(theme.shades(theme.PALETTES["ember"][1])["text"], "#ececec")
        for name, palette in theme.PALETTES.values():
            shades = theme.shades(palette)
            self.assertEqual(shades["text"], palette["text"], name)
            self.assertGreaterEqual(theme.contrast(shades["text"], shades["surface"]), 7, name)
            awkward.append(palette)
        for palette in awkward:
            shades = theme.shades(palette)
            for text, behind, least in (("text", "background", 3), ("title", "background", 4),
                                        ("on_accent", "accent", 4), ("muted", "background", 3)):
                self.assertGreaterEqual(
                    theme.contrast(shades[text], shades[behind]), least, (palette, text))

    def test_from_picture(self):
        def main(*pixels):
            palette = theme.from_picture(b"".join(bytes(p) for p in pixels))
            shades = theme.shades(palette)
            self.assertGreaterEqual(theme.contrast(shades["text"], shades["surface"]), 7)
            self.assertGreaterEqual(theme.contrast(palette["accent"], palette["background"]), 4.4)
            return theme.rgb(palette["accent"])
        clear, outline = (0, 255, 0, 0), (10, 10, 10, 255)
        red, green, blue = main(*[clear] * 50, *[outline] * 30, *[(60, 90, 230, 255)] * 20)
        self.assertGreater(blue, max(red, green) + 40)
        red, green, blue = main(*[(230, 60, 60, 255)] * 20, *[(60, 90, 230, 255)] * 5)
        self.assertGreater(red, max(green, blue) + 40)
        self.assertEqual(len(set(main(*[(90, 90, 90, 255)] * 9))), 1)  # grey stays grey
        self.assertEqual(theme.from_picture(bytes(clear)), theme.PALETTES["ember"][1])

    def test_matching_a_picture(self):
        view = View()
        view.load_pixels = lambda path: (2, 1, bytes((60, 90, 230, 255)) * 2)
        control = Controller(view, Config(), Keys(), mock.Mock(recording=False))
        control.choose_theme("pet")
        control.add_picture("blue pet.png", False)
        blue = control.palette()
        self.assertNotEqual(blue, theme.PALETTES["ember"][1])
        control.choose_pet("moss")
        self.assertEqual(control.palette(), theme.PALETTES["moss"][1])
        control.config["pets"]["gone"] = {"name": "Gone", "image": "/nowhere.png"}
        control.choose_pet("gone")
        self.assertEqual(control.palette(), theme.PALETTES["ember"][1])

    def test_choosing(self):
        control = Controller(View(), Config(), Keys(), mock.Mock(recording=False))
        control.choose_theme("pet")
        control.choose_pet("moss")
        self.assertEqual(control.palette(), theme.PALETTES["moss"][1])
        control.set_color("accent", "#123456")
        self.assertEqual(control.config["theme"], "custom")
        control.choose_theme("luma")
        control.choose_theme("custom")
        saved = Controller(View(), Config(), Keys(), mock.Mock(recording=False)).palette()
        self.assertEqual(saved, {**theme.PALETTES["moss"][1], "accent": "#123456"})
        control.config["colors"]["text"] = "nonsense"  # edited by hand
        self.assertEqual(control.palette()["text"], "#ececec")


class UpdateTest(Base):
    def release(self, version, body=b"new", digest=None, url=updates.DOWNLOADS + "x"):
        digest = digest or "sha256:" + hashlib.sha256(body).hexdigest()
        return {"tag_name": version, "assets": [{
            "name": "Wisp.exe", "size": len(body), "digest": digest,
            "browser_download_url": url}]}

    def patch(self, release, body=b"new"):
        def fetch(url, timeout=0):
            return io.BytesIO(json.dumps(release).encode() if url == updates.LATEST else body)
        self.enterContext(mock.patch.object(updates, "fetch", fetch))

    def test_versions(self):
        for tag, newer in (("v99.0.0", True), ("v1.0.9", False),
                           ("v" + updates.__version__, False)):
            self.patch(self.release(tag))
            self.assertEqual(updates.check() is not None, newer, tag)
        self.assertGreater(updates.numbers("1.10.0"), updates.numbers("1.9.0"))

    def test_portable_swap(self):
        exe = self.folder / "Wisp.exe"
        exe.write_bytes(b"old")
        self.enterContext(mock.patch.object(updates, "how", lambda: "portable"))
        self.enterContext(mock.patch.object(sys, "executable", str(exe)))
        for bad in ({"digest": "sha256:00"}, {"digest": "none"}, {"url": "https://evil.example/x"}):
            self.patch(self.release("v99.0.0", **bad))
            with self.assertRaises(updates.UpdateError):
                updates.install(updates.check())
            self.assertEqual([p.name for p in self.folder.iterdir()], ["Wisp.exe"])
        self.patch(self.release("v99.0.0"))
        seen = []
        updates.install(updates.check(), seen.append)
        self.assertEqual((exe.read_bytes(), seen[-1]), (b"new", 100))
        updates.tidy()
        self.assertEqual([p.name for p in self.folder.iterdir()], ["Wisp.exe"])

    def test_automatic_only_while_away(self):
        view = View()
        view.shutdown_pet = mock.Mock()
        control = Controller(view, Config(), Keys(), mock.Mock(recording=False))
        self.patch(self.release("v99.0.0"))
        control.check_updates(quiet=True)
        view.wait(lambda: control.update)
        self.assertEqual(len(view.bubbles), 1)  # told about it once
        restart = mock.Mock()
        with mock.patch.object(updates, "install", lambda *_: restart):
            control.last_active = -10 ** 6
            view.chat_visible = lambda: False
            control.update_if_away()  # not switched on
            self.assertFalse(control.updating)
            control.set_auto_update(True)
            control.busy = True
            control.update_if_away()
            self.assertFalse(control.updating)
            control.busy = False
            control.update_if_away()
            view.wait(lambda: control.after_close)
        view.shutdown_pet.assert_called_once()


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
        ai.config.change_pet(personality="Grumpy.")
        ask()
        self.assertIn("Grumpy.", calls[2][1])

    def test_model_choices(self):
        ai = providers.ChatGPT(Config(), None)
        catalog = {"models": [
            {"slug": "small", "visibility": "list", "priority": 2},
            {"slug": "secret", "visibility": "hide", "priority": 0},
            {"slug": "big", "visibility": "list", "priority": 1}]}
        proc = mock.Mock()
        proc.communicate.return_value = ("WARNING: x\n" + json.dumps(catalog) + "\n", None)
        with mock.patch.object(ai, "find", lambda: "codex"), \
                mock.patch.object(providers, "popen", lambda *_, **__: proc):
            self.assertEqual(ai.list_models(), ["big", "small"])
        control = Controller(View(), Config(), Keys(), mock.Mock(recording=False))
        control.choose_provider("chatgpt")
        names = [model for model, _ in control.model_choices(["big", "small"])]
        self.assertEqual(names, ["", "big", "small", None])
        control.choose_model("mine")
        self.assertIn("mine", [m for m, _ in control.model_choices(["big"])])
        self.assertIn("mine", control.state()[1])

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
        self.assertEqual((config.name, config["models"]["claude"]), ("Bob", "opus"))
        self.assertNotIn("model", config)
        self.assertEqual(config["pet"], "wisp")

    def test_old_picture_becomes_a_pet(self):
        self.write(json.dumps({
            "name": "Bob", "image": "~/bob.png",
            "personality": config_module.OLD_PERSONALITY + "powered by Claude. Be warm."}))
        config = Config()
        for _ in range(2):  # the same after saving and loading again
            self.assertEqual(config["pet"], "bob")
            self.assertEqual(config.pet()["image"], "~/bob.png")
            self.assertNotIn("powered by", config.pet()["personality"])
            config.save()
            config = Config()
        self.assertEqual(len(config["pets"]), 1)

    def test_broken_file_is_kept(self):
        self.write('{"name": "Bob" "x": 1}')
        config = Config()
        self.assertIn("couldn't read", config.problem)
        config.save()
        self.assertIn("Bob", (self.folder / "config.broken.json").read_text())


class PetTest(Base):
    def test_make_switch_and_delete(self):
        control = Controller(View(), Config(), Keys(), mock.Mock(recording=False))
        control.add_picture("/x/my-cat.png", False)
        control.add_picture("/x/my_cat.png", False)
        config = Config()
        self.assertEqual(config["pet"], "my-cat-2")
        self.assertEqual(config.name, "My cat")
        picture = Path(config.pet()["image"])
        self.assertTrue(picture.exists())
        control.set_personality("Grumpy.")
        control.choose_pet("moss")
        self.assertNotIn("Grumpy", control.config.instructions("Claude"))
        control.remove_pet()  # built-in pets can't be deleted
        self.assertEqual(control.config["pet"], "moss")
        control.choose_pet("my-cat-2")
        self.assertIn("Grumpy.", control.config.instructions("Claude"))
        control.remove_pet()
        self.assertFalse(picture.exists())
        self.assertEqual(control.config["pet"], "wisp")
        self.assertIn("my-cat", control.config.pet_ids())

    def test_deleting_keeps_the_users_own_file(self):
        original = self.folder / "mine.png"
        original.write_bytes(b"x")
        config = Config()
        config.remove_pet(config.add_pet("Mine", str(original)))
        self.assertTrue(original.exists())


class FindTest(Base):
    def install(self, folder):
        """Something like what npm or an installer leaves behind."""
        folder.mkdir(parents=True)
        if sys.platform == "win32":
            (folder / "codex").write_text("#!/bin/sh\n")  # npm adds this one too
            path = folder / "codex.cmd"
            path.write_text("@echo Not logged in\n@exit /b 1\n")
        else:
            path = folder / "codex"
            path.write_text("#!/bin/sh\necho Not logged in\nexit 1\n")
            path.chmod(0o755)
        return path

    def test_chosen_command(self):
        ai = providers.ChatGPT(Config(), None)
        path = self.install(self.folder / "somewhere odd")
        ai.config["commands"]["codex"] = str(path)
        self.assertEqual(ai.find(), str(path))
        self.assertEqual(ai.account(), (False, "Installed, but not signed in."))

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_installed_while_running(self):
        for where in (r"Programs\OpenAI\Codex\bin", r"Microsoft\WinGet\Links"):
            local = self.folder / where.split("\\")[-1]
            path = self.install(local / where)
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(local), "PATH": ""}):
                self.assertEqual(providers.ChatGPT(Config(), None).find().lower(),
                                 str(path).lower())

    @unittest.skipUnless(os.environ.get("CI") and sys.platform == "win32",
                         "edits the real user PATH, so only on a build machine")
    def test_path_changed_while_running(self):
        import winreg
        path = self.install(self.folder / "new")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            try:
                before = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                before = None
            winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ, str(self.folder / "new"))
            try:
                with mock.patch.dict(os.environ, {"PATH": ""}):
                    self.assertEqual(providers.ChatGPT(Config(), None).find().lower(),
                                     str(path).lower())
            finally:
                if before:
                    winreg.SetValueEx(key, "Path", 0, before[1], before[0])
                else:
                    winreg.DeleteValue(key, "Path")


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
