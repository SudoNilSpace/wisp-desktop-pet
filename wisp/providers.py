"""The AIs the pet can talk to. Every call here blocks: run it on a thread."""
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

from .config import STATE_DIR


class ProviderError(Exception):
    """A problem worth showing to the user as is."""


def popen(cmd, **kwargs):
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                            errors="replace", **kwargs)


class Provider:
    id = label = ai = ""
    uses_key = False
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
    command = ""
    login = status = ()

    def __init__(self, config, keys):
        super().__init__(config, keys)
        self.session = None
        self.proc = None

    @classmethod
    def find(cls):
        found = shutil.which(cls.command)
        if found:
            return found
        name = cls.command + (".exe" if sys.platform == "win32" else "")
        path = Path.home() / ".local" / "bin" / name
        return str(path) if path.exists() else None

    @staticmethod
    def environment():
        return {k: v for k, v in os.environ.items()
                if k != "CLAUDECODE" and not k.startswith("CLAUDE_CODE_")}

    def account(self):
        """(ready, message) for the settings page."""
        exe = self.find()
        if not exe:
            return False, f"The {self.command} command isn't installed yet."
        try:
            proc = popen([exe, *self.status], env=self.environment())
            proc.communicate(timeout=20)
        except (OSError, subprocess.TimeoutExpired) as err:
            return False, f"Couldn't check the login: {err}"
        return (True, "Signed in.") if proc.returncode == 0 else (False, "Not signed in.")

    def sign_in(self):
        """Run the command's own browser login."""
        exe = self.find()
        if not exe:
            raise ProviderError(f"Install the {self.command} command first.")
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
            raise ProviderError(f"The {self.command} command isn't installed. "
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
    login, status = ("auth", "login"), ("auth", "status")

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
    command, link = "codex", "https://developers.openai.com/codex/cli"
    login, status = ("login",), ("login", "status")
    # Codex is a coding agent; the pet only needs it to chat and search.
    disabled = ("shell_tool", "apps", "browser_use", "computer_use", "multi_agent",
                "image_generation", "unified_exec", "view_image", "plugins", "hooks")

    def ask(self, prompt, on_text):
        cmd = ["exec", "--json", "--skip-git-repo-check", "--ignore-user-config",
               "--sandbox", "read-only", "--web-search", "live"]
        for feature in self.disabled:
            cmd += ["-c", f"features.{feature}=false"]
        if self.model:
            cmd += ["--model", self.model]
        if self.session:
            cmd += ["resume", self.session]
        else:
            prompt = f"{self.config.instructions(self.ai)}\n\nFirst message:\n{prompt}"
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
        return "\n".join(parts).strip()


class ApiProvider(Provider):
    uses_key = True
    base = ""

    def __init__(self, config, keys):
        super().__init__(config, keys)
        self.history = []

    def request(self, path, key, body=None):
        request = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                     "User-Agent": "wisp-desktop-pet"})
        try:
            return urllib.request.urlopen(request, timeout=120)
        except urllib.error.HTTPError as err:
            if err.code == 401:
                raise ProviderError(f"{self.ai} didn't accept that API key.") from err
            try:
                detail = json.loads(err.read())["error"]["message"]
            except (ValueError, KeyError, TypeError, OSError):
                detail = err.reason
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

    def ask(self, prompt, on_text):
        key = self.keys.get(self.id)
        if not key:
            raise ProviderError(f"Add your {self.ai} API key in Settings first.")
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
                        on_text(text)
        except (OSError, ValueError) as err:
            raise ProviderError(f"The connection to {self.ai} broke: {err}") from err
        if not finished:
            raise ProviderError(f"{self.ai} stopped before finishing its reply.")
        self.history = turn + [{"role": "assistant", "content": text}]
        return text.strip()

    def payload(self, key, turn):
        """Arguments for request()."""
        raise NotImplementedError

    def parse(self, event):
        """(new text, finished) from one streamed event."""
        raise NotImplementedError


class OpenAI(ApiProvider):
    id, label, ai = "openai", "OpenAI API key", "ChatGPT"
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


class DeepSeek(ApiProvider):
    id, label, ai = "deepseek", "DeepSeek API key", "DeepSeek"
    base, link = "https://api.deepseek.com", "https://platform.deepseek.com/api_keys"

    def payload(self, key, turn):
        system = {"role": "system", "content": self.config.instructions(self.ai)}
        return "/chat/completions", key, {
            "model": self.model, "messages": [system] + turn, "stream": True}

    def parse(self, event):
        if event.get("error"):
            raise ProviderError(event["error"].get("message") or "DeepSeek returned an error.")
        choice = (event.get("choices") or [{}])[0]
        return (choice.get("delta") or {}).get("content") or "", bool(choice.get("finish_reason"))


PROVIDERS = {p.id: p for p in (Claude, ChatGPT, OpenAI, DeepSeek)}
