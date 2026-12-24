"""Settings file and API key storage."""
import json
import os
import sys
from pathlib import Path

WINDOWS = sys.platform == "win32"
if WINDOWS:
    CONFIG_DIR = Path(os.environ.get("APPDATA", Path.home())) / "Wisp"
    STATE_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Wisp"
else:
    CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "claude-pet"
    STATE_DIR = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "claude-pet"
CONFIG_FILE = CONFIG_DIR / "config.json"
POSITION_FILE = STATE_DIR / "position.json"

DEFAULT_MODELS = {
    "claude": "sonnet",
    "chatgpt": "",  # blank: whatever Codex uses by default
    "openai": "gpt-6-luna",
    "deepseek": "deepseek-flash",
}
DEFAULTS = {
    "name": "Wisp",
    "provider": "claude",
    "models": DEFAULT_MODELS,
    "image": "",  # path to your own picture, used instead of Wisp
    "drag_lag": 0.03,  # seconds the pet trails the cursor; 0 sticks to it
    "tools": "WebSearch,WebFetch",  # Claude only
    "whisper_model": "base.en" if WINDOWS else "small.en",
    "personality": (
        "You are {name}, a small cheerful creature living on the user's desktop, "
        "powered by {ai}. Be warm and genuinely useful. Your replies appear in a "
        "small speech panel, so keep them short unless asked for detail, and write "
        "plain text without markdown. Messages may be voice transcripts, so allow "
        "for misheard words."
    ),
}


class Config(dict):
    def __init__(self):
        super().__init__(json.loads(json.dumps(DEFAULTS)))
        self.problem = None
        try:
            saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
            if not isinstance(saved, dict):
                raise ValueError("it should start with { and end with }")
        except FileNotFoundError:
            return
        except (OSError, ValueError) as err:
            self.problem = f"I couldn't read config.json, so I'm using the defaults. {err}"
            return
        models = saved.pop("models", None)
        if isinstance(models, dict):
            self["models"].update(models)
        # Files from before other AIs were supported.
        if "model" in saved:
            self["models"]["claude"] = saved.pop("model")
        if saved.get("personality") == DEFAULTS["personality"].replace("{ai}", "Claude"):
            del saved["personality"]
        self.update(saved)

    def save(self):
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if self.problem and CONFIG_FILE.exists():
            # Never overwrite a file the user hand-edited but we couldn't read.
            os.replace(CONFIG_FILE, CONFIG_FILE.with_suffix(".broken.json"))
            self.problem = None
        temp = CONFIG_FILE.with_suffix(".tmp")
        temp.write_text(json.dumps(self, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(temp, CONFIG_FILE)

    def instructions(self, ai):
        return self["personality"].replace("{name}", self["name"]).replace("{ai}", ai)


def load_position():
    try:
        saved = json.loads(POSITION_FILE.read_text())
        return int(saved["x"]), int(saved["y"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_position(x, y):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    POSITION_FILE.write_text(json.dumps({"x": x, "y": y}))


class Keys:
    """API keys, kept in the system keyring and never in a plain file."""

    SERVICE = "wisp-desktop-pet"

    def _secret(self):
        import gi
        gi.require_version("Secret", "1")
        from gi.repository import Secret
        schema = Secret.Schema.new(self.SERVICE, Secret.SchemaFlags.NONE,
                                   {"provider": Secret.SchemaAttributeType.STRING})
        return Secret, schema

    def get(self, provider):
        if sys.platform == "linux":
            secret, schema = self._secret()
            return secret.password_lookup_sync(schema, {"provider": provider}, None)
        import keyring
        return keyring.get_password(self.SERVICE, provider)

    def set(self, provider, key):
        if sys.platform == "linux":
            secret, schema = self._secret()
            secret.password_store_sync(schema, {"provider": provider},
                                       secret.COLLECTION_DEFAULT,
                                       f"Desktop pet: {provider} API key", key, None)
        else:
            import keyring
            keyring.set_password(self.SERVICE, provider, key)

    def clear(self, provider):
        if sys.platform == "linux":
            secret, schema = self._secret()
            secret.password_clear_sync(schema, {"provider": provider}, None)
        elif self.get(provider):
            import keyring
            keyring.delete_password(self.SERVICE, provider)
