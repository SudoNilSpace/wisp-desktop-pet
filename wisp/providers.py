"""The AIs the pet can talk to. Every call here blocks: run it on a thread."""
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .config import STATE_DIR


class ProviderError(Exception):
    """A problem worth showing to the user as is."""


def search_path():
    """PATH, plus what installers have added to it since the pet started."""
    folders = os.environ.get("PATH", "").split(os.pathsep)
    folders.append(str(Path.home() / ".local" / "bin"))
    if sys.platform == "win32":
        import winreg
        for root, name in (
                (winreg.HKEY_CURRENT_USER, "Environment"),
                (winreg.HKEY_LOCAL_MACHINE,
                 r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
            for value in ("Path", "CODEX_INSTALL_DIR"):
                try:
                    with winreg.OpenKey(root, name) as key:
                        text = winreg.QueryValueEx(key, value)[0]
                except OSError:
                    continue
                folders += winreg.ExpandEnvironmentStrings(text).split(os.pathsep)
        local, roaming = os.environ.get("LOCALAPPDATA"), os.environ.get("APPDATA")
        if local:
            folders += [local + r"\Programs\OpenAI\Codex\bin", local + r"\Microsoft\WinGet\Links"]
        if roaming:
            folders.append(roaming + r"\npm")
    return os.pathsep.join(dict.fromkeys(f for f in folders if f))


def popen(cmd, **kwargs):
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                            errors="replace", **kwargs)


class Provider:
    id = label = ai = short = ""
    kind = "command"  # or "key" or "local": what its settings ask for
    link = ""  # where to get a key, or install the command

    def __init__(self, config, keys):
        self.config, self.keys = config, keys
        self.cancelled = False

    @property
    def model(self):
        return self.config["models"].get(self.id, "")

    def ask(self, prompt, on_text):
        """Return the reply, calling on_text(reply so far) as it arrives."""
        raise NotImplementedError

    def cancel(self):
        self.cancelled = True

    def list_models(self, key=None):
        return []


class CliProvider(Provider):
    """An AI reached through its own command, using that command's login."""
    command = hint = ""
    login = status = ()

    def __init__(self, config, keys):
        super().__init__(config, keys)
        self.session = None
        self.proc = None

    def find(self):
        chosen = self.config["commands"].get(self.command)
        if chosen and os.path.isfile(chosen):
            return chosen
        return shutil.which(self.command, path=search_path())

    @staticmethod
    def environment():
        env = {k: v for k, v in os.environ.items()
               if k != "CLAUDECODE" and not k.startswith("CLAUDE_CODE_")}
        # npm's codex needs to find node, which may be just as newly installed.
        env["PATH"] = search_path()
        return env

    def account(self):
        """(ready, message) for the settings page."""
        exe = self.find()
        if not exe:
            return False, f"I can't find the {self.command} command. {self.hint}"
        try:
            proc = popen([exe, *self.status], env=self.environment())
        except OSError as err:
            return False, f"Couldn't run {exe}: {err}"
        try:
            output, _ = proc.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
            return False, f"{exe} didn't answer. Is it the command-line version?"
        if proc.returncode == 0:
            return True, "Signed in."
        plain = output.lower().replace(" ", "")
        if "notloggedin" in plain or '"loggedin":false' in plain:
            return False, "Installed, but not signed in."
        return False, f"{self.command} had a problem: {output.strip()[-200:]}"

    def sign_in(self):
        """Run the command's own browser login."""
        exe = self.find()
        if not exe:
            raise ProviderError(f"I can't find the {self.command} command.")
        proc = popen([exe, *self.login], env=self.environment())
        try:
            output, _ = proc.communicate(timeout=300)
        except subprocess.TimeoutExpired:
            proc.kill()
            raise ProviderError("The sign-in timed out. Try again?") from None
        if proc.returncode:
            raise ProviderError((output or "Sign-in failed.").strip()[-300:])

    def run(self, cmd, prompt):
        """Yield each JSON event the command prints."""
        exe = self.find()
        if not exe:
            raise ProviderError(f"I can't find the {self.command} command. "
                                "Open Settings to fix that.")
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        try:
            proc = self.proc = popen([exe, *cmd], cwd=STATE_DIR, env=self.environment())
        except OSError as err:
            raise ProviderError(f"Couldn't start {self.command}: {err}") from err
        if self.cancelled:
            proc.terminate()
        noise = ""
        try:
            try:
                proc.stdin.write(prompt)
                proc.stdin.close()
            except OSError:
                pass  # it exited early; its output says why
            for line in proc.stdout:
                try:
                    event = json.loads(line)
                except ValueError:
                    noise = (noise + line)[-400:]
                    continue
                if isinstance(event, dict):
                    yield event
            self.noise = noise.strip() or f"{self.command} stopped (code {proc.wait()})."
        finally:
            if proc.poll() is None:
                proc.terminate()

    def cancel(self):
        super().cancel()
        if self.proc:
            self.proc.terminate()


class Claude(CliProvider):
    id, label, ai = "claude", "Claude account", "Claude"
    command, link = "claude", "https://code.claude.com/docs/en/setup"
    hint = "Install Claude Code to use this."
    login, status = ("auth", "login"), ("auth", "status")
    short = "Claude"

    def list_models(self, key=None):
        return ["fable", "opus", "sonnet", "haiku"]  # always the newest of each

    def ask(self, prompt, on_text):
        tools = self.config["tools"]
        cmd = ["-p", "--output-format", "stream-json", "--verbose",
               "--include-partial-messages", "--strict-mcp-config",
               "--setting-sources", "", "--tools", tools,
               "--system-prompt", self.config.instructions(self.ai)]
        if self.model:
            cmd += ["--model", self.model]
        if tools:
            cmd += ["--allowedTools", tools]
        if self.session:
            cmd += ["--resume", self.session]
        text, session, result = "", None, None
        for msg in self.run(cmd, prompt):
            session = msg.get("session_id") or session
            if msg.get("type") == "stream_event":
                event = msg["event"]
                delta = event.get("delta", {})
                if delta.get("type") == "text_delta":
                    text += delta["text"]
                    on_text(text)
                elif event.get("type") == "content_block_start" and text \
                        and not text.endswith("\n"):
                    text += "\n"
            elif msg.get("type") == "result":
                result = msg
        if result is None:
            raise ProviderError(self.noise)
        if result.get("is_error"):
            raise ProviderError(result.get("result") or "Claude returned an error.")
        self.session = session
        return text.strip() or result.get("result") or ""


class ChatGPT(CliProvider):
    """A ChatGPT plan, through OpenAI's Codex command."""
    id, label, ai = "chatgpt", "ChatGPT account", "ChatGPT"
    command, link = "codex", "https://github.com/openai/codex#quickstart"
    hint = "Install the Codex command line (the Codex desktop app is separate)."
    login, status = ("login",), ("login", "status")
    # Codex is a coding agent; the pet only needs it to chat and search.
    short = "ChatGPT"
    disabled = ("shell_tool", "apps", "browser_use", "computer_use", "multi_agent",
                "image_generation", "unified_exec", "view_image", "plugins", "hooks")

    def list_models(self, key=None):
        """The models Codex offers, best first."""
        exe = self.find()
        if not exe:
            return []
        try:
            proc = popen([exe, "debug", "models"], env=self.environment())
            output, _ = proc.communicate(timeout=20)
        except OSError:
            return []
        except subprocess.TimeoutExpired:
            proc.kill()
            return []
        for line in output.splitlines():  # there may be warnings around it
            try:
                models = json.loads(line)["models"]
                shown = [m for m in models if m.get("visibility") == "list"]
                return [m["slug"] for m in sorted(shown, key=lambda m: m.get("priority", 999))]
            except (ValueError, KeyError, TypeError):
                continue
        return []

    def __init__(self, config, keys):
        super().__init__(config, keys)
        self.told = None  # instructions this conversation has been given

    def ask(self, prompt, on_text):
        cmd = ["exec", "--json", "--skip-git-repo-check", "--ignore-user-config",
               "--sandbox", "read-only", "--web-search", "live"]
        for feature in self.disabled:
            cmd += ["-c", f"features.{feature}=false"]
        if self.model:
            cmd += ["--model", self.model]
        if self.session:
            cmd += ["resume", self.session]
        # Codex has no system prompt option, so say it once, and again if it changes.
        instructions = self.config.instructions(self.ai)
        if instructions != self.told:
            prompt = f"{instructions}\n\nThe user's message:\n{prompt}"
        parts, session, error, finished = [], None, None, False
        for event in self.run(cmd + ["-"], prompt):
            kind = event.get("type")
            if kind == "thread.started":
                session = event.get("thread_id")
            elif kind == "item.completed":
                item = event.get("item", {})
                if item.get("type") == "agent_message":
                    parts.append(item.get("text", ""))
                    on_text("\n".join(parts))
            elif kind == "turn.completed":
                finished = True
            elif kind == "turn.failed":
                error = (event.get("error") or {}).get("message")
            elif kind == "error":
                error = event.get("message") or error
        if not finished:
            raise ProviderError(error or self.noise)
        self.session = session or self.session
        self.told = instructions
        return "\n".join(parts).strip()


class ApiProvider(Provider):
    kind = "key"
    base = ""
    timeout = 120
    opener = urllib.request.build_opener()

    def __init__(self, config, keys):
        super().__init__(config, keys)
        self.history = []

    def request(self, path, key, body=None):
        headers = {"Content-Type": "application/json", "User-Agent": "wisp-desktop-pet"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        request = urllib.request.Request(
            self.base + path, headers=headers,
            data=json.dumps(body).encode() if body is not None else None)
        try:
            return self.opener.open(request, timeout=self.timeout)
        except urllib.error.HTTPError as err:
            if err.code == 401:
                raise ProviderError(f"{self.ai} didn't accept that API key.") from err
            try:
                detail = json.loads(err.read())["error"]
                detail = detail if isinstance(detail, str) else detail["message"]
            except (ValueError, KeyError, TypeError, OSError):
                detail = err.reason
            if err.code == 429:
                raise ProviderError("This model is busy, or you've reached a limit. Try again "
                                    "in a minute, or pick another model in Settings. "
                                    f"({detail})") from err
            raise ProviderError(f"{self.ai} error {err.code}: {detail}") from err
        except OSError as err:
            reason = getattr(err, "reason", err)
            raise ProviderError(f"Couldn't reach {self.ai}: {reason}") from err

    def list_models(self, key=None):
        key = key or self.keys.get(self.id)
        if not key:
            return []
        with self.request("/models", key) as response:
            ids = [m["id"] for m in json.load(response)["data"]]
        return sorted(filter(self.is_chat_model, ids), reverse=True)

    @staticmethod
    def is_chat_model(model):
        return True

    def clean(self, text):
        """What to show and remember of the text so far."""
        return text

    def ask(self, prompt, on_text):
        key = self.keys.get(self.id)
        if not key:
            raise ProviderError(f"Add your {self.ai} API key in Settings first.")
        return self.converse(key, prompt, on_text)

    def converse(self, key, prompt, on_text):
        turn = self.history + [{"role": "user", "content": prompt}]
        text, finished = "", False
        try:
            with self.request(*self.payload(key, turn)) as response:
                for raw in response:
                    if self.cancelled:
                        return text
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        finished = True
                        break
                    piece, done = self.parse(json.loads(data))
                    finished = finished or done
                    if piece:
                        text += piece
                        on_text(self.clean(text))
        except (OSError, ValueError) as err:
            raise ProviderError(f"The connection to {self.ai} broke: {err}") from err
        if not finished:
            raise ProviderError(f"{self.ai} stopped before finishing its reply.")
        text = self.clean(text).strip()
        self.history = turn + [{"role": "assistant", "content": text}]
        return text

    def payload(self, key, turn):
        """Arguments for request()."""
        raise NotImplementedError

    def parse(self, event):
        """(new text, finished) from one streamed event."""
        raise NotImplementedError


class OpenAI(ApiProvider):
    id, label, ai = "openai", "OpenAI API key", "ChatGPT"
    short = "OpenAI"
    base, link = "https://api.openai.com/v1", "https://platform.openai.com/api-keys"

    @staticmethod
    def is_chat_model(model):
        other = ("audio", "realtime", "image", "tts", "transcribe", "search", "instruct",
                 "embedding", "codex", "live", "translate")
        return model.startswith(("gpt-", "o1", "o3", "o4")) and not any(w in model for w in other)

    def payload(self, key, turn):
        return "/responses", key, {
            "model": self.model, "instructions": self.config.instructions(self.ai),
            "input": turn, "stream": True, "store": False}

    def parse(self, event):
        kind = event.get("type")
        if kind == "response.output_text.delta":
            return event["delta"], False
        if kind in ("response.failed", "error"):
            detail = event.get("response", event)
            message = (detail.get("error") or {}).get("message") or detail.get("message")
            raise ProviderError(message or "ChatGPT returned an error.")
        return "", kind in ("response.completed", "response.incomplete")


class ChatCompletions(ApiProvider):
    """The older OpenAI-style API that most other servers copy."""

    def payload(self, key, turn):
        system = {"role": "system", "content": self.config.instructions(self.ai)}
        return "/chat/completions", key, {
            "model": self.model, "messages": [system] + turn, "stream": True}

    def parse(self, event):
        if event.get("error"):
            raise ProviderError((event["error"].get("message") if isinstance(event["error"], dict)
                                 else event["error"]) or f"{self.ai} returned an error.")
        choice = (event.get("choices") or [{}])[0]
        return (choice.get("delta") or {}).get("content") or "", bool(choice.get("finish_reason"))


class DeepSeek(ChatCompletions):
    id, label, ai = "deepseek", "DeepSeek API key", "DeepSeek"
    short = "DeepSeek"
    base, link = "https://api.deepseek.com", "https://platform.deepseek.com/api_keys"


class Local(ChatCompletions):
    """A model on this computer or network, in Ollama, LM Studio or anything alike."""
    id, label, ai = "local", "Local model", "a local AI model"
    short = "Local"
    kind, link = "local", "https://ollama.com/download"
    setting, scheme = "local_address", "http://"
    extra = {}
    timeout = 600  # the first message may have to load a large model
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    known = (("Ollama", 11434), ("LM Studio", 1234), ("a local server", 8080), ("Jan", 1337))

    def __init__(self, config, keys):
        super().__init__(config, keys)
        self.address = config[self.setting]

    @property
    def base(self):
        return self.address

    @staticmethod
    def is_chat_model(model):
        return "embed" not in model.lower()

    @classmethod
    def full_address(cls, text):
        """Accepts "localhost:1234" as well as a complete address."""
        text = text.strip().rstrip("/")
        if "://" not in text:
            text = cls.scheme + text
        return text if urllib.parse.urlsplit(text).path else text + "/v1"

    def list_models(self, key=None):
        request = urllib.request.Request(
            self.address + "/models", headers={"User-Agent": "wisp-desktop-pet"})
        if key:
            request.add_header("Authorization", f"Bearer {key}")
        try:
            with self.opener.open(request, timeout=10 if key else 5) as response:
                ids = [m["id"] for m in json.load(response)["data"] or []]
        except (OSError, ValueError, KeyError, TypeError) as err:
            if getattr(err, "code", None) in (401, 403):
                raise ProviderError("The service didn't accept that API key." if key else
                                    "This server needs an API key.") from err
            raise ProviderError(f"Couldn't reach {self.address}. Is it running? "
                                f"({getattr(err, 'reason', err)})") from err
        return sorted(filter(self.is_chat_model, ids))

    def connect(self, address, key=None):
        """Use this address, or find a server if blank. Returns (message, models)."""
        if address.strip():
            self.address, name = self.full_address(address), None
            models = self.list_models()
        else:
            for name, port in self.known:
                self.address = f"http://127.0.0.1:{port}/v1"
                try:
                    models = self.list_models()
                    break
                except ProviderError:
                    continue
            else:
                self.address = ""
                raise ProviderError("I couldn't find a local AI. Start Ollama or LM Studio's "
                                    "server, or type its address above.")
        name = name or "your server"
        if not models:
            return f"Found {name}, but it has no models yet. Download one there first.", models
        return f"Connected to {name}.", models

    def clean(self, text):
        """Hide the reasoning some models write out before their answer."""
        return re.sub(r"<think>.*?(</think>|$)", "", text, flags=re.DOTALL).lstrip()

    def ask(self, prompt, on_text):
        if not self.address:
            self.connect("")
        self.chosen = self.model or next(iter(self.list_models()), "")
        if not self.chosen:
            raise ProviderError("Your local AI has no models yet. Download one there first.")
        # Small models can think for minutes about "hello", so ask them not to.
        self.extra = {"reasoning_effort": "none"}
        try:
            return self.converse(None, prompt, on_text)
        except ProviderError as err:
            if " error 400" not in str(err) or self.cancelled:
                raise
            self.extra = {}  # this server doesn't know that option
            return self.converse(None, prompt, on_text)

    def payload(self, key, turn):
        path, key, body = super().payload(key, turn)
        return path, key, {**body, **self.extra, "model": self.chosen}


class Service(Local):
    """Another online service with an OpenAI-style API, such as OpenRouter."""
    id, label, ai = "service", "Other service", "an online AI model"
    short, kind = "Service", "service"
    setting, scheme = "service_address", "https://"
    timeout = 120
    opener = urllib.request.build_opener()
    # name: (address, where to get a key)
    services = {
        "OpenRouter": ("https://openrouter.ai/api/v1", "https://openrouter.ai/keys"),
        "OrcaRouter": ("https://api.orcarouter.ai/v1", "https://www.orcarouter.ai"),
        "Google Gemini": ("https://generativelanguage.googleapis.com/v1beta/openai",
                          "https://aistudio.google.com/apikey"),
        "Groq": ("https://api.groq.com/openai/v1", "https://console.groq.com/keys"),
        "Mistral": ("https://api.mistral.ai/v1", "https://console.mistral.ai/api-keys"),
    }

    @property
    def name(self):
        """The known service in use, or None."""
        return next((name for name, (address, _) in self.services.items()
                     if address == self.address), None)

    @property
    def link(self):
        return self.services[self.name][1] if self.name else ""

    @property
    def key_id(self):
        """Each server has its own key, so none is ever sent to another."""
        return "service:" + urllib.parse.urlsplit(self.address).netloc.lower()

    def connect(self, address, key=None):
        if not address.strip():
            raise ProviderError("Pick a service, then paste your key.")
        self.address = self.full_address(address)
        name = self.name or "the server"
        key = key or None
        saved = self.keys.get(self.key_id)
        models = self.list_models(key or saved) if key or saved or not self.name else []
        if key:
            self.keys.set(self.key_id, key)
        elif not saved:
            return f"Paste your key for {name} above and press Save.", models
        return f"Connected to {name}. Pick a model below.", models

    def list_models(self, key=None):
        def costs(model):
            return not model.endswith(("-free", ":free"))
        return sorted(super().list_models(key), key=lambda model: (costs(model), model))

    def ask(self, prompt, on_text):
        self.chosen = self.model
        if not self.address or not self.chosen:
            raise ProviderError("Pick a service and a model in Settings first.")
        return self.converse(self.keys.get(self.key_id), prompt, on_text)


PROVIDERS = {p.id: p for p in (Claude, ChatGPT, OpenAI, DeepSeek, Local, Service)}
